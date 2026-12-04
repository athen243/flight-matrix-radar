"""Google Flights 国际/国内通用爬虫（基于 fast-flights Protobuf 协议，免浏览器、免滑块验证码）。

在 GitHub Actions (ubuntu-latest) 海外节点上成功率和速度极高，
非常适合监控亚航(AK)、酷航(TR)、峇迪航空(OD)、翎亚(8B)、厦航(MF)等东南亚及国际特价航线。
"""
from __future__ import annotations

from typing import List

from core.models import FlightPrice
from .base import BaseCrawler


class GoogleFlightsCrawler(BaseCrawler):
    name = "gflights"
    use_mobile = False

    def login_url(self) -> str:
        return "https://www.google.com/travel/flights"

    def fetch(self, from_city: str, to_city: str, dates: List[str]) -> List[FlightPrice]:
        try:
            from fast_flights import (
                FlightQuery,
                FlightsNotFound,
                Passengers,
                create_query,
                get_flights,
            )
        except ImportError as e:
            self.logger.error("[gflights] 请先安装 fast-flights>=3.0.0: %s", e)
            return []

        results: List[FlightPrice] = []
        fc, tc = from_city.upper(), to_city.upper()

        for date in dates:
            try:
                query = create_query(
                    flights=[
                        FlightQuery(
                            date=date,
                            from_airport=fc,
                            to_airport=tc,
                        )
                    ],
                    seat="economy",
                    trip="one-way",
                    passengers=Passengers(adults=1),
                    currency="CNY",
                    language="zh-CN",
                )
                res = get_flights(query)
                airline_map = {}
                if hasattr(res, "metadata") and res.metadata:
                    airline_map = {a.code: a.name for a in (res.metadata.airlines or [])}

                valid = [f for f in (res or []) if f.price and 100 <= f.price <= 50000]
                if not valid:
                    self.logger.warning("[gflights] %s->%s %s 未查询到有效价格", fc, tc, date)
                    self._sleep()
                    continue

                best = min(valid, key=lambda x: x.price)
                airlines_str = "/".join(airline_map.get(c, c) for c in (best.airlines or []))
                dep_time = ""
                arr_time = ""
                stops_desc = ""
                if best.flights:
                    d_h, d_m = best.flights[0].departure.time
                    a_h, a_m = best.flights[-1].arrival.time
                    dep_time = f"{d_h:02d}:{d_m:02d}"
                    arr_time = f"{a_h:02d}:{a_m:02d}"
                    stops = len(best.flights) - 1
                    stops_desc = "直飞" if stops == 0 else f"中转{stops}次"

                results.append(
                    FlightPrice(
                        platform=self.name,
                        from_city=from_city,
                        to_city=to_city,
                        depart_date=date,
                        price=float(best.price),
                        airline=airlines_str,
                        flight_no=stops_desc,
                        depart_time=dep_time,
                        arrive_time=arr_time,
                    )
                )
                self.logger.info(
                    "[gflights] %s->%s %s 最低含税 ¥%.0f (%s %s %s->%s)",
                    fc, tc, date, best.price, airlines_str, stops_desc, dep_time, arr_time,
                )
            except FlightsNotFound:
                self.logger.warning("[gflights] %s->%s %s 暂无航班", fc, tc, date)
            except Exception as e:
                self.logger.warning("[gflights] %s->%s %s 查询异常: %s", fc, tc, date, e)
            self._sleep()

        return results
