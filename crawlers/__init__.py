"""爬虫模块"""
from .base import BaseCrawler
from .ctrip import CtripCrawler
from .ctrip_calendar import CtripCalendarCrawler
from .ctrip_intl import CtripIntlCrawler
from .fliggy import FliggyCrawler
from .google_flights import GoogleFlightsCrawler
from .tongcheng import TongchengCrawler
from .qunar import QunarCrawler
from .tuniu import TuniuCrawler

REGISTRY = {
    "ctrip": CtripCrawler,
    "ctrip_cal": CtripCalendarCrawler,
    "ctrip_intl": CtripIntlCrawler,
    "fliggy": FliggyCrawler,
    "gflights": GoogleFlightsCrawler,
    "tongcheng": TongchengCrawler,
    "qunar": QunarCrawler,
    "tuniu": TuniuCrawler,
}

__all__ = [
    "BaseCrawler",
    "CtripCrawler",
    "CtripCalendarCrawler",
    "CtripIntlCrawler",
    "FliggyCrawler",
    "GoogleFlightsCrawler",
    "TongchengCrawler",
    "QunarCrawler",
    "TuniuCrawler",
    "REGISTRY",
]
