"""低价提醒 + 微信推送（支持单航线提醒与多航线 90 天防刷屏汇总推送）。"""
import logging
import os
from typing import Dict, List, Optional

from .models import FlightPrice, Route


class Alerter:
    def __init__(self, logger: logging.Logger, notifier=None, storage=None,
                 push_drop_min: float = 30, push_rise_min: float = 50):
        self.logger = logger
        self.notifier = notifier
        self.storage = storage
        self.push_drop_min = push_drop_min
        self.push_rise_min = push_rise_min

    # ---------- 批量矩阵防刷屏汇总推送 ----------
    def check_and_alert_batch(self, routes: List[Route], prices_by_key: Dict[str, List[FlightPrice]]):
        """将本轮所有破阈值的航线聚合为 1 条精华微信推送，避免 90 天多日期刷屏。"""
        triggered_items = []

        for route in routes:
            rkey = f"{route.from_code}-{route.to_code}"
            prices = prices_by_key.get(rkey) or []
            if not prices:
                continue

            best_cur = min(prices, key=lambda x: x.price)
            self.logger.info(
                "[矩阵汇总] %s→%s 本轮最低 %s ¥%.0f (%s %s)",
                route.from_name, route.to_name, best_cur.depart_date,
                best_cur.price, best_cur.airline, best_cur.flight_no,
            )

            if not route.alert_threshold or route.alert_threshold <= 0:
                continue

            hits = sorted(
                [p for p in prices if p.price <= route.alert_threshold],
                key=lambda x: (x.price, x.depart_date),
            )
            if not hits:
                continue

            # 按日期去重保留每天最低
            by_date: Dict[str, FlightPrice] = {}
            for h in hits:
                if h.depart_date not in by_date or h.price < by_date[h.depart_date].price:
                    by_date[h.depart_date] = h
            unique_hits = sorted(by_date.values(), key=lambda x: (x.price, x.depart_date))
            best_hit = unique_hits[0]

            state_key = f"matrix-{route.from_code}-{route.to_code}"
            last = self.storage.get_alert_state(state_key) if self.storage else None
            should_push, reason = self._should_push_matrix(best_hit.price, last)

            self.logger.warning(
                "[低价命中] %s→%s 最低 %s ¥%.0f (共%d天≤阈值¥%.0f, 上次推送¥%s) -> %s",
                route.from_name, route.to_name, best_hit.depart_date, best_hit.price,
                len(unique_hits), route.alert_threshold,
                f"{last:.0f}" if last else "-",
                "加入汇总推送" if should_push else f"跳过({reason})",
            )

            if should_push:
                triggered_items.append((route, best_hit, unique_hits, last, state_key))

        if not triggered_items or not self.notifier:
            return

        # 按最低价从低到高排序，合成 1 条微信消息
        triggered_items.sort(key=lambda item: item[1].price)
        top_route, top_p, _, _, _ = triggered_items[0]
        title = (
            f"✈️ 发现{len(triggered_items)}条低价航线！最低 "
            f"{top_route.from_name}→{top_route.to_name} ¥{top_p.price:.0f}"
        )

        lines = [
            "## 🎯 90天单程低价机票快报",
            "",
            f"本轮共扫描命中 **{len(triggered_items)}** 条低于目标价的航线（按含税最低价排序）：",
            "",
        ]
        for idx, (route, best_p, all_hits, last, _) in enumerate(triggered_items, 1):
            diff_tag = f"（较上次再降 ¥{last - best_p.price:.0f}）" if (last and best_p.price < last) else ""
            ap_code = (best_p.extra or route.to_code).upper()
            gf_url = self._build_view_url(route, best_p.depart_date, best_p.platform, ap_code)
            ctrip_url = (
                f"https://flights.ctrip.com/online/list/oneway-{route.from_code.lower()}-{ap_code.lower()}"
                f"?depdate={best_p.depart_date}&cabin=y_s&adult=1"
            )
            others = [
                f"`{h.depart_date[5:]}`(¥{h.price:.0f})"
                for h in all_hits[1:6]
            ]
            others_str = "、".join(others) if others else "仅此一天"

            lines.extend([
                f"### {idx}. {route.from_name}（{route.from_code}）→ {route.to_name}（{ap_code}）：**¥{best_p.price:.0f}** {diff_tag}",
                f"- **最便宜日期**：`{best_p.depart_date}` · {best_p.airline} {best_p.flight_no} ({best_p.depart_time}→{best_p.arrive_time})",
                f"- **目标阈值**：¥{route.alert_threshold:.0f} · **其余好价日**：{others_str}",
                f"- [👉 Google机票实价]({gf_url}) · [👉 携程单程直达]({ctrip_url})",
                "",
            ])

        gh_repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in gh_repo:
            owner, repo_name = gh_repo.split("/", 1)
            report_url = f"https://{owner}.github.io/{repo_name}/data/report.html"
            lines.append("---")
            lines.append(f"📊 [点击打开全矩阵 90 天比价大盘]({report_url})")

        ok = self.notifier.send(title, "\n".join(lines))
        if ok and self.storage:
            for _, best_p, _, _, state_key in triggered_items:
                self.storage.set_alert_state(state_key, best_p.price)

    def _should_push_matrix(self, cur: float, last: Optional[float]):
        if last is None:
            return True, "首次破阈值"
        diff = cur - last
        if diff <= -self.push_drop_min:
            return True, f"再创新低降¥{-diff:.0f}"
        return False, f"未创新低(当前¥{cur:.0f} vs 已推¥{last:.0f})"

    # ---------- 保留原有单航线兼容逻辑 ----------
    def check_and_alert(self, route: Route, prices: List[FlightPrice]):
        if not prices:
            return
        rkey = f"{route.from_code}-{route.to_code}"
        self.check_and_alert_batch([route], {rkey: prices})

    def _build_view_url(self, route: Route, date: str, platform: str, ap_override: str = "") -> str:
        to_ap = ap_override or route.to_code
        if platform == "gflights":
            return (
                f"https://www.google.com/travel/flights?q=Flights+from+{route.from_code}"
                f"+to+{to_ap}+on+{date}&curr=CNY&hl=zh-CN"
            )
        if platform == "ctrip_intl":
            return (
                f"https://flights.ctrip.com/online/list/oneway-{route.from_code.lower()}-{to_ap.lower()}"
                f"?depdate={date}&cabin=y_s&adult=1"
            )
        if platform == "ctrip":
            return (
                "https://m.ctrip.com/html5/flight/taro/first?from=inner"
                f"&tripType=ONE_WAY&dcity={route.from_code}&acity={to_ap}&ddate={date}"
            )
        return (
            f"https://flights.ctrip.com/online/list/oneway-{route.from_code.lower()}-{to_ap.lower()}"
            f"?depdate={date}&cabin=y_s&adult=1"
        )
