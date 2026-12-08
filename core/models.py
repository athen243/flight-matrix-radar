"""数据模型"""
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import List


@dataclass
class FlightPrice:
    platform: str           # gflights / ctrip_intl / ctrip / fliggy / tongcheng / qunar / tuniu
    from_city: str          # 出发地（三字码）
    to_city: str            # 目的地归口代码（三字码，如曼谷统一记为 BKK）
    depart_date: str        # YYYY-MM-DD
    price: float            # 最低含税价（元）
    airline: str = ""       # 航司
    flight_no: str = ""     # 航班号或直飞/中转描述
    depart_time: str = ""   # HH:MM
    arrive_time: str = ""   # HH:MM
    fetched_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    extra: str = ""         # 备用字段（如实际落地机场 DMK/BKK）

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Route:
    from_code: str
    from_name: str
    to_code: str
    to_name: str
    dates: list
    alert_threshold: float = 0
    to_airports: List[str] = field(default_factory=list)
    group: str = "matrix"

    def __post_init__(self):
        if not self.to_airports:
            self.to_airports = [self.to_code]
