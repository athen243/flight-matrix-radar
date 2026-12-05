"""Google Flights 国际/国内通用爬虫（连接池复用 + 同城多机场合并 + 容错解析）。"""
from __future__ import annotations

import json
import random
import time
from typing import List, Optional

from core.models import FlightPrice, Route
from .base import BaseCrawler

GFLIGHTS_URL = "https://www.google.com/travel/flights"


def _safe_parse_html(html: str) -> list[dict]:
    """容错解析 Google Flights HTML 内的 script.ds:1 数据。"""
    from selectolax.lexbor import LexborHTMLParser

    parser = LexborHTMLParser(html)
    script = parser.css_first(r"script.ds\:1")
    if script is None:
        return []
    txt = script.text()
    if "data:" not in txt:
        return []
    data_str = txt.split("data:", 1)[1].rsplit(",", 1)[0]
    if data_str.endswith("errorHasStatus: true"):
        return []

    payload = json.loads(data_str)
    airline_map: dict[str, str] = {}
    try:
        for code, name in (payload[7][1][1] or []):
            airline_map[code] = name
    except Exception:
        pass

    raw_groups = []
    for idx in (2, 3):
        try:
            grp = payload[idx][0]
            if isinstance(grp, list):
                raw_groups.extend(grp)
        except Exception:
            pass

    parsed: list[dict] = []
    for item in raw_groups:
        try:
            if not item or not item[1] or not item[1][0]:
                continue
            price = item[1][0][1]
            if not isinstance(price, (int, float)) or not (100 <= price <= 50000):
                continue
            flight = item[0]
            airlines = [airline_map.get(c, c) for c in (flight[1] or [])]
            legs = flight[2] or []
            dep_time, arr_time, stops_desc = "", "", ""
            if legs:
                stops = len(legs) - 1
                if stops > 2:
                    # 剔除绕飞全球中转3次以上的奇葩天价联程废票（如上海经欧洲转3次去金边 ¥10639）
                    continue
                t_dep = [*(legs[0][8] or []), None, None]
                t_arr = [*(legs[-1][10] or []), None, None]
                dep_time = f"{(t_dep[0] or 0):02d}:{(t_dep[1] or 0):02d}"
                arr_time = f"{(t_arr[0] or 0):02d}:{(t_arr[1] or 0):02d}"
                stops_desc = "直飞" if stops == 0 else f"中转{stops}次"
            parsed.append({
                "price": float(price),
                "airline": "/".join(airlines),
                "flight_no": stops_desc,
                "depart_time": dep_time,
                "arrive_time": arr_time,
            })
        except Exception:
            continue
    return parsed


class GoogleFlightsCrawler(BaseCrawler):
    name = "gflights"
    use_mobile = False

    def login_url(self) -> str:
        return GFLIGHTS_URL

    def fetch(self, from_city: str, to_city: str, dates: List[str]) -> List[FlightPrice]:
        route = Route(
            from_code=from_city,
            from_name=from_city,
            to_code=to_city,
            to_name=to_city,
            dates=dates,
            to_airports=[to_city],
        )
        return self.fetch_route(route)

    def fetch_route(self, route: Route) -> List[FlightPrice]:
        """复用单个 HTTP/2 会话抓取整条航线（支持同城双机场如 DMK+BKK 自动取最低价）。"""
        try:
            from primp import Client
            from fast_flights import FlightQuery, Passengers, create_query
        except ImportError as e:
            self.logger.error("[gflights] 缺少依赖 fast-flights/primp: %s", e)
            return []

        results: List[FlightPrice] = []
        fc = route.from_code.upper()
        target_code = route.to_code.upper()
        airports = [a.upper() for a in (route.to_airports or [target_code])]
        multi_ap = len(airports) > 1

        client = Client(
            impersonate="chrome_145",
            impersonate_os="macos",
            referer=True,
            cookie_store=True,
        )

        for date in route.dates:
            best_overall: Optional[dict] = None
            best_ap = target_code

            for ap in airports:
                try:
                    query = create_query(
                        flights=[FlightQuery(date=date, from_airport=fc, to_airport=ap, max_stops=2)],
                        seat="economy",
                        trip="one-way",
                        passengers=Passengers(adults=1),
                        currency="CNY",
                        language="zh-CN",
                    )
                    resp = client.get(GFLIGHTS_URL, params=query.params())
                    if resp.status_code == 200:
                        items = _safe_parse_html(resp.text)
                        if items:
                            cand = min(items, key=lambda x: x["price"])
                            if best_overall is None or cand["price"] < best_overall["price"]:
                                best_overall = cand
                                best_ap = ap
                except Exception as e:
                    self.logger.debug("[gflights] %s->%s %s 单机场查询异常: %s", fc, ap, date, e)
                time.sleep(random.uniform(self.delay_min, self.delay_max))

            if best_overall is not None:
                flt_desc = (
                    f"{best_ap} {best_overall['flight_no']}".strip()
                    if multi_ap
                    else best_overall["flight_no"]
                )
                results.append(
                    FlightPrice(
                        platform=self.name,
                        from_city=fc,
                        to_city=target_code,
                        depart_date=date,
                        price=best_overall["price"],
                        airline=best_overall["airline"],
                        flight_no=flt_desc,
                        depart_time=best_overall["depart_time"],
                        arrive_time=best_overall["arrive_time"],
                        extra=best_ap,
                    )
                )

        if results:
            cheapest = min(results, key=lambda r: r.price)
            self.logger.info(
                "[gflights] %s(%s)->%s(%s) 扫完 %d/%d 天，最低 %s ¥%.0f (%s %s)",
                route.from_name, fc, route.to_name, target_code,
                len(results), len(route.dates),
                cheapest.depart_date, cheapest.price, cheapest.airline, cheapest.flight_no,
            )
        else:
            self.logger.warning(
                "[gflights] %s(%s)->%s(%s) 本片 %d 天均暂无直联报价",
                route.from_name, fc, route.to_name, target_code, len(route.dates),
            )
        return results
