"""低价提醒 + 微信推送（支持单航线提醒与多航线 90 天防刷屏汇总推送）。"""
import logging
import os
from typing import Dict, List, Optional

from .models import FlightPrice, Route

CTRIP_CITY_MAP = {
    "TFU": "ctu",
    "PVG": "sha",
    "XIY": "sia",
    "PEK": "bjs",
    "PKX": "bjs",
    "DMK": "bkk",
}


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
            gf_to = self._gflights_to_code(route, best_p)
            gf_url = self._gflights_url(route, best_p)
            ctrip_url = self._ctrip_url(route.from_code, gf_to, best_p.depart_date)
            others = [
                f"`{h.depart_date[5:]}`(¥{h.price:.0f})"
                for h in all_hits[1:6]
            ]
            others_str = "、".join(others) if others else "仅此一天"

            lines.extend([
                f"### {idx}. {route.from_name}（{route.from_code}）→ {route.to_name}（{gf_to}）：**¥{best_p.price:.0f}** {diff_tag}",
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

    def _collect_best_candidates(
        self, rlist: List[Route], prices_by_key: Dict[str, List[FlightPrice]]
    ) -> List[tuple[Route, FlightPrice]]:
        """合并本轮抓取与 SQLite 历史缓存中的未来日期报价。"""
        all_candidates: List[tuple[Route, FlightPrice]] = []
        for rt in rlist:
            rkey = f"{rt.from_code}-{rt.to_code}"
            for p in (prices_by_key.get(rkey) or []):
                all_candidates.append((rt, p))
        if self.storage:
            with self.storage._conn() as c:
                for rt in rlist:
                    row = c.execute(
                        "SELECT platform, from_city, to_city, depart_date, price, airline, "
                        "flight_no, depart_time, arrive_time, fetched_at, COALESCE(extra,'') "
                        "FROM flight_prices WHERE UPPER(from_city)=? AND UPPER(to_city)=? "
                        "AND depart_date >= date('now') "
                        "AND COALESCE(flight_no,'') NOT LIKE '%中转3次%' "
                        "AND COALESCE(flight_no,'') NOT LIKE '%中转4次%' "
                        "ORDER BY price ASC LIMIT 1",
                        (rt.from_code.upper(), rt.to_code.upper()),
                    ).fetchone()
                    if row:
                        all_candidates.append((rt, FlightPrice(
                            platform=row[0], from_city=row[1], to_city=row[2],
                            depart_date=row[3], price=float(row[4]), airline=row[5] or "",
                            flight_no=row[6] or "", depart_time=row[7] or "",
                            arrive_time=row[8] or "", fetched_at=row[9], extra=row[10] or "",
                        )))
        all_candidates.sort(key=lambda x: (x[1].price, x[1].depart_date))
        return all_candidates

    def send_full_matrix_digest(self, routes: List[Route], prices_by_key: Dict[str, List[FlightPrice]]) -> bool:
        """强制发送当前全矩阵各目的地最低单程汇总卡片到微信（含专项返程监控）。"""
        if not self.notifier:
            self.logger.warning("未配置推送通道，无法发送全矩阵汇总")
            return False

        matrix_routes = [rt for rt in routes if getattr(rt, "group", "matrix") == "matrix"]
        extra_routes = [rt for rt in routes if getattr(rt, "group", "matrix") != "matrix"]

        # 1. 去程矩阵按目的地归口
        by_dest: Dict[str, tuple[Route, FlightPrice, List[FlightPrice]]] = {}
        dest_routes: Dict[str, List[Route]] = {}
        for rt in matrix_routes:
            dest_routes.setdefault(rt.to_code, []).append(rt)

        for dc, rlist in dest_routes.items():
            all_candidates = self._collect_best_candidates(rlist, prices_by_key)
            if all_candidates:
                win_rt, win_p = all_candidates[0]
                by_dest[dc] = (win_rt, win_p, [x[1] for x in all_candidates[:5]])

        # 2. 专项返程监控按单条航线归口（避免 CMB->BKK 与去程 BKK 冲突）
        extra_best_list: List[tuple[Route, FlightPrice]] = []
        for rt in extra_routes:
            cands = self._collect_best_candidates([rt], prices_by_key)
            if cands:
                extra_best_list.append(cands[0])
        extra_best_list.sort(key=lambda x: (x[1].price, x[1].depart_date))

        if not by_dest and not extra_best_list:
            return self.notifier.send("✈️ 机票矩阵雷达已运行", "本轮暂未抓取到有效报价，请稍后查看在线大盘。")

        ranked = sorted(by_dest.values(), key=lambda x: x[1].price)
        if ranked:
            top_rt, top_p, _ = ranked[0]
        else:
            top_rt, top_p = extra_best_list[0]
        title = f"📊 90天机票矩阵战报：最低 {top_rt.from_name}→{top_rt.to_name} ¥{top_p.price:.0f}"

        lines: List[str] = []
        if ranked:
            lines.extend([
                "## 🌏 7出发地 × 6目的地 · 90天最低单程汇总",
                "",
                "当前各目的地全网最优出发城市与含税底价排行：",
                "",
            ])
            for idx, (rt, bp, _) in enumerate(ranked, 1):
                gf_to = self._gflights_to_code(rt, bp)
                gf_url = self._gflights_url(rt, bp)
                ctrip_url = self._ctrip_url(rt.from_code, gf_to, bp.depart_date)
                status = "🔥 **已破目标价**" if (rt.alert_threshold and bp.price <= rt.alert_threshold) else f"目标 ≤¥{rt.alert_threshold:.0f}"
                lines.extend([
                    f"### {idx}. {rt.to_name}（{gf_to}）：最低 **¥{bp.price:.0f}**（{status}）",
                    f"- **最优走法**：**{rt.from_name}（{rt.from_code}）出发** · `{bp.depart_date}` · {bp.airline} {bp.flight_no} ({bp.depart_time}→{bp.arrive_time})",
                    f"- [👉 携程单程直达]({ctrip_url}) · [👉 Google机票实价]({gf_url})",
                    "",
                ])

        if extra_best_list:
            lines.extend([
                "---",
                "## 🔄 专项返程监控汇总（科伦坡 / 曼谷出发）",
                "",
            ])
            for idx, (rt, bp) in enumerate(extra_best_list, 1):
                gf_to = self._gflights_to_code(rt, bp)
                gf_url = self._gflights_url(rt, bp)
                ctrip_url = self._ctrip_url(rt.from_code, gf_to, bp.depart_date)
                status = "🔥 **已破目标价**" if (rt.alert_threshold and bp.price <= rt.alert_threshold) else f"目标 ≤¥{rt.alert_threshold:.0f}"
                lines.extend([
                    f"### {idx}. {rt.from_name} → {rt.to_name}（{gf_to}）：**¥{bp.price:.0f}**（{status}）",
                    f"- `{bp.depart_date}` · {bp.airline} {bp.flight_no} ({bp.depart_time}→{bp.arrive_time})",
                    f"- [👉 携程单程直达]({ctrip_url}) · [👉 Google机票实价]({gf_url})",
                    "",
                ])

        gh_repo = os.environ.get("GITHUB_REPOSITORY", "lisanchuan1014-ctrl/flight-matrix-radar")
        if "/" in gh_repo:
            owner, repo_name = gh_repo.split("/", 1)
            report_url = f"https://{owner}.github.io/{repo_name}/data/report.html"
            lines.append("---")
            lines.append(f"🗺️ [点击查看完整二维比价与返程大盘]({report_url})")

        return self.notifier.send(title, "\n".join(lines))

    def _gflights_to_code(self, route: Route, price: FlightPrice) -> str:
        """仅当 Google Flights 返回实际落点机场（如 DMK/BKK）时采用 extra；避免携程城市码 SIA/SHA 误入 Google 链接。"""
        ap = (price.extra or "").strip().upper()
        if price.platform == "gflights" and ap:
            return ap
        return route.to_code.upper()

    def _ctrip_url(self, from_code: str, to_code: str, date: str) -> str:
        c_from = CTRIP_CITY_MAP.get(from_code.upper(), from_code.lower())
        c_to = CTRIP_CITY_MAP.get(to_code.upper(), to_code.lower())
        return f"https://flights.ctrip.com/online/list/oneway-{c_from}-{c_to}?depdate={date}&cabin=y_s&adult=1"

    def _gflights_url(self, route: Route, price: FlightPrice) -> str:
        gf_to = self._gflights_to_code(route, price)
        return (
            f"https://www.google.com/travel/flights?q=Flights+from+{route.from_code.upper()}"
            f"+to+{gf_to}+on+{price.depart_date}&curr=CNY&hl=zh-CN"
        )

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
