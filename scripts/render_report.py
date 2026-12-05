"""渲染 90 天「多出发地 × 多目的地」二维交叉比价矩阵与排行榜大盘 HTML。"""
import argparse
import html as html_mod
import json
import sys
import traceback
from pathlib import Path

CSS = """
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#f3f5fa;--card:#ffffff;--border:#e5e7eb;--text:#111827;--sub:#6b7280;
  --accent:#2563eb;--red:#dc2626;--green:#059669;--green-bg:#ecfdf5;
  --win-bg:#fef2f2;--radius:16px;--shadow:0 4px 16px rgba(15,23,42,.06)
}
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--text);line-height:1.5}
.page{max-width:1180px;margin:0 auto;padding:24px 16px 64px}
.hero{background:linear-gradient(135deg,#0f172a 0%,#1e40af 55%,#3b82f6 100%);
  border-radius:var(--radius);padding:28px 32px;margin-bottom:22px;color:#fff;position:relative;overflow:hidden}
.hero::after{content:'✈️';position:absolute;right:26px;top:50%;transform:translateY(-50%);font-size:68px;opacity:.14;pointer-events:none}
.hero h1{font-size:22px;font-weight:800;margin-bottom:6px;letter-spacing:.01em}
.hero .sub{color:rgba(255,255,255,.82);font-size:13px;display:flex;flex-wrap:wrap;gap:14px}
.pill{background:rgba(255,255,255,.16);padding:2px 10px;border-radius:99px;font-size:12px}

.sec-title{font-size:15px;font-weight:700;color:#1e293b;margin-bottom:14px;display:flex;align-items:center;gap:8px}
.sec-title::before{content:'';width:4px;height:16px;background:var(--accent);border-radius:2px;display:inline-block}

.lb-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px;margin-bottom:22px}
.lb-card{background:var(--card);border-radius:14px;padding:16px;box-shadow:var(--shadow);border:1.5px solid transparent;display:flex;flex-direction:column;justify-content:space-between;transition:transform .15s}
.lb-card:hover{transform:translateY(-2px)}
.lb-card.deal{border-color:#34d399;background:linear-gradient(180deg,#ffffff 0%,#f0fdf4 100%)}
.lb-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}
.lb-dest{font-size:16px;font-weight:800}
.lb-code{font-size:11px;color:var(--sub);font-weight:600;background:#f1f5f9;padding:1px 6px;border-radius:4px}
.lb-price{font-size:26px;font-weight:900;color:var(--red);margin:4px 0}
.lb-meta{font-size:12px;color:var(--sub);margin-bottom:10px}
.lb-badge{display:inline-block;font-size:11px;font-weight:700;color:var(--green);background:var(--green-bg);padding:1px 7px;border-radius:5px;margin-bottom:6px}
.lb-links{display:flex;gap:6px;margin-top:auto}
.btn-xs{flex:1;text-align:center;text-decoration:none;font-size:11px;font-weight:600;padding:5px 6px;border-radius:6px;transition:opacity .15s}
.btn-xs:hover{opacity:.85}
.btn-ctrip{background:#eff6ff;color:#1d4ed8}
.btn-gf{background:#f1f5f9;color:#334155}

.card{background:var(--card);border-radius:var(--radius);padding:22px;margin-bottom:20px;box-shadow:var(--shadow)}
.hint{font-size:12px;color:var(--sub);margin-bottom:12px}
.table-wrap{overflow-x:auto;border-radius:10px;border:1px solid var(--border)}
table{width:100%;border-collapse:collapse;font-size:13px;min-width:740px}
th{padding:11px 10px;background:#f8fafc;color:#475569;font-weight:700;border-bottom:2px solid var(--border);text-align:center}
th.row-hd{text-align:left;position:sticky;left:0;background:#f8fafc;z-index:2}
td{padding:10px 8px;border-bottom:1px solid #f1f5f9;text-align:center;vertical-align:middle}
td.row-hd{text-align:left;font-weight:700;background:#fff;position:sticky;left:0;z-index:1;border-right:1px solid #f1f5f9;white-space:nowrap}
tr:last-child td{border-bottom:none}

.mcell{display:block;text-decoration:none;color:inherit;padding:6px 4px;border-radius:8px;transition:background .15s}
.mcell:hover{background:#eff6ff}
.mcell.deal{background:var(--green-bg)}
.mcell.win{background:var(--win-bg);outline:1.5px solid #fca5a5}
.mp{font-size:16px;font-weight:800;color:#1e293b}
.mcell.deal .mp{color:var(--green)}
.mcell.win .mp{color:var(--red);font-size:17px}
.md{font-size:11px;color:var(--sub);margin-top:2px}
.wtag{display:inline-block;font-size:10px;font-weight:700;background:#dc2626;color:#fff;padding:0 5px;border-radius:4px;margin-left:3px;vertical-align:text-top}
.dtag{display:inline-block;font-size:10px;font-weight:700;background:#059669;color:#fff;padding:0 5px;border-radius:4px;margin-left:3px;vertical-align:text-top}
.na{color:#cbd5e1;font-size:13px}

.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.tab{padding:7px 14px;border-radius:8px;border:1.5px solid var(--border);background:#f8fafc;color:#475569;font-size:13px;font-weight:600;cursor:pointer}
.tab.active{background:var(--accent);color:#fff;border-color:var(--accent)}
.footer{text-align:center;color:#94a3b8;font-size:12px;margin-top:24px}
"""


