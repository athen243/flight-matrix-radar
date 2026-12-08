"""从 SQLite 聚合未来 90 天多分片最新报价，生成二维交叉比价矩阵与目的地排行榜 JSON。"""
import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/prices.db")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--out", default="docs/data/latest.json")
    ap.add_argument("--window-hours", type=int, default=36,
                    help="合并最近 N 小时内各分片抓取到的最新价格（默认 36h 覆盖全天4轮分片）")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print("DB not found, skipping export")
        return

    cfg = {}
    cfg_path = Path(args.config)
    if cfg_path.exists():
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    mcfg = cfg.get("matrix") or {}
    city_names: dict[str, str] = {}
    thresholds: dict[str, float] = {}
    cfg_origins: list[str] = []
    cfg_dests: list[str] = []

    for o in (mcfg.get("origins") or []):
        c = o["code"].upper()
        city_names[c] = o.get("name", c)
        cfg_origins.append(c)

    for d in (mcfg.get("destinations") or []):
        c = d["code"].upper()
        city_names[c] = d.get("name", c)
        thresholds[c] = float(d.get("alert_threshold", 0) or 0)
        cfg_dests.append(c)

    extra_route_defs: list[dict] = []
    for r in (cfg.get("routes") or []):
        fc, tc = r["from"].upper(), r["to"].upper()
        fn = r.get("from_name", fc)
        tn = r.get("to_name", tc)
        th = float(r.get("alert_threshold", 0) or 0)
        grp = str(r.get("group") or "extra")
        city_names.setdefault(fc, fn)
        city_names.setdefault(tc, tn)
        extra_route_defs.append({
            "from": fc,
            "from_name": fn,
            "to": tc,
            "to_name": tn,
            "threshold": th,
            "group": grp,
        })

    con = sqlite3.connect(str(db))
    latest_ts = con.execute("SELECT MAX(fetched_at) FROM flight_prices").fetchone()[0]
    if not latest_ts:
        con.close()
        print("No data in DB")
        return

    bjt = timezone(timedelta(hours=8))
    today_str = datetime.now(bjt).date().isoformat()
    cutoff = (datetime.fromisoformat(latest_ts) - timedelta(hours=args.window_hours)).isoformat(sep=" ")

    # 取每个 (from_city, to_city, depart_date) 最新抓取的一条记录，仅保留未来出发日期且在当前配置的航点池内
    rows = con.execute(
        """
        SELECT platform, UPPER(from_city), UPPER(to_city), depart_date, price,
               airline, flight_no, depart_time, arrive_time, fetched_at, COALESCE(extra, '')
        FROM flight_prices
        WHERE fetched_at >= ? AND depart_date >= ?
        ORDER BY fetched_at ASC
        """,
        (cutoff, today_str),
    ).fetchall()
    con.close()

    # 分离 matrix 去程航线与独立返程航线，避免交叉污染 7×6 矩阵
    matrix_pairs = {(o, d) for o in cfg_origins for d in cfg_dests if o != d}
    extra_pairs = {(r["from"], r["to"]) for r in extra_route_defs}
    valid_pairs = matrix_pairs | extra_pairs

    # 按 (平台, 出发地, 目的地, 日期) 先保留最新一条，再跨平台（携程日历 vs Google机票）取最低含税价
    CTRIP_CITY_MAP = {"TFU": "ctu", "PVG": "sha", "XIY": "sia", "PEK": "bjs", "PKX": "bjs", "DMK": "bkk"}
    latest_by_plat_triple: dict[tuple, dict] = {}
    for r in rows:
        plat, fc, tc, d = r[0], r[1], r[2], r[3]
        fno = r[6] or ""
        if "中转3次" in fno or "中转4次" in fno:
            # 过滤旧缓存中绕飞3次以上的异常废票（如 ¥10639）
            continue
        if valid_pairs and (fc, tc) not in valid_pairs:
            continue
        ap_actual = (r[10] or tc).upper()
        gf_to = ap_actual if plat == "gflights" else tc
        latest_by_plat_triple[(plat, fc, tc, d)] = {
            "platform": plat,
            "from": fc,
            "from_name": city_names.get(fc, fc),
            "to": tc,
            "to_name": city_names.get(tc, tc),
            "to_airport": gf_to,
            "ctrip_from": CTRIP_CITY_MAP.get(fc, fc.lower()),
            "ctrip_to": CTRIP_CITY_MAP.get(gf_to, gf_to.lower()),
            "gf_to": gf_to,
            "date": d,
            "price": float(r[4]),
            "airline": r[5] or "",
            "flight_no": fno,
            "depart_time": r[7] or "",
            "arrive_time": r[8] or "",
            "fetched_at": r[9],
        }

    latest_by_triple: dict[tuple, dict] = {}
    for (_, fc, tc, d), rec in latest_by_plat_triple.items():
        cur = latest_by_triple.get((fc, tc, d))
        if cur is None or rec["price"] < cur["price"]:
            latest_by_triple[(fc, tc, d)] = rec

    records = list(latest_by_triple.values())
    if not records:
        print("No matching future records in DB window")
        return

    matrix_records = [r for r in records if not matrix_pairs or (r["from"], r["to"]) in matrix_pairs]
    extra_records = [r for r in records if (r["from"], r["to"]) in extra_pairs]

    origins_order = cfg_origins or sorted({r["from"] for r in matrix_records})
    dests_order = cfg_dests or sorted({r["to"] for r in matrix_records})

    # 1. 构建二维矩阵网格 matrix_grid[origin][dest] = 90天内最低单程记录 + 可选好价天数
    matrix_grid: dict[str, dict] = {o: {} for o in origins_order}
    by_pair: dict[tuple, list[dict]] = {}
    by_dest: dict[str, list[dict]] = {d: [] for d in dests_order}

    for rec in matrix_records:
        by_pair.setdefault((rec["from"], rec["to"]), []).append(rec)
        by_dest.setdefault(rec["to"], []).append(rec)

    for (o, d), lst in by_pair.items():
        lst_sorted = sorted(lst, key=lambda x: (x["price"], x["date"]))
        best = lst_sorted[0]
        th = thresholds.get(d, 0)
        deal_count = sum(1 for x in lst_sorted if th > 0 and x["price"] <= th)
        gf_to = best["gf_to"]
        c_from = best.get("ctrip_from", o.lower())
        c_to = best.get("ctrip_to", gf_to.lower())
        matrix_grid.setdefault(o, {})[d] = {
            "min_price": best["price"],
            "best_date": best["date"],
            "airline": best["airline"],
            "flight_no": best["flight_no"],
            "depart_time": best["depart_time"],
            "arrive_time": best["arrive_time"],
            "to_airport": gf_to,
            "scanned_days": len(lst_sorted),
            "deal_days": deal_count,
            "below_threshold": bool(th > 0 and best["price"] <= th),
            "ctrip_url": f"https://flights.ctrip.com/online/list/oneway-{c_from}-{c_to}?depdate={best['date']}&cabin=y_s&adult=1",
            "gflights_url": f"https://www.google.com/travel/flights?q=Flights+from+{o}+to+{gf_to}+on+{best['date']}&curr=CNY&hl=zh-CN",
        }

    # 2. 构建 6 大目的地全场最低排行榜 leaderboard + 每个目的地前 45 条低价明细
    leaderboard = []
    details_by_dest: dict[str, list[dict]] = {}

    for d in dests_order:
        dlst = sorted(by_dest.get(d) or [], key=lambda x: (x["price"], x["date"]))
        th = thresholds.get(d, 0)
        if dlst:
            win = dlst[0]
            gf_to = win["gf_to"]
            w_from = win.get("ctrip_from", win["from"].lower())
            w_to = win.get("ctrip_to", gf_to.lower())
            leaderboard.append({
                "to": d,
                "to_name": city_names.get(d, d),
                "threshold": th,
                "min_price": win["price"],
                "best_from": win["from"],
                "best_from_name": win["from_name"],
                "best_date": win["date"],
                "airline": win["airline"],
                "flight_no": win["flight_no"],
                "depart_time": win["depart_time"],
                "arrive_time": win["arrive_time"],
                "below_threshold": bool(th > 0 and win["price"] <= th),
                "ctrip_url": f"https://flights.ctrip.com/online/list/oneway-{w_from}-{w_to}?depdate={win['date']}&cabin=y_s&adult=1",
                "gflights_url": f"https://www.google.com/travel/flights?q=Flights+from+{win['from']}+to+{gf_to}+on+{win['date']}&curr=CNY&hl=zh-CN",
            })
        else:
            leaderboard.append({
                "to": d,
                "to_name": city_names.get(d, d),
                "threshold": th,
                "min_price": None,
            })

        top_rows = []
        for x in dlst[:45]:
            gf_to = x["gf_to"]
            x_from = x.get("ctrip_from", x["from"].lower())
            x_to = x.get("ctrip_to", gf_to.lower())
            top_rows.append({
                **x,
                "below_threshold": bool(th > 0 and x["price"] <= th),
                "ctrip_url": f"https://flights.ctrip.com/online/list/oneway-{x_from}-{x_to}?depdate={x['date']}&cabin=y_s&adult=1",
                "gflights_url": f"https://www.google.com/travel/flights?q=Flights+from+{x['from']}+to+{gf_to}+on+{x['date']}&curr=CNY&hl=zh-CN",
            })
        details_by_dest[d] = top_rows

    # 3. 构建专项返程监控汇总 extra_routes & 分组排期明细 extra_details
    GROUP_LABELS = {
        "return_cmb_bkk": "🔄 科伦坡→曼谷",
        "return_cmb_cn": "🔄 科伦坡→国内",
        "return_bkk_cn": "🔄 曼谷→国内",
    }
    by_extra_pair: dict[tuple, list[dict]] = {}
    for rec in extra_records:
        by_extra_pair.setdefault((rec["from"], rec["to"]), []).append(rec)

    extra_routes: list[dict] = []
    extra_groups_seen: list[str] = []
    by_group_rows: dict[str, list[dict]] = {}

    for ed in extra_route_defs:
        fc, tc, th, grp = ed["from"], ed["to"], ed["threshold"], ed["group"]
        if grp not in extra_groups_seen:
            extra_groups_seen.append(grp)
        elst = sorted(by_extra_pair.get((fc, tc)) or [], key=lambda x: (x["price"], x["date"]))
        if elst:
            best = elst[0]
            deal_count = sum(1 for x in elst if th > 0 and x["price"] <= th)
            gf_to = best["gf_to"]
            c_from = best["ctrip_from"]
            c_to = best["ctrip_to"]
            extra_routes.append({
                "from": fc,
                "from_name": ed["from_name"],
                "to": tc,
                "to_name": ed["to_name"],
                "group": grp,
                "threshold": th,
                "min_price": best["price"],
                "best_date": best["date"],
                "airline": best["airline"],
                "flight_no": best["flight_no"],
                "depart_time": best["depart_time"],
                "arrive_time": best["arrive_time"],
                "to_airport": best["to_airport"],
                "scanned_days": len(elst),
                "deal_days": deal_count,
                "below_threshold": bool(th > 0 and best["price"] <= th),
                "ctrip_url": f"https://flights.ctrip.com/online/list/oneway-{c_from}-{c_to}?depdate={best['date']}&cabin=y_s&adult=1",
                "gflights_url": f"https://www.google.com/travel/flights?q=Flights+from+{fc}+to+{gf_to}+on+{best['date']}&curr=CNY&hl=zh-CN",
            })
            for x in elst:
                x_gf_to = x["gf_to"]
                by_group_rows.setdefault(grp, []).append({
                    **x,
                    "below_threshold": bool(th > 0 and x["price"] <= th),
                    "ctrip_url": f"https://flights.ctrip.com/online/list/oneway-{x['ctrip_from']}-{x['ctrip_to']}?depdate={x['date']}&cabin=y_s&adult=1",
                    "gflights_url": f"https://www.google.com/travel/flights?q=Flights+from+{fc}+to+{x_gf_to}+on+{x['date']}&curr=CNY&hl=zh-CN",
                })
        else:
            extra_routes.append({
                "from": fc,
                "from_name": ed["from_name"],
                "to": tc,
                "to_name": ed["to_name"],
                "group": grp,
                "threshold": th,
                "min_price": None,
            })

    extra_groups = [{"code": g, "name": GROUP_LABELS.get(g, g)} for g in extra_groups_seen]
    extra_details = {
        g: sorted(by_group_rows.get(g) or [], key=lambda x: (x["price"], x["date"]))[:45]
        for g in extra_groups_seen
    }

    all_dates = sorted({r["date"] for r in records})
    payload = {
        "ok": True,
        "data": {
            "meta": {
                "query_time": latest_ts,
                "date_min": all_dates[0] if all_dates else "",
                "date_max": all_dates[-1] if all_dates else "",
                "unique_dates_count": len(all_dates),
                "total_records": len(records),
                "rolling_days": int(mcfg.get("rolling_days", 90) or 90),
            },
            "origins": [{"code": o, "name": city_names.get(o, o)} for o in origins_order],
            "destinations": [
                {"code": d, "name": city_names.get(d, d), "threshold": thresholds.get(d, 0)}
                for d in dests_order
            ],
            "leaderboard": leaderboard,
            "matrix_grid": matrix_grid,
            "details_by_dest": details_by_dest,
            "extra_routes": extra_routes,
            "extra_groups": extra_groups,
            "extra_details": extra_details,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Exported {len(records)} matrix records across {len(all_dates)} dates → {out}")


if __name__ == "__main__":
    main()
