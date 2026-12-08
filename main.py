"""机票价格监控 主入口（支持单航线 routes 与多出发地×多目的地×90天全矩阵 matrix 模式）。"""
import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import yaml

from core.logger import setup_logger
from core.models import FlightPrice, Route
from core.storage import PriceStorage
from core.alerter import Alerter
from core.scheduler import run_scheduler
from core.notifier import build_notifier
from crawlers import REGISTRY


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _compute_all_matrix_dates(mcfg: dict) -> List[str]:
    bjt = timezone(timedelta(hours=8))
    today_bjt = datetime.now(bjt).date()
    if mcfg.get("rolling_days"):
        days = int(mcfg["rolling_days"])
        start = today_bjt + timedelta(days=1)
        return [(start + timedelta(days=i)).isoformat() for i in range(days)]
    if mcfg.get("start_date") and mcfg.get("end_date"):
        s = datetime.strptime(str(mcfg["start_date"]), "%Y-%m-%d").date()
        e = datetime.strptime(str(mcfg["end_date"]), "%Y-%m-%d").date()
        if s <= today_bjt:
            s = today_bjt + timedelta(days=1)
        span = max(0, (e - s).days + 1)
        return [(s + timedelta(days=i)).isoformat() for i in range(span)]
    return list(mcfg.get("dates") or [])


