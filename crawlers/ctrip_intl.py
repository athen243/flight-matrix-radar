"""携程国际机票爬虫（Playwright 访问 flights.ctrip.com/online/list/oneway-...）。

原仓库 ctrip.py 仅支持国内航线（from=inner），本模块专门支持国际及港澳台航线（如 WUH/CAN/CGO -> DPS）。
"""
from __future__ import annotations

import json
import re
from typing import List

from core.models import FlightPrice
from .base import BaseCrawler


class CtripIntlCrawler(BaseCrawler):
    name = "ctrip_intl"
    use_mobile = False

    URL_TPL = (
        "https://flights.ctrip.com/online/list/oneway-{from_city}-{to_city}"
        "?depdate={date}&cabin=y_s&adult=1&child=0&infant=0"
    )

    XHR_KEYS = [
        "batchSearch",
        "FlightListSearch",
        "online/api",
    ]

    def login_url(self) -> str:
        return "https://passport.ctrip.com/user/login"

    def fetch(self, from_city: str, to_city: str, dates: List[str]) -> List[FlightPrice]:
        results: List[FlightPrice] = []
        fc, tc = from_city.lower(), to_city.lower()

        with self.browser() as ctx:
            page = self.new_page(ctx)
            for date in dates:
                url = self.URL_TPL.format(from_city=fc, to_city=tc, date=date)
                self.logger.info("[ctrip_intl] GET %s", url)
                captured = self.attach_xhr_collector(page, self.XHR_KEYS)
                try:
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_timeout(9000)
                    for _ in range(3):
                        try:
                            page.mouse.wheel(0, 1800)
                        except Exception:
                            pass
                        page.wait_for_timeout(1500)

                    price = self._extract_lowest(captured, page)
                    if price is not None:
                        results.append(
                            FlightPrice(
                                platform=self.name,
                                from_city=from_city,
                                to_city=to_city,
                                depart_date=date,
                                price=price,
                            )
                        )
                        self.logger.info("[ctrip_intl] %s->%s %s 最低含税 ¥%.0f", from_city, to_city, date, price)
                    else:
                        self.logger.warning("[ctrip_intl] %s->%s %s 未提取到价格（可能触发滑块验证，由 gflights 兜底）", from_city, to_city, date)
                        self._debug_snapshot(page, f"intl_nopx_{date}")
                except Exception as e:
                    self.logger.warning("[ctrip_intl] %s 抓取异常: %s", date, e)
                self._sleep()
        return results

    def _extract_lowest(self, captured: list, page) -> float | None:
        prices: list[float] = []
        for item in captured:
            text = item.get("text") or ""
            prices.extend(self._parse_batch_search(text))

        if not prices:
            try:
                body_text = page.inner_text("body")
                for m in re.finditer(r"[¥￥]\s*(\d{3,5})", body_text):
                    v = int(m.group(1))
                    if 200 <= v <= 50000:
                        prices.append(float(v))
            except Exception:
                pass

        valid = [p for p in prices if 200 <= p <= 50000]
        return float(min(valid)) if valid else None

    @staticmethod
    def _parse_batch_search(text: str) -> list[float]:
        if not text:
            return []
        out: list[float] = []
        try:
            obj = json.loads(text)
        except Exception:
            return []

        def scan(node):
            if isinstance(node, dict):
                ap = node.get("adultPrice")
                at = node.get("adultTax", 0)
                if isinstance(ap, (int, float)) and ap > 0:
                    tax = float(at) if isinstance(at, (int, float)) and at > 0 else 0.0
                    out.append(float(ap) + tax)
                tp = node.get("totalPrice")
                if isinstance(tp, (int, float)) and 200 <= tp <= 50000:
                    out.append(float(tp))
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        scan(v)
            elif isinstance(node, list):
                for v in node:
                    scan(v)

        scan(obj)
        return out