def e(s) -> str:
    return html_mod.escape(str(s or ""))


def render_html(data: dict) -> str:
    meta = data["meta"]
    origins = data["origins"]
    dests = data["destinations"]
    lb = data["leaderboard"]
    grid = data["matrix_grid"]
    details = data["details_by_dest"]

    # 1. 顶部排行榜卡片
    lb_cards = []
    for item in sorted(lb, key=lambda x: (x["min_price"] is None, x["min_price"] or 999999)):
        if item.get("min_price") is None:
            lb_cards.append(
                f"<div class='lb-card'>"
                f"<div class='lb-top'><span class='lb-dest'>{e(item['to_name'])}</span><span class='lb-code'>{e(item['to'])}</span></div>"
                f"<div class='lb-price na'>待放舱</div>"
                f"<div class='lb-meta'>目标 ≤ ¥{item['threshold']:.0f}</div>"
                f"</div>"
            )
            continue
        deal_cls = " deal" if item.get("below_threshold") else ""
        badge = f"<div class='lb-badge'>🔥 已破目标价 ≤¥{item['threshold']:.0f}</div>" if item.get("below_threshold") else f"<div class='lb-meta' style='margin-bottom:4px'>目标阈值: ¥{item['threshold']:.0f}</div>"
        lb_cards.append(
            f"<div class='lb-card{deal_cls}'>"
            f"<div>"
            f"<div class='lb-top'><span class='lb-dest'>{e(item['to_name'])}</span><span class='lb-code'>{e(item['to'])}</span></div>"
            f"<div class='lb-price'>¥{item['min_price']:.0f}</div>"
            f"{badge}"
            f"<div class='lb-meta'><b>{e(item['best_from_name'])}</b>出发 · {e(item['best_date'])}<br>{e(item['airline'])} {e(item['flight_no'])}</div>"
            f"</div>"
            f"<div class='lb-links'>"
            f"<a class='btn-xs btn-ctrip' href='{e(item['ctrip_url'])}' target='_blank' rel='noopener'>携程订票</a>"
            f"<a class='btn-xs btn-gf' href='{e(item['gflights_url'])}' target='_blank' rel='noopener'>Google实价</a>"
            f"</div>"
            f"</div>"
        )

    # 找每一列（目的地）的全列最低价以高亮最优出发城市
    col_min: dict[str, float] = {}
    for d in dests:
        dc = d["code"]
        vals = [
            grid.get(o["code"], {}).get(dc, {}).get("min_price")
            for o in origins
        ]
        vals = [v for v in vals if v is not None]
        if vals:
            col_min[dc] = min(vals)

    # 2. 二维交叉矩阵表
    th_cols = "".join(
        f"<th>{e(d['name'])}<br><span style='font-weight:400;font-size:11px;color:#64748b'>{e(d['code'])} · 阈值¥{d['threshold']:.0f}</span></th>"
        for d in dests
    )
    matrix_rows = []
    for o in origins:
        oc, oname = o["code"], o["name"]
        tds = [f"<td class='row-hd'>{e(oname)} <span style='color:#94a3b8;font-weight:500;font-size:11px'>{e(oc)}</span></td>"]
        for d in dests:
            dc = d["code"]
            cell = grid.get(oc, {}).get(dc)
            if not cell:
                tds.append("<td class='na'>—</td>")
                continue
            p = cell["min_price"]
            is_win = (dc in col_min and p == col_min[dc])
            is_deal = cell.get("below_threshold", False)
            cls = "mcell win" if is_win else ("mcell deal" if is_deal else "mcell")
            tag = "<span class='wtag'>最低</span>" if is_win else ("<span class='dtag'>好价</span>" if is_deal else "")
            short_date = cell["best_date"][5:]
            al_short = (cell["airline"] or "").split("/")[0][:6]
            dname = d["name"]
            bdate = cell["best_date"]
            curl = cell["ctrip_url"]
            fno = cell["flight_no"]
            tds.append(
                f"<td>"
                f"<a class='{cls}' href='{e(curl)}' target='_blank' rel='noopener' "
                f"title='点击跳转携程预订 {e(oname)}→{e(dname)} {e(bdate)}'>"
                f"<div class='mp'>¥{p:.0f}{tag}</div>"
                f"<div class='md'>{e(short_date)} · {e(al_short)} {e(fno)}</div>"
                f"</a>"
                f"</td>"
            )
        matrix_rows.append("<tr>" + "".join(tds) + "</tr>")

    # 3. 底部按目的地切换的前45条低价日期明细 JS
    details_json = json.dumps(details, ensure_ascii=False)
    dests_json = json.dumps(dests, ensure_ascii=False)

    js = f"""
const DETAILS = {details_json};
const DESTS = {dests_json};
let curDest = DESTS.length ? DESTS[0].code : '';

function esc(s) {{
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}

function renderTabs() {{
  const box = document.getElementById('dtabs');
  box.innerHTML = DESTS.map(d => {{
    const cnt = (DETAILS[d.code] || []).length;
    const cls = d.code === curDest ? 'tab active' : 'tab';
    return `<button class="${{cls}}" onclick="pickDest('${{d.code}}')">${{esc(d.name)}} (${{d.code}}) · ${{cnt}}条</button>`;
  }}).join('');
}}

function renderDetailTable() {{
  const tbody = document.getElementById('dtbody');
  const rows = DETAILS[curDest] || [];
  if (!rows.length) {{
    tbody.innerHTML = `<tr><td colspan="6" class="na" style="padding:28px">当前分片暂无报价，等待下一轮自动扫描补充</td></tr>`;
    return;
  }}
  tbody.innerHTML = rows.map(r => {{
    const badge = r.below_threshold ? `<span class="dtag">破阈值</span>` : '';
    return `<tr>
      <td style="text-align:left;font-weight:700">${{esc(r.from_name)}} (${{esc(r.from)}}) → ${{esc(r.to_name)}} (${{esc(r.to_airport)}})</td>
      <td><b>${{esc(r.date)}}</b></td>
      <td style="font-weight:800;font-size:15px;color:${{r.below_threshold ? '#059669' : '#dc2626'}}">¥${{Math.round(r.price)}}${{badge}}</td>
      <td>${{esc(r.airline)}} · ${{esc(r.flight_no)}}</td>
      <td style="color:#64748b">${{esc(r.depart_time)}} → ${{esc(r.arrive_time)}}</td>
      <td>
        <a class="btn-xs btn-ctrip" href="${{esc(r.ctrip_url)}}" target="_blank" rel="noopener">携程</a>
        <a class="btn-xs btn-gf" href="${{esc(r.gflights_url)}}" target="_blank" rel="noopener">Google</a>
      </td>
    </tr>`;
  }}).join('');
}}

function pickDest(code) {{
  curDest = code;
  renderTabs();
  renderDetailTable();
}}

if (curDest) {{
  renderTabs();
  renderDetailTable();
}}
"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>90天单程特价机票雷达 · {len(origins)}出发地 × {len(dests)}目的地</title>
<style>{CSS}</style>
</head>
<body>
<div class="page">
  <div class="hero">
    <h1>🌏 单程特价机票全景矩阵雷达（{len(origins)} 出发地 × {len(dests)} 目的地）</h1>
    <div class="sub">
      <span class="pill">动态滚动未来 {meta['rolling_days']} 天：{e(meta['date_min'])} ~ {e(meta['date_max'])}</span>
      <span class="pill">已覆盖 {meta['unique_dates_count']} 个出发日期 · 共 {meta['total_records']} 条底价记录</span>
      <span>最近更新：{e(meta['query_time'])}</span>
    </div>
  </div>

  <div class="sec-title">🏆 各目的地 · 未来 90 天全场最低单程含税价（按价格从低到高）</div>
  <div class="lb-grid">
    {''.join(lb_cards)}
  </div>

  <div class="card">
    <div class="sec-title">🗺️ 「出发地 × 目的地」二维交叉比价热力矩阵</div>
    <div class="hint">💡 红框 <b>最低</b> 代表去该国家最便宜的国内出发城市；绿底 <b>好价</b> 代表已低于你设定的心理阈值。点击任意格子直接跳转携程对应日期订票页（每天4轮定时任务会自动拼齐全部90天）。</div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th class="row-hd">出发地 \\ 目的地</th>{th_cols}</tr>
        </thead>
        <tbody>
          {''.join(matrix_rows)}
        </tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div class="sec-title">📅 按目的地查看未来 90 天低价日期排期 Top 45</div>
    <div class="tabs" id="dtabs"></div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th style="text-align:left">航线（含实际落地机场）</th>
            <th>出发日期</th>
            <th>含税单程价</th>
            <th>执飞航司 / 中转</th>
            <th>起降时刻</th>
            <th>直达比价</th>
          </tr>
        </thead>
        <tbody id="dtbody"></tbody>
      </table>
    </div>
  </div>

  <div class="footer">由 GitHub Actions 每天 4 次自动更新并推送微信 · 价格为经济舱单程含税参考价，以实际出票页面为准</div>
</div>
<script>{js}</script>
</body>
</html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-file", required=True)
    ap.add_argument("--out-dir", default="docs/data")
    args = ap.parse_args()

    rf = Path(args.results_file).expanduser()
    if not rf.exists():
        print(f"results file {rf} not found, skipping")
        return
    payload = json.loads(rf.read_text(encoding="utf-8"))
    if not payload.get("ok"):
        print("payload not ok, skipping")
        return

    out = Path(args.out_dir) / "report.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(payload["data"]), encoding="utf-8")
    print(f"Matrix Report → {out}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        sys.exit(1)
