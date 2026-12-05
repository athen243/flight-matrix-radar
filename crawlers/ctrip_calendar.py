"""携程官方小程序 15380 低价日历爬虫（纯 HTTP JSON，单次请求直接拿满未来全年每天的含税底价）。

优势：
1. 完美覆盖东航/南航/春秋/厦航及东南亚本土航司（如金边 KTI、曼谷、巴厘岛、科伦坡等中航信直连特价舱），
   彻底解决 Google Flights 缺失部分国内/东南亚航司舱位、只剩天价绕路票的问题。
2. 单条航线仅需 1 次 POST 请求（约 0.3 秒）即可返回未来全部 90 天每日含税最低价（totalPrice）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import random
import re
import time
from typing import Dict, List

import httpx

from core.models import FlightPrice, Route
from .base import BaseCrawler

BASE_URL = "https://m.ctrip.com/restapi/soa2/15380/bjjson/FlightIntlAndInlandLowestPriceSearch"

CHINA_TZ = timezone(timedelta(hours=8))

# 携程 15380 接口要求传入「城市三字码」而非单个机场码（如 TFU->CTU, PVG->SHA, XIY->SIA, DMK->BKK）
CTRIP_CITY_CODE_MAP: Dict[str, str] = {
    "TFU": "CTU",
    "PEK": "BJS",
    "PKX": "BJS",
    "PVG": "SHA",
    "XIY": "SIA",
    "DMK": "BKK",
    "NRT": "TYO",
    "HND": "TYO",
    "KIX": "OSA",
    "ITM": "OSA",
    "ICN": "SEL",
    "GMP": "SEL",
}

MAINLAND_CITY_CODES = {
    "BJS", "SHA", "CAN", "SZX", "CTU", "HGH", "WUH", "SIA", "CKG", "TAO",
    "CSX", "NKG", "XMN", "KMG", "DLC", "TSN", "CGO", "SYX", "TNA", "FOC",
    "HAK", "URC", "HRB", "CGQ", "SHE", "NAN", "NNG", "KWE", "KWL", "LJG",
    "LHW", "TYN", "SJW", "HFE", "KHN", "NGB", "WNZ", "JJN", "ZUH", "SWA",
}

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "*/*",
    "Referer": "https://servicewechat.com/wx0e6ed4f51db9d078/1022/page-frame.html",
    "x-ctx-currency": "CNY",
    "x-ctx-locale": "zh-CN",
    "x-ctx-region": "CN",
    "x-ctx-group": "ctrip",
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Version/4.0 Chrome/112.0.5615.136 "
        "Mobile Safari/537.36 MicroMessenger/8.0.49 NetType/WIFI "
        "Language/zh_CN miniProgram/wx0e6ed4f51db9d078"
    ),
}


def _to_ctrip_city(code: str) -> str:
    c = code.strip().upper()
    return CTRIP_CITY_CODE_MAP.get(c, c)


def _parse_ctrip_date(val) -> str:
    s = str(val or "")
    m = re.fullmatch(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/", s)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000, CHINA_TZ).strftime("%Y-%m-%d")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return ""


class CtripCalendarCrawler(BaseCrawler):
    name = "ctrip_cal"
    use_mobile = True

    def login_url(self) -> str:
        return "https://m.ctrip.com/webapp/passenger/login"

    def fetch(self, from_city: str, to_city: str, dates: List[str]) -> List[FlightPrice]:
        route = Route(
            from_code=from_city,
            from_name=from_city,
            to_code=to_city,
            to_name=to_city,
            dates=dates,
        )
        return self.fetch_route(route, full_dates=dates)

    def fetch_route(self, route: Route, full_dates: List[str] | None = None) -> List[FlightPrice]:
        target_dates = set(full_dates or route.dates or [])
        if not target_dates:
            return []

        dep_city = _to_ctrip_city(route.from_code)
        arr_city = _to_ctrip_city(route.to_code)
        is_intl = not (dep_city in MAINLAND_CITY_CODES and arr_city in MAINLAND_CITY_CODES)
        search_type = 2 if is_intl else 1

        selections = [{"selectionType": 8, "selectionContent": ["1"]}]
        if is_intl:
            selections.append({"selectionType": 2, "selectionContent": ["1"]})

        payload = {
            "searchType": search_type,
            "departNewCityCode": dep_city,
            "arriveNewCityCode": arr_city,
            "startDate": min(target_dates),
            "passengerList": [{"passengerType": "Adult", "passengerCount": 1}],
            "grade": 1,
            "calendarSelections": selections,
            "flag": 1 if is_intl else 0,
            "channelName": "MobileH5",
            "lowPriceExtendInfo": [],
        }

        results: List[FlightPrice] = []
        try:
            with httpx.Client(headers=HEADERS, timeout=20.0, follow_redirects=True) as client:
                resp = client.post(BASE_URL, json=payload)
                if resp.status_code != 200:
                    self.logger.warning(
                        "[ctrip_cal] %s(%s)->%s(%s) HTTP %d",
                        route.from_name, dep_city, route.to_name, arr_city, resp.status_code,
                    )
                    return []
                data = resp.json()
        except Exception as e:
            self.logger.warning("[ctrip_cal] %s->%s 请求异常: %s", dep_city, arr_city, e)
            return []

        status = data.get("responseStatus") or data.get("ResponseStatus") or {}
        if status.get("Ack") != "Success":
            self.logger.warning("[ctrip_cal] %s->%s 接口未返回 Success", dep_city, arr_city)
            return []

        rows = data.get("priceList") or []
        best_by_day: Dict[str, dict] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            day = _parse_ctrip_date(row.get("departDate"))
            if not day or day not in target_dates:
                continue
            tp = row.get("totalPrice")
            if not isinstance(tp, (int, float)) or not math.isfinite(tp) or tp <= 50 or tp > 50000:
                continue
            cur = best_by_day.get(day)
            if cur is None or float(tp) < cur["price"]:
                direct_txt = str(row.get("directCalendarText") or "").strip()
                best_by_day[day] = {
                    "price": float(tp),
                    "airline": str(row.get("airLine") or "携程特惠").strip() or "携程特惠",
                    "flight_no": str(row.get("flightNo") or direct_txt or "含税低价").strip(),
                }

        for day, info in sorted(best_by_day.items()):
            results.append(
                FlightPrice(
                    platform=self.name,
                    from_city=route.from_code.upper(),
                    to_city=route.to_code.upper(),
                    depart_date=day,
                    price=info["price"],
                    airline=info["airline"],
                    flight_no=info["flight_no"],
                    extra=arr_city,
                )
            )

        time.sleep(random.uniform(0.25, 0.55))
        if results:
            win = min(results, key=lambda x: x.price)
            self.logger.info(
                "[ctrip_cal] %s(%s)->%s(%s) 一次拿满 %d/%d 天含税价，最低 %s ¥%.0f",
                route.from_name, dep_city, route.to_name, arr_city,
                len(results), len(target_dates), win.depart_date, win.price,
            )
        else:
            self.logger.warning("[ctrip_cal] %s(%s)->%s(%s) 暂无日历报价", route.from_name, dep_city, route.to_name, arr_city)
        return results
