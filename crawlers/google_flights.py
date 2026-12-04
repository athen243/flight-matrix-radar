"""Google Flights 国际/国内通用爬虫（基于 fast-flights Protobuf 协议 + 容错解析器）。

修复了上游 fast-flights 3.1.0 在部分中转航线缺少碳排字段时抛出
TypeError: 'NoneType' object is not subscriptable 的问题。
"""
from __future__ import annotations

import json
from typing import List

from core.models import FlightPrice
from .base import BaseCrawler


def _safe_parse_html(html: str) -> list[dict]:
    """容错解析 Google Flights HTML 内的 script.ds:1 数据，避免单个字段为 None 时整条航线报错。"""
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

    # payload[3][0] 为推荐航班，payload[2][0] 为全部其他航班，合并取全量最低价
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
                t_dep = [*(legs[0][8] or []), None, None]
                t_arr = [*(legs[-1][10] or []), None, None]
                dep_time = f"{(t_dep[0] or 0):02d}:{(t_dep[1] or 0):02d}"
                arr_time = f"{(t_arr[0] or 0):02d}:{(t_arr[1] or 0):02d}"
                stops = len(legs) - 1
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
        return "https://www.google.com/travel/flights"

    def fetch(self, from_city: str, to_city: str, dates: List[str]) -> List[FlightPrice]:
        try:
            from fast_flights import (
                FlightQuery,
                Passengers,
                create_query,
                fetch_flights_html,
            )
        except ImportError as e:
            self.logger.error("[gflights] 请先安装 fast-flights>=3.0.0: %s", e)
            return []

        results: List[FlightPrice] = []
        fc, tc = from_city.upper(), to_city.upper()

        for date in dates:
            try:
                query = create_query(
                    flights=[FlightQuery(date=date, from_airport=fc, to_airport=tc)],
                    seat="economy",
                    trip="one-way",
                    passengers=Passengers(adults=1),
                    currency="CNY",
                    language="zh-CN",
                )
                html = fetch_flights_html(query)
                items = _safe_parse_html(html)
                if not items:
                    self.logger.warning("[gflights] %s->%s %s 暂无有效报价", fc, tc, date)
                    self._sleep()
                    continue

                best = min(items, key=lambda x: x["price"])
                results.append(
                    FlightPrice(
                        platform=self.name,
                        from_city=from_city,
                        to_city=to_city,
                        depart_date=date,
                        price=best["price"],
                        airline=best["airline"],
                        flight_no=best["flight_no"],
                        depart_time=best["depart_time"],
                        arrive_time=best["arrive_time"],
                    )
                )
                self.logger.info(
                    "[gflights] %s->%s %s 最低含税 ¥%.0f (%s %s %s->%s)",
                    fc, tc, date, best["price"], best["airline"],
                    best["flight_no"], best["depart_time"], best["arrive_time"],
                )
            except Exception as e:
                self.logger.warning("[gflights] %s->%s %s 查询异常: %s", fc, tc, date, e)
            self._sleep()

        return results