def _compute_matrix_dates(mcfg: dict, logger) -> List[str]:
    """计算 Google Flights 分片扫描日期列表（携程日历接口每次直接扫全部 90 天）。"""
    all_dates = _compute_all_matrix_dates(mcfg)
    if not all_dates:
        return []

    shards = max(1, int(mcfg.get("shards", 4)))
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")

    if event_name == "schedule" and shards > 1:
        # 按 24 小时均匀映射各定时班次到对应分片，交错切片覆盖全期
        utc_hour = datetime.now(timezone.utc).hour
        slot_hours = max(1, 24 // shards)
        shard_idx = (utc_hour // slot_hours) % shards
        selected = all_dates[shard_idx::shards]
        logger.info(
            "定时分片模式: 当前分片 %d/%d，本轮扫描 %d/%d 天 (%s ~ %s)",
            shard_idx + 1, shards, len(selected), len(all_dates), selected[0], selected[-1],
        )
        return selected

    step = max(1, int(mcfg.get("manual_step_days", 5)))
    if os.environ.get("FORCE_WECHAT_PUSH", "").lower() == "true":
        step = max(step, 15)  # 立即推微信模式采用快速抽样（6个代表日，约45秒出战报）
    selected = all_dates[0::step]
    logger.info(
        "全景抽样模式 (step=%d): 本轮扫描 %d/%d 天 (%s ~ %s)",
        step, len(selected), len(all_dates), selected[0], selected[-1],
    )
    return selected


def build_routes(cfg: dict, logger=None) -> List[Route]:
    routes: List[Route] = []
    matrix_dates: List[str] = []

    # 1. 优先支持 matrix 笛卡尔积配置
    mcfg = cfg.get("matrix")
    if isinstance(mcfg, dict):
        matrix_dates = _compute_matrix_dates(mcfg, logger) if logger else list(mcfg.get("dates") or [])
        origins = mcfg.get("origins") or []
        destinations = mcfg.get("destinations") or []
        default_th = float(mcfg.get("alert_threshold", 0) or 0)

        for orig in origins:
            oc = orig["code"].upper()
            oname = orig.get("name", oc)
            for dest in destinations:
                dc = dest["code"].upper()
                if oc == dc:
                    continue
                dname = dest.get("name", dc)
                th = float(dest.get("alert_threshold", default_th) or 0)
                airports = [a.upper() for a in (dest.get("airports") or [dc])]
                routes.append(
                    Route(
                        from_code=oc,
                        from_name=oname,
                        to_code=dc,
                        to_name=dname,
                        dates=matrix_dates,
                        alert_threshold=th,
                        to_airports=airports,
                        group="matrix",
                    )
                )

    # 2. 兼容附加的独立 routes 列表（未显式填写 dates 时自动沿用 matrix 90天日期列表）
    for r in cfg.get("routes") or []:
        r_dates = list(r.get("dates") or []) or matrix_dates
        routes.append(
            Route(
                from_code=r["from"].upper(),
                from_name=r.get("from_name", r["from"]),
                to_code=r["to"].upper(),
                to_name=r.get("to_name", r["to"]),
                dates=r_dates,
                alert_threshold=float(r.get("alert_threshold", 0) or 0),
                to_airports=[a.upper() for a in (r.get("airports") or [r["to"]])],
                group=str(r.get("group") or "extra"),
            )
        )
    return routes


def make_job(cfg: dict, logger, storage: PriceStorage, alerter: Alerter):
    crawler_cfg = cfg.get("crawler", {})
    platforms = cfg.get("platforms", ["gflights"])
    max_workers = int((cfg.get("matrix") or {}).get("max_workers", 10))

    def job():
        routes = build_routes(cfg, logger)
        all_90_dates = _compute_all_matrix_dates(cfg.get("matrix") or {})
        logger.info("===== 开始抓取：共 %d 条航线组合，平台=%s =====", len(routes), platforms)
        prices_by_key: Dict[str, List[FlightPrice]] = {}

        for pname in platforms:
            cls = REGISTRY.get(pname)
            if cls is None:
                logger.warning("未知平台: %s，已跳过", pname)
                continue

            if pname in ("ctrip_cal", "gflights") and len(routes) > 1:
                def _worker(rt: Route, _cls=cls, _pname=pname) -> tuple[str, List[FlightPrice]]:
                    c = _cls(crawler_cfg, logger)
                    if _pname == "ctrip_cal" and all_90_dates:
                        res = c.fetch_route(rt, full_dates=all_90_dates)
                    else:
                        res = c.fetch_route(rt)
                    return f"{rt.from_code}-{rt.to_code}", res

                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futs = [pool.submit(_worker, rt) for rt in routes]
                    for fut in as_completed(futs):
                        try:
                            rkey, prices = fut.result()
                            if prices:
                                storage.save_many(prices)
                                prices_by_key.setdefault(rkey, []).extend(prices)
                        except Exception as e:
                            logger.warning("并发抓取子任务异常: %s", e)
            else:
                c = cls(crawler_cfg, logger)
                for rt in routes:
                    rkey = f"{rt.from_code}-{rt.to_code}"
                    prices = c.safe_fetch(rt.from_code, rt.to_code, rt.dates)
                    if prices:
                        storage.save_many(prices)
                        prices_by_key.setdefault(rkey, []).extend(prices)

        if os.environ.get("FORCE_WECHAT_PUSH", "").lower() == "true":
            alerter.send_full_matrix_digest(routes, prices_by_key)
        else:
            alerter.check_and_alert_batch(routes, prices_by_key)
        logger.info("===== 本轮抓取结束 =====")

    return job


def main():
    ap = argparse.ArgumentParser(description="机票价格监控工具")
    ap.add_argument("-c", "--config", default="config.yaml", help="配置文件路径")
    ap.add_argument("--once", action="store_true", help="只运行一次后退出")
    ap.add_argument("--login", metavar="PLATFORM", help="登录指定平台并保存会话")
    args = ap.parse_args()

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        print(f"配置文件不存在: {cfg_path}", file=sys.stderr)
        sys.exit(1)
    cfg = load_config(str(cfg_path))

    out = cfg.get("output", {})
    logger = setup_logger(out.get("log_path", "logs/monitor.log"))
    storage = PriceStorage(out.get("db_path", "data/prices.db"))
    notifier = build_notifier(cfg.get("notifier"), logger)
    if notifier:
        logger.info("已启用推送: %s", type(notifier).__name__)
    notify_cfg = cfg.get("notifier") or {}
    alerter = Alerter(
        logger,
        notifier=notifier,
        storage=storage,
        push_drop_min=float(notify_cfg.get("push_drop_min", 30)),
        push_rise_min=float(notify_cfg.get("push_rise_min", 99999)),
    )

    if args.login:
        name = args.login.strip().lower()
        cls = REGISTRY.get(name)
        if cls is None:
            print(f"未知平台: {name}，可选: {list(REGISTRY)}", file=sys.stderr)
            sys.exit(2)
        crawler = cls(cfg.get("crawler", {}), logger)
        crawler.interactive_login()
        return

    job = make_job(cfg, logger, storage, alerter)

    if args.once:
        job()
        return

    sched_cfg = cfg.get("schedule", {})
    interval = int(sched_cfg.get("interval_minutes", 90))
    jitter = int(sched_cfg.get("jitter_minutes", 20))
    run_on_start = bool(sched_cfg.get("run_on_start", True))
    try:
        run_scheduler(job, interval, run_on_start, jitter_minutes=jitter)
    except (KeyboardInterrupt, SystemExit):
        logger.info("收到退出信号，停止监控")


if __name__ == "__main__":
    main()
