"""Interactive HTML report (Plotly via CDN) built from one output/YYYYMMDD folder.

    py run_screen.py --report-only output/20261207     # rebuild without re-screening
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import profile as P
from .fundamentals import quality_checks

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"

# columns of candidates.csv shipped to the page (keeps the HTML small)
CAND_COLS = [
    "cik", "ticker", "name", "sic", "sic_desc", "exchanges", "size_bucket", "market_cap", "price",
    "analysts", "verdict", "quality_pass", "n_fails", "quality_fails", "notes", "hunting_ground",
    "years", "last_fy", "roic_median", "roic_years_below_floor", "roe_median", "debt_to_equity",
    "gm_median", "gm_down_dev", "gm_trend", "positive_ni_ratio", "fcf_conversion", "capex_to_ni",
    "debt_payback_years", "share_change_5y", "revenue_cagr", "revenue_cagr_5y", "oe_3y_avg",
    "oe_cagr", "cash", "liquid", "sbc_3y_avg", "sbc_estimated", "total_debt",
    "dividend_yield", "buyback_yield", "shareholder_yield", "one_off_hint", "earnings_yield", "ey_spread_vs_10y", "implied_growth",
    "growth_assumed", "intrinsic_value", "price_to_value", "revenue",
    "oe_normalized", "oe_base", "oe_margin_median", "oe_margin_3y", "margin_vs_median",
    "growth_bear", "growth_bull", "intrinsic_value_bear", "intrinsic_value_bull",
    "price_to_value_bear", "price_to_value_bull",
    "ttm_end", "rev_ttm", "rev_ttm_yoy", "rev_q", "rev_q_yoy", "next_earnings", "days_to_earnings", "ni_ttm", "oe_ttm", "oe_ttm_yoy", "gm_ttm",
    "red_flags", "n_red_flags", "downgraded",
    "net_cash", "bs_end", "oe_from_fcf", "capex_to_dna", "price_to_value_fcf", "fcf_sbc_ttm",
    "expected_return", "price_buy", "price_fair", "price_trim1", "price_trim2", "price_exit",
    "price_zone", "reward_risk", "trim_return", "exit_return",
]


def write_meta(out: Path, agg: pd.DataFrame, treasury: float) -> None:
    """Funnel numbers that only exist before filtering (quality_all.csv is large)."""
    meta = {"universe": int(len(agg)), "quality_pass_all": int(agg["quality_pass"].sum()),
            "treasury_10y": float(treasury)}
    (Path(out) / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _load_meta(out: Path) -> dict:
    p = out / "meta.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    # older runs: derive from quality_all.csv and the summary header
    meta = {}
    q = out / "quality_all.csv"
    if q.exists():
        qa = pd.read_csv(q, usecols=["quality_pass"])
        meta["universe"], meta["quality_pass_all"] = len(qa), int(qa["quality_pass"].sum())
    s = out / "summary.md"
    if s.exists():
        m = re.search(r"10y Treasury ([\d.]+)%", s.read_text(encoding="utf-8"))
        if m:
            meta["treasury_10y"] = float(m.group(1)) / 100
    return meta


def _clean(v):
    """JSON-safe scalar: NaN -> null, inf -> '∞', numpy -> python."""
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        if math.isnan(v):
            return None
        if math.isinf(v):
            return "∞" if v > 0 else "-∞"
        return float(f"{v:.6g}")   # 6 significant digits keeps the HTML small
    if v is pd.NA or v is pd.NaT:
        return None
    return v


def _records(df: pd.DataFrame) -> list[dict]:
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict("records")]


def build_report(out, cfg: dict, log=print) -> Path:
    out = Path(out)
    cand = pd.read_csv(out / "candidates.csv")
    cand = cand[[c for c in CAND_COLS if c in cand.columns] +
                [c for c in cand.columns if c.startswith("ok_")]]
    hist_path = out / "history.csv"
    hist = pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame(columns=["cik", "year"])
    hist = hist[hist["cik"].isin(cand["cik"])]
    if hist.empty:
        log("[report] no history.csv in this folder: company trend charts will be empty "
            "(re-run the screen to create it)")

    checks = [{"col": c, "op": op, "thr": thr, "allow_na": na, "label": lab}
              for c, op, thr, na, lab in quality_checks(cfg["quality"])]
    data = {
        "date": out.name,
        "meta": _load_meta(out),
        "cfg": {"valuation": cfg["valuation"], "size": cfg["size"], "report": cfg.get("report", {}),
                "roic_floor": cfg["quality"]["roic_floor"]},
        "checks": checks,
        "candidates": _records(cand),
        "profiles": P.for_report(out, cand["cik"], cfg.get("profile"), log),
        "history": {str(int(cik)): _records(g.drop(columns="cik").sort_values("year"))
                    for cik, g in hist.groupby("cik")},
    }
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__PLOTLY__", PLOTLY_CDN).replace("__DATA__", payload)
    path = out / "report.html"
    path.write_text(html, encoding="utf-8")
    log(f"[report] {path.resolve()}")
    return path


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stock screen report</title>
<script src="__PLOTLY__"></script>
<style>
  :root { --bg:#f6f7f9; --card:#fff; --ink:#1d2430; --muted:#6b7380; --line:#e3e6eb;
          --buy:#1a9b5b; --watch:#d4930d; --exp:#c0453a; --nop:#8a93a0; --accent:#2f5fd0; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:14px/1.5 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  header { padding:20px 28px 8px; }
  header h1 { margin:0; font-size:22px; }
  header .sub { color:var(--muted); margin-top:4px; }
  main { padding:8px 28px 40px; display:grid; grid-template-columns:minmax(0,1fr); gap:16px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px 18px; }
  .card h2 { margin:0 0 10px; font-size:16px; }
  .card h2 small { color:var(--muted); font-weight:normal; margin-left:6px; }
  .row { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:16px; }
  .row > * { min-width:0; }
  @media (max-width: 1000px) { .row { grid-template-columns:1fr; } }
  .plot { width:100%; height:380px; }
  .plot.sm { height:300px; }
  .kpis { display:flex; flex-wrap:wrap; gap:10px; margin-bottom:8px; }
  .kpi { border:1px solid var(--line); border-radius:8px; padding:8px 14px; min-width:110px; }
  .kpi b { display:block; font-size:20px; }
  .kpi span { color:var(--muted); font-size:12px; }
  .filters { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:10px; }
  .filters label { color:var(--muted); font-size:12px; }
  select, input[type=text] { padding:5px 8px; border:1px solid var(--line); border-radius:6px; font:inherit; }
  .tblwrap { max-height:520px; overflow:auto; border:1px solid var(--line); border-radius:8px; }
  table { border-collapse:collapse; width:100%; font-size:13px; }
  th, td { padding:6px 8px; border-bottom:1px solid var(--line); white-space:nowrap; text-align:right; }
  th { position:sticky; top:0; background:#fafbfc; cursor:pointer; user-select:none; z-index:1; }
  th.l, td.l { text-align:left; }
  tbody tr { cursor:pointer; }
  tbody tr:hover { background:#f0f4ff; }
  tbody tr.sel { background:#e3ebff; }
  td.name { max-width:220px; overflow:hidden; text-overflow:ellipsis; }
  .badge { display:inline-block; padding:1px 8px; border-radius:10px; font-size:12px; color:#fff; }
  .v-BUYZONE { background:var(--buy); } .v-WATCH { background:var(--watch); }
  .v-EXPENSIVE { background:var(--exp); } .v-NOPRICE { background:var(--nop); }
  .v-VALUETRAP { background:#8a5ad0; } .v-CYCLICALPEAK { background:#2a8fa6; }
  .nm { color:var(--muted); font-size:12px; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; margin:8px 0 4px; }
  .chip { border-radius:6px; padding:3px 8px; font-size:12px; border:1px solid; }
  .chip.ok { color:#176b43; border-color:#9fd5b8; background:#eef9f2; }
  .chip.bad { color:#9b2c22; border-color:#efb1aa; background:#fdf0ee; }
  .chip.na { color:var(--muted); border-color:var(--line); background:#f6f7f9; }
  .dhead { display:flex; flex-wrap:wrap; align-items:baseline; gap:10px; }
  .dhead h3 { margin:0; font-size:20px; }
  .facts { display:flex; flex-wrap:wrap; gap:6px 18px; color:var(--muted); margin-top:6px; }
  .facts b { color:var(--ink); font-weight:600; }
  .notes { margin-top:6px; color:#8a5a00; }
  .flags { margin-top:6px; color:#b3261e; font-weight:600; }
  .ttm { margin-top:4px; color:var(--muted); }
  td.flag { color:#b3261e; font-weight:600; }
  .soon { color:#fff; background:#b3261e; border-radius:4px; padding:0 5px; font-size:12px; }
  .prof { margin:12px 0 4px; padding:12px 14px; border:1px solid var(--line); border-radius:8px; background:#fafbfc; }
  .prof .lead { font-size:15px; font-weight:600; margin-bottom:8px; }
  .prof .cols { display:grid; grid-template-columns:repeat(auto-fit, minmax(300px, 1fr)); gap:10px 24px; }
  .prof h4 { margin:0 0 3px; font-size:13px; color:var(--accent); }
  .prof ul { margin:0; padding-left:18px; }
  .prof .mixname { color:var(--muted); font-size:12px; margin-top:4px; }
  .prof .mix { display:grid; grid-template-columns:minmax(90px, 40%) 1fr 48px; gap:8px; align-items:center; font-size:13px; }
  .prof .mix i { display:block; height:8px; border-radius:4px; background:#9db6ea; }
  .prof .mix span:last-child { text-align:right; }
  .prof .src { margin-top:8px; color:var(--muted); font-size:12px; }
  .prof .stale { color:#8a5a00; }
  .manual { margin:10px 0 0; padding-left:20px; color:var(--muted); }
  .empty { color:var(--muted); padding:30px; text-align:center; }
</style>
</head>
<body>
<header>
  <h1>Stock screen · <span id="date"></span></h1>
  <div class="sub" id="params"></div>
  <label class="sub"><input type="checkbox" id="showMicro"> 显示微盘股（&lt;$0.3B，流动性和数据质量差，默认隐藏；影响散点图和候选表）</label>
</header>
<main>
  <section class="card">
    <h2>1. 漏斗 Funnel</h2>
    <div class="kpis" id="kpis"></div>
    <div class="row">
      <div id="funnel" class="plot sm"></div>
      <div id="fails" class="plot sm"></div>
    </div>
  </section>

  <section class="card">
    <h2>2. 质量 × 价格 Quality vs Price <small>点击散点查看个股 · 实心 = 质量通过，空心 = near-miss</small></h2>
    <div class="filters">
      <label><input type="checkbox" id="showNear" checked> 显示 near-miss</label>
      <label><input type="checkbox" id="onlyHunt"> 只看 hunting ground ($0.3–10B)</label>
    </div>
    <div class="row">
      <div id="scatterValue" class="plot"></div>
      <div id="scatterGrowth" class="plot"></div>
    </div>
  </section>

  <section class="card">
    <h2>3. 候选表 Candidates <small id="count"></small></h2>
    <div class="filters">
      <label>Verdict <select id="fVerdict"><option value="">全部</option></select></label>
      <label>列 <select id="fView">
        <option value="val">估值</option><option value="px">价格建议</option>
      </select></label>
      <label>质量 <select id="fQuality">
        <option value="">全部</option><option value="pass">通过</option><option value="near">near-miss</option>
        <option value="bzn">BUY-ZONE + near-miss</option>
      </select></label>
      <label>Size <select id="fSize"><option value="">全部</option></select></label>
      <label>Industry <select id="fSic"><option value="">全部</option></select></label>
      <input type="text" id="fText" placeholder="ticker / name 搜索">
    </div>
    <div class="tblwrap"><table id="tbl"><thead></thead><tbody></tbody></table></div>
  </section>

  <section class="card" id="detail">
    <div class="empty">点击表格行或散点，查看个股的10年数据</div>
  </section>
</main>

<script>
const D = __DATA__;
const C = D.candidates;
const VCOL = {"BUY-ZONE":"#1a9b5b","VALUE-TRAP?":"#8a5ad0","CYCLICAL-PEAK?":"#2a8fa6",
              "WATCH":"#d4930d","EXPENSIVE":"#c0453a","NO PRICE":"#8a93a0"};
const VORDER = ["BUY-ZONE","VALUE-TRAP?","CYCLICAL-PEAK?","WATCH","EXPENSIVE","NO PRICE"];
const badge = v => `<span class="badge v-${String(v).replace(/[^A-Za-z]/g, "")}">${esc(v)}</span>`;
const PCFG = {displaylogo:false, responsive:true, modeBarButtonsToRemove:["lasso2d","select2d"]};
const BASE = {margin:{l:55,r:20,t:30,b:45}, font:{family:'-apple-system,"Segoe UI","Microsoft YaHei",sans-serif', size:12},
              paper_bgcolor:"#fff", plot_bgcolor:"#fff", hovermode:"closest"};
const byCik = Object.fromEntries(C.map(r => [r.cik, r]));

// ---------- formatting ----------
const isNum = v => typeof v === "number" && isFinite(v);
function fmt(v, k) {
  if (v === null || v === undefined || v === "") return "–";
  if (!isNum(v)) return String(v);
  if (k === "er") return v >= 0.6 ? "≥60%" : (v*100).toFixed(1) + "%";   // expected return, solver cap 60%
  switch (k) {
    case "pct": return (v*100).toFixed(0) + "%";
    case "pct1": return (v*100).toFixed(1) + "%";
    case "pp": return (v*100).toFixed(1) + "pp";
    case "bn": return (v/1e9).toFixed(1);
    case "bn$": return "$" + (v/1e9).toFixed(2) + "B";
    case "x": return v.toFixed(2);
    case "int": return v.toFixed(0);
    case "px": return v >= 1000 ? v.toFixed(0) : v.toFixed(2);
    default: return String(v);
  }
}
const CHECK_FMT = {years:"int", roic_median:"pct", roic_years_below_floor:"int", roe_median:"pct",
  debt_to_equity:"x", gm_median:"pct", gm_down_dev:"pp", gm_trend:"pp", positive_ni_ratio:"pct",
  fcf_conversion:"x", capex_to_ni:"x", debt_payback_years:"x", share_change_5y:"pct1"};
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

// ---------- header ----------
const V = D.cfg.valuation, T = D.meta.treasury_10y;
document.getElementById("date").textContent = D.date;
document.getElementById("params").textContent =
  `10y Treasury ${T != null ? (T*100).toFixed(2)+"%" : "?"} · discount rate ${(V.discount_rate*100).toFixed(0)}% · ` +
  `terminal g ${(V.terminal_growth*100).toFixed(1)}% · margin of safety ${(V.margin_of_safety*100).toFixed(0)}% · ` +
  `数据：SEC XBRL frames + yfinance`;

// ---------- 1. funnel ----------
const passed = C.filter(r => r.quality_pass), near = C.filter(r => !r.quality_pass);
const vc = Object.fromEntries(VORDER.map(v => [v, passed.filter(r => r.verdict === v).length]));
document.getElementById("kpis").innerHTML = [
  ["有10-K数据", D.meta.universe], ["第2关通过", D.meta.quality_pass_all],
  ["行业/交易所过滤后", passed.length], ["near-miss", near.length],
  ...VORDER.filter(v => v !== "NO PRICE" || vc[v]).map(v => [v, vc[v]]),
  ["红旗降级 BUY→WATCH", passed.filter(r => r.downgraded).length],
].map(([k, v]) => `<div class="kpi"><b>${v ?? "–"}</b><span>${k}</span></div>`).join("");

// older runs may lack the universe counts: drop stages we don't know
const stages = [["有10-K数据", D.meta.universe], ["第2关通过", D.meta.quality_pass_all], ["过滤后", passed.length],
  ["WATCH+BUY", vc["WATCH"] + vc["BUY-ZONE"]], ["BUY-ZONE", vc["BUY-ZONE"]]].filter(s => isNum(s[1]));
const fy = stages.map(s => s[0]), fx = stages.map(s => s[1]);
Plotly.newPlot("funnel", [{type:"funnel", y:fy, x:fx, textinfo:"value+percent previous",
  marker:{color:["#9aa8c7","#6f86c0","#2f5fd0","#d4930d","#1a9b5b"].slice(5 - stages.length)}}],
  {...BASE, title:{text:"质量通过 → 价格合适", font:{size:13}}, margin:{l:110,r:20,t:35,b:20}}, PCFG);

// near-miss: which single check failed
const failCnt = {};
near.forEach(r => String(r.quality_fails || "").split("; ").filter(Boolean)
  .forEach(f => { const k = f.replace("(缺数据)", ""); failCnt[k] = (failCnt[k] || 0) + 1; }));
const fe = Object.entries(failCnt).sort((a, b) => a[1] - b[1]);
Plotly.newPlot("fails", [{type:"bar", orientation:"h", y:fe.map(e => e[0]), x:fe.map(e => e[1]),
  marker:{color:"#c0453a"}, hovertemplate:"%{y}: %{x} 家<extra></extra>"}],
  {...BASE, title:{text:`Near-miss 卡在哪一条（${near.length} 家，调阈值参考）`, font:{size:13}},
   margin:{l:150,r:20,t:35,b:35}, xaxis:{title:"公司数"}}, PCFG);

// ---------- 2. scatters ----------
const microOk = r => document.getElementById("showMicro").checked || !(isNum(r.market_cap) && r.market_cap < D.cfg.size.hunting_min);
function scatterRows() {
  const showNear = document.getElementById("showNear").checked;
  const hunt = document.getElementById("onlyHunt").checked;
  return C.filter(r => (showNear || r.quality_pass) && (!hunt || r.hunting_ground) && microOk(r));
}
const msize = r => isNum(r.market_cap) ? Math.max(6, Math.min(40, 4 * Math.sqrt(r.market_cap / 1e9))) : 6;
const hover = r => `<b>${esc(r.ticker)}</b> ${esc(r.name)}<br>${r.verdict}${r.quality_pass ? "" : " · near-miss: " + esc(r.quality_fails)}` +
  `<br>Mcap ${fmt(r.market_cap, "bn$")} · P/IV ${fmt(r.price_to_value, "x")} (bear ${fmt(r.price_to_value_bear, "x")} / bull ${fmt(r.price_to_value_bull, "x")})` +
  `<br>ROIC med ${fmt(r.roic_median, "pct")} · GM med ${fmt(r.gm_median, "pct")}` +
  `<br>Implied g ${fmt(r.implied_growth, "pct1")} · Assumed g ${fmt(r.growth_assumed, "pct1")}` +
  `<br>Rev TTM yoy ${fmt(r.rev_ttm_yoy, "pct1")} · 预期年化 ${fmt(r.expected_return, "er")} · ${esc(r.price_zone || "")}` + (r.n_red_flags ? `<br>⚑ ${esc(r.red_flags)}` : "");

function traces(rows, xk, yk) {
  const out = [];
  for (const v of VORDER) for (const q of [true, false]) {
    const rs = rows.filter(r => r.verdict === v && !!r.quality_pass === q && isNum(r[xk]) && isNum(r[yk]) && r[xk] > -1e9);
    if (!rs.length) continue;
    out.push({type:"scatter", mode:"markers", name: v + (q ? "" : " (near-miss)"), legendgroup:v,
      x:rs.map(r => r[xk]), y:rs.map(r => r[yk]), customdata:rs.map(r => r.cik),
      text:rs.map(hover), hovertemplate:"%{text}<extra></extra>",
      marker:{color:q ? VCOL[v] : "rgba(0,0,0,0)", size:rs.map(msize),
              line:{color:VCOL[v], width:q ? 0.5 : 1.5}, opacity:0.85}});
  }
  return out;
}

function drawScatters() {
  const rows = scatterRows();
  // A: P/IV (log) vs ROIC (log)
  const pv = rows.filter(r => isNum(r.price_to_value) && r.price_to_value > 0 && isNum(r.roic_median) && r.roic_median > 0);
  const mos = 1 - V.margin_of_safety;
  Plotly.react("scatterValue", traces(pv, "price_to_value", "roic_median"), {...BASE,
    title:{text:"P/IV vs ROIC（越靠左上越好）", font:{size:13}},
    yaxis:{type:"log", title:"ROIC 10年中位数 (log)", tickformat:".0%",
           tickvals:[0.1, 0.15, 0.2, 0.3, 0.5, 1, 2, 5, 10]},
    xaxis:{type:"log", title:"市值 / 内在价值 (P/IV, log)", zeroline:false,
           tickvals:[0.1, 0.2, 0.3, 0.5, 0.7, 1, 2, 3, 5, 10, 20, 50]},
    shapes:[
      {type:"line", xref:"x", yref:"paper", x0:mos, x1:mos, y0:0, y1:1, line:{color:"#1a9b5b", dash:"dash"}},
      {type:"line", xref:"x", yref:"paper", x0:1, x1:1, y0:0, y1:1, line:{color:"#8a93a0", dash:"dot"}}],
    annotations:[
      {x:Math.log10(mos), xref:"x", y:1, yref:"paper", text:`买入线 ${mos.toFixed(1)}`, showarrow:false, xanchor:"right", font:{color:"#1a9b5b"}},
      {x:0, xref:"x", y:1, yref:"paper", text:"P = IV", showarrow:false, xanchor:"left", font:{color:"#8a93a0"}}],
    legend:{orientation:"h", y:-0.2}}, PCFG);

  // B: assumed (conservative) growth vs implied growth
  const gr = rows.filter(r => isNum(r.implied_growth) && isNum(r.growth_assumed));
  const ys = gr.map(r => r.implied_growth), lo = Math.min(-0.1, ...ys), hi = Math.max(V.growth_cap + 0.02, ...ys);
  Plotly.react("scatterGrowth", traces(gr, "growth_assumed", "implied_growth"), {...BASE,
    title:{text:"隐含增长 vs 保守增长（对角线以下 = 价格要求的增长低于历史）", font:{size:13}},
    xaxis:{title:"保守假设增长 Assumed g", tickformat:".0%", range:[-0.01, V.growth_cap + 0.01]},
    yaxis:{title:"当前价格隐含增长 Implied g", tickformat:".0%", range:[lo - 0.02, Math.min(hi, 0.6) + 0.02]},
    shapes:[{type:"line", x0:-0.01, y0:-0.01, x1:V.growth_cap + 0.01, y1:V.growth_cap + 0.01, line:{color:"#8a93a0", dash:"dash"}}],
    showlegend:false}, PCFG);

  for (const id of ["scatterValue", "scatterGrowth"]) {
    const el = document.getElementById(id);
    el.removeAllListeners && el.removeAllListeners("plotly_click");
    el.on("plotly_click", e => showDetail(e.points[0].customdata, true));
  }
}
document.getElementById("showNear").onchange = drawScatters;
document.getElementById("onlyHunt").onchange = drawScatters;
document.getElementById("showMicro").onchange = () => { drawScatters(); drawTable(); };

// ---------- 3. table ----------
const PCOLS = [
  ["ticker","Ticker","","l"], ["name","Name","","l name"], ["verdict","Verdict","verdict","l"],
  ["price","Price","px"], ["expected_return","预期年化","er"], ["price_buy","买入价","px"], ["price_fair","合理价","px"],
  ["price_trim1","减仓①","px"], ["price_trim2","减仓②","px"], ["price_exit","清仓价","px"],
  ["price_zone","价位区","","l"], ["reward_risk","上涨/下跌","x"], ["n_red_flags","红旗","flags"],
  ["next_earnings","财报","earn","l"], ["notes","Notes","","l"]];
const VCOLS = [
  ["ticker","Ticker","","l"], ["name","Name","","l name"], ["verdict","Verdict","verdict","l"],
  ["size_bucket","Size","","l"], ["market_cap","Mcap $B","bn"], ["roic_median","ROIC med","pct"],
  ["roe_median","ROE med","pct"], ["gm_median","GM med","pct"], ["fcf_conversion","FCF/NI","x"],
  ["revenue_cagr","Rev CAGR","pct1"], ["earnings_yield","OE yield","pct1"], ["implied_growth","Implied g","pct1"],
  ["growth_assumed","Assumed g","pct1"], ["price_to_value","P/IV","x"], ["price_to_value_bear","P/IV bear","x"],
  ["margin_vs_median","Margin/10y","x"], ["rev_ttm_yoy","Rev TTM yoy","pct1"], ["rev_q_yoy","Rev 最新季 yoy","pct1"],
  ["oe_ttm_yoy","OE TTM yoy","pct1"], ["next_earnings","财报","earn","l"],
  ["n_red_flags","红旗","flags"], ["shareholder_yield","股东回报","shy"], ["analysts","Analysts","int"],
  ["sic_desc","Industry","","l"], ["notes","Notes","","l"]];
let COLS = VCOLS;
let sortKey = "price_to_value", sortAsc = true, selected = null;

function fillSelect(id, vals) {
  const s = document.getElementById(id);
  vals.forEach(v => { const o = document.createElement("option"); o.value = o.textContent = v; s.appendChild(o); });
}
fillSelect("fVerdict", VORDER.filter(v => C.some(r => r.verdict === v)));
fillSelect("fSize", [...new Set(C.map(r => r.size_bucket).filter(Boolean))]);
// industries, most common first
const sicCnt = {}; C.forEach(r => { if (r.sic_desc) sicCnt[r.sic_desc] = (sicCnt[r.sic_desc] || 0) + 1; });
fillSelect("fSic", Object.keys(sicCnt).sort((a, b) => sicCnt[b] - sicCnt[a]));

function drawHead() {
  document.querySelector("#tbl thead").innerHTML = "<tr>" + COLS.map(([k, h, , cls]) =>
    `<th class="${cls || ""}" data-k="${k}">${h}</th>`).join("") + "</tr>";
  document.querySelectorAll("#tbl th").forEach(th => th.onclick = () => {
    const k = th.dataset.k; sortAsc = sortKey === k ? !sortAsc : (k === "expected_return" ? false : true); sortKey = k; drawTable();
  });
}
drawHead();
document.getElementById("fView").onchange = e => {
  const px = e.target.value === "px";
  COLS = px ? PCOLS : VCOLS;
  if (px) { sortKey = "expected_return"; sortAsc = false; } else { sortKey = "price_to_value"; sortAsc = true; }
  drawHead(); drawTable();
};
["fVerdict","fQuality","fSize","fSic"].forEach(id => document.getElementById(id).onchange = drawTable);
document.getElementById("fText").oninput = drawTable;

function tableRows() {
  const val = id => document.getElementById(id).value;
  const fv = val("fVerdict"), fq = val("fQuality"), fs = val("fSize"), fsic = val("fSic"), ft = val("fText").trim().toLowerCase();
  let rs = C.filter(r => microOk(r) && (!fv || r.verdict === fv) && (!fq || (fq === "bzn" ? (r.verdict === "BUY-ZONE" || !r.quality_pass) : (fq === "pass") === !!r.quality_pass)) &&
    (!fs || r.size_bucket === fs) && (!fsic || r.sic_desc === fsic) &&
    (!ft || String(r.ticker).toLowerCase().includes(ft) || String(r.name).toLowerCase().includes(ft)));
  const key = r => sortKey === "verdict" ? VORDER.indexOf(r.verdict) : r[sortKey];
  rs.sort((a, b) => {
    const x = key(a), y = key(b), nx = x === null || x === undefined, ny = y === null || y === undefined;
    if (nx || ny) return nx - ny;   // missing values last
    const c = isNum(x) && isNum(y) ? x - y : String(x).localeCompare(String(y));
    return sortAsc ? c : -c;
  });
  return rs;
}
const WARN = (D.cfg.report || {}).earnings_warn_days ?? 7;
function earnCell(r) {
  if (!r.next_earnings) return "–";
  const d = r.days_to_earnings, md = String(r.next_earnings).slice(5).replace("-", "/");
  return isNum(d) && d >= 0 && d <= WARN ? `<span class="soon" title="${d}天后发布财报：数据和评级即将更新">${md} · ${d}天</span>` : md;
}
function drawTable() {
  const rs = tableRows();
  document.getElementById("count").textContent = `${rs.length} / ${C.length} 家 · 点表头排序`;
  document.querySelector("#tbl tbody").innerHTML = rs.map(r => `<tr data-cik="${r.cik}" class="${r.cik === selected ? "sel" : ""}">` +
    COLS.map(([k, , f, cls]) => {
      if (f === "verdict") return `<td class="l">${badge(r.verdict)}` +
        (r.quality_pass ? "" : ` <span class="nm">near-miss</span>`) + "</td>";
      if (f === "earn") return `<td class="l">${earnCell(r)}</td>`;
      if (f === "shy") return `<td title="股息 ${fmt(r.dividend_yield, "pct1")}（含特别股息）+ 回购 ${fmt(r.buyback_yield, "pct1")}，上一财年现金 ÷ 市值">${fmt(r.shareholder_yield, "pct1")}</td>`;
      if (f === "flags") return r.n_red_flags ? `<td class="flag" title="${esc(r.red_flags)}">⚑ ${r.n_red_flags}</td>`
                                              : `<td class="nm" title="${esc(r.red_flags || "")}">${r.ttm_end ? "" : "–"}</td>`;
      const v = fmt(r[k], f);
      if (k === "name") return `<td class="${cls}" title="${esc(v + (oneLiner(r.cik) ? "\n" + oneLiner(r.cik) : ""))}">${esc(v)}</td>`;
      return `<td class="${cls || ""}" title="${esc(v)}">${esc(v)}</td>`;
    }).join("") + "</tr>").join("");
  document.querySelectorAll("#tbl tbody tr").forEach(tr => tr.onclick = () => showDetail(+tr.dataset.cik, true));
}

// ---------- 4. company detail ----------
function checkChip(r, c) {
  const v = r[c.col], ok = r["ok_" + c.col];
  const okv = ok === undefined ? !String(r.quality_fails || "").includes(c.label) : ok;
  const missing = v === null || v === undefined;
  const cls = missing && okv ? "na" : (okv ? "ok" : "bad");
  const thr = isNum(c.thr) ? fmt(c.thr, CHECK_FMT[c.col]) : c.thr;
  return `<span class="chip ${cls}" title="${esc(c.col)} ${c.op} ${thr}">${okv ? "✓" : "✗"} ${esc(c.label)}: ` +
         `${missing ? "缺数据" : fmt(v, CHECK_FMT[c.col])} <span class="nm">(${c.op} ${thr})</span></span>`;
}

// company profile: Chinese when written, otherwise the English summary
const PROF = D.profiles || {};
function oneLiner(cik) {
  const p = PROF[String(cik)]; if (!p) return "";
  return p.zh ? p.zh.one_liner : String(p.en || "").slice(0, 300);
}
function profileHtml(cik) {
  const p = PROF[String(cik)]; if (!p) return "";
  const link = (u, t) => /^https:\/\/www\.sec\.gov\//.test(u || "") ? `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(t)}</a>` : esc(t);
  const f = p.filing, latest = f ? link(f.url, `${f.form}（截至 ${f.period}）`) : "";
  const z = p.zh;
  if (!z) return `<div class="prof">${p.en ? `<div>${esc(p.en)}</div>` : ""}
    <div class="src">${p.en ? "暂无中文简介，显示 Yahoo Finance 英文简介" : "暂无公司简介"}${latest ? " · 最新年报 " + latest : ""}</div></div>`;
  const list = (h, xs) => xs && xs.length ? `<div><h4>${h}</h4><ul>${xs.map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>` : "";
  const mix = (z.revenue_mix || []).map(g => `<div class="mixname">${esc(g.name)}${g.period ? " · " + esc(g.period) : ""}</div>` +
    g.items.map(x => `<div class="mix"><span>${esc(x.name)}</span><i style="width:${Math.max(0, Math.min(100, +x.pct || 0))}%"></i><span>${esc(x.pct)}%</span></div>`).join("")).join("");
  return `<div class="prof"><div class="lead">${esc(z.one_liner)}</div><div class="cols">
    ${list("产品与服务", z.products)}${list("怎样盈利", z.how_it_makes_money)}
    ${mix ? `<div><h4>收入构成</h4>${mix}</div>` : ""}
    ${list("客户与竞争", z.customers_competition)}${list("护城河线索（年报依据，非结论）", z.moat_clues)}${list("主要风险", z.risks)}</div>
    <div class="src">来源：${link(z.source_url, `${z.form}（截至 ${z.period}）`)}，由 Claude 根据年报整理，决策前请核对原文` +
    `${p.stale ? ` · <span class="stale">⚠ 简介已过期，已有新年报 ${latest}</span>` : ""}</div></div>`;
}

function showDetail(cik, scroll) {
  const r = byCik[cik]; if (!r) return;
  selected = cik; drawTable();
  const H = D.history[String(cik)] || [];
  const el = document.getElementById("detail");
  el.innerHTML = `
    <div class="dhead"><h3>${esc(r.ticker)} · ${esc(r.name)}</h3>
      ${badge(r.verdict)}
      ${r.quality_pass ? "" : `<span class="nm">near-miss：${esc(r.quality_fails)}</span>`}</div>
    <div class="facts">
      <span>${esc(r.sic_desc || "")} (SIC ${r.sic ?? "–"})</span><span>${esc(r.exchanges || "")}</span>
      <span>Mcap <b>${fmt(r.market_cap, "bn$")}</b></span><span>Price <b>${fmt(r.price, "x")}</b></span>
      <span>Analysts <b>${fmt(r.analysts, "int")}</b></span><span>下次财报 ${earnCell(r)}</span>
      <span>股东回报 <b>${fmt(r.shareholder_yield, "pct1")}</b>（股息 ${fmt(r.dividend_yield, "pct1")} + 回购 ${fmt(r.buyback_yield, "pct1")}）</span><span>FY ${r.last_fy ?? "–"} · ${r.years ?? "–"} 年数据</span>
    </div>
    ${r.notes ? `<div class="notes">ⓘ ${esc(r.notes)}</div>` : ""}
    ${r.n_red_flags ? `<div class="flags">⚑ 红旗：${esc(r.red_flags)}</div>` : ""}
    <div class="ttm">${r.ttm_end ? `TTM 截至 ${esc(r.ttm_end)}：营收 ${fmt(r.rev_ttm, "bn$")} (${fmt(r.rev_ttm_yoy, "pct1")} yoy) · ` +
      `最新单季营收 ${fmt(r.rev_q, "bn$")} (${fmt(r.rev_q_yoy, "pct1")} yoy) · ` +
      `股东盈余 ${fmt(r.oe_ttm, "bn$")} (${fmt(r.oe_ttm_yoy, "pct1")} yoy) · 毛利率 ${fmt(r.gm_ttm, "pct1")}` +
      `${isNum(r.fcf_sbc_ttm) ? ` · 自由现金流−SBC ${fmt(r.fcf_sbc_ttm, "bn$")}（P/IV ${fmt(r.price_to_value_fcf, "x")}，资本开支/折旧 ${fmt(r.capex_to_dna, "x")}）` : ""}` : "没有季度数据（外国公司只有年报，或 10-Q 数据不全）"}</div>
    ${profileHtml(cik)}
    <div class="chips">${D.checks.map(c => checkChip(r, c)).join("")}</div>
    <div class="row">
      <div id="dFin" class="plot sm"></div>
      <div id="dRatio" class="plot sm"></div>
    </div>
    <div id="dPrice" class="plot" style="height:190px"></div>
    <div class="row">
      <div id="dVal" class="plot sm"></div>
      <div id="dShares" class="plot sm"></div>
    </div>
    <ol class="manual" start="1">
      <li>能力圈：我能讲清楚它10年后靠什么赚钱吗？</li>
      <li>护城河：哪一条？涨价10%客户会流失吗？在变宽还是变窄？</li>
      <li>管理层：回购时机、并购纪律、股东信是否坦诚、薪酬与每股价值挂钩？</li>
      <li>便宜的原因是暂时的，还是永久的？</li>
      <li>如果股市关闭5年，我还愿意持有吗？</li>
      <li>最终候选务必对照原始10-K核实（frames 可能错位）。</li>
    </ol>`;

  H.forEach(h => { h.oe_margin = isNum(h.owner_earnings) && isNum(h.revenue) && h.revenue > 0 ? h.owner_earnings / h.revenue : null; });
  const yrs = H.map(h => String(h.year));
  const s = k => H.map(h => isNum(h[k]) ? h[k] : null);
  const bn = k => s(k).map(v => v === null ? null : v / 1e9);
  const noData = msg => ({...BASE, annotations:[{text:msg, showarrow:false, xref:"paper", yref:"paper", x:0.5, y:0.5}],
                          xaxis:{visible:false}, yaxis:{visible:false}});

  if (H.length) {
    Plotly.newPlot("dFin", [
      ["revenue","营收 Revenue","#9aa8c7"], ["net_income","净利润 NI","#2f5fd0"],
      ["fcf","自由现金流 FCF","#1a9b5b"], ["owner_earnings","股东盈余 OE","#d4930d"]].map(([k, n, c]) => {
        // last category: TTM from the latest 10-Q (FCF is not computed for TTM)
        const tk = {revenue:"rev_ttm", net_income:"ni_ttm", owner_earnings:"oe_ttm"}[k];
        const xs = r.ttm_end ? [...yrs, "TTM"] : yrs;
        const ys = r.ttm_end ? [...bn(k), isNum(r[tk]) ? r[tk] / 1e9 : null] : bn(k);
        return {type:"bar", name:n, x:xs, y:ys, marker:{color:c, opacity:xs.map(x => x.startsWith("TTM") ? 0.55 : 1)},
                hovertemplate:"%{x}: $%{y:.2f}B<extra>" + n + "</extra>"};
      }),
      {...BASE, title:{text:"10年财务 ($B)，最后一组 = 最新TTM", font:{size:13}}, barmode:"group", xaxis:{type:"category"}, legend:{orientation:"h", y:-0.2}}, PCFG);

    const q = D.cfg, qc = Object.fromEntries(D.checks.map(c => [c.col, c.thr]));
    const hl = (y, color, text) => ({type:"line", xref:"paper", x0:0, x1:1, y0:y, y1:y, line:{color, dash:"dot", width:1}});
    Plotly.newPlot("dRatio", [
      ["roic","ROIC","#2f5fd0"], ["roe","ROE","#8a5ad0"], ["gross_margin","毛利率 GM","#1a9b5b"],
      ["oe_margin","OE利润率","#d4930d"]].map(([k, n, c]) =>
      ({type:"scatter", mode:"lines+markers", name:n, x:yrs, y:s(k), line:{color:c}, hovertemplate:"%{x}: %{y:.1%}<extra>" + n + "</extra>"})),
      {...BASE, title:{text:"回报率与利润率（虚线 = 阈值；橙色虚线 = OE利润率10年中位数）", font:{size:13}}, yaxis:{tickformat:".0%"},
       legend:{orientation:"h", y:-0.2},
       shapes:[hl(qc.roic_median, "#2f5fd0"), hl(q.roic_floor, "#c0453a"), hl(qc.gm_median, "#1a9b5b"),
               ...(isNum(r.oe_margin_median) ? [hl(r.oe_margin_median, "#d4930d")] : [])]}, PCFG);

    Plotly.newPlot("dShares", [{type:"bar", x:yrs, y:s("diluted_shares").map(v => v === null ? null : v / 1e6),
      marker:{color:"#9aa8c7"}, hovertemplate:"%{x}: %{y:,.1f}M<extra></extra>"}],
      {...BASE, title:{text:"稀释股数 (M，已按拆股调整) · 5年变化 " + fmt(r.share_change_5y, "pct1"), font:{size:13}}}, PCFG);
  } else {
    ["dFin","dRatio","dShares"].forEach(id => Plotly.newPlot(id, [], noData("没有逐年数据（重新运行筛选生成 history.csv）"), PCFG));
  }

  // valuation range: bear–bull intrinsic value band, base marker, market cap, buy line
  const iv = r.intrinsic_value, mc = r.market_cap, ivb = r.intrinsic_value_bear, ivu = r.intrinsic_value_bull;
  if (isNum(iv) && isNum(mc) && iv > 0) {
    const buy = iv * (1 - V.margin_of_safety), B = x => x / 1e9;
    const lo = isNum(ivb) ? Math.max(ivb, 0) : iv, hi = isNum(ivu) ? ivu : iv;
    const xmax = Math.max(hi, mc, iv) * 1.08;
    const pct = (g) => fmt(g, "pct1");
    Plotly.newPlot("dVal", [
      {type:"bar", orientation:"h", y:["内在价值 IV"], base:[B(lo)], x:[B(hi - lo)], marker:{color:"#d9dee8"},
       hovertemplate:`bear $${B(lo).toFixed(2)}B – bull $${B(hi).toFixed(2)}B<extra></extra>`},
      {type:"scatter", mode:"markers+text", y:["内在价值 IV"], x:[B(iv)], marker:{symbol:"diamond", size:14, color:"#1d2430"},
       text:["base"], textposition:"top center", hovertemplate:"base $%{x:.2f}B<extra></extra>"},
      {type:"bar", orientation:"h", y:["市值 Mcap"], x:[B(mc)], marker:{color:VCOL[r.verdict]},
       hovertemplate:"Mcap $%{x:.2f}B<extra></extra>"}],
      {...BASE, title:{text:`估值区间 · P/IV bear ${fmt(r.price_to_value_bear, "x")} / base ${fmt(r.price_to_value, "x")} / bull ${fmt(r.price_to_value_bull, "x")}`, font:{size:13}},
       showlegend:false, margin:{l:90,r:20,t:35,b:135}, xaxis:{range:[0, B(xmax)], tickprefix:"$", ticksuffix:"B"},
       shapes:[{type:"line", x0:B(buy), x1:B(buy), yref:"paper", y0:0, y1:1, line:{color:"#1a9b5b", dash:"dash", width:2}}],
       annotations:[
         {x:B(buy), y:1.02, yref:"paper", text:`买入线 ${((1 - V.margin_of_safety) * 100).toFixed(0)}% base`, showarrow:false, font:{color:"#1a9b5b"}},
         {x:0, xref:"paper", y:-0.62, yref:"paper", xanchor:"left", showarrow:false, align:"left",
          text:`增长 bear/base/bull ${pct(r.growth_bear)} / ${pct(r.growth_assumed)} / ${pct(r.growth_bull)} · 隐含 ${pct(r.implied_growth)}` +
               `<br>OE 3年均 ${fmt(r.oe_3y_avg, "bn$")} · 正常化 ${fmt(r.oe_normalized, "bn$")} → 估值用 ${fmt(r.oe_base, "bn$")}` +
               `<br>OE yield ${pct(r.earnings_yield)} vs 10y ${T != null ? (T*100).toFixed(2) + "%" : "?"}` +
               ` · 净现金(含短期投资) ${fmt(r.net_cash ?? ((r.liquid ?? r.cash ?? 0) - (r.total_debt ?? 0)), "bn$")}${r.bs_end ? `（${esc(r.bs_end)} 季报）` : "（年报）"}` +
               `<br>SBC 3年均 ${fmt(r.sbc_3y_avg, "bn$")}（${r.sbc_estimated ? "按股本稀释估算，" : ""}${r.net_cash == null || r.oe_from_fcf > 0 ? "已从OE扣除" : "已含于净利润，不重复扣"}）`}]}, PCFG);
  } else {
    Plotly.newPlot("dVal", [], noData("无法估值（缺市值或股东盈余≤0）"), PCFG);
  }
  // price ladder (per share): buy / fair / staged selling levels and the current price
  const L = [r.price_buy, r.price_fair, r.price_trim1, r.price_trim2, r.price_exit];
  if (L.every(isNum) && isNum(r.price)) {
    const top = Math.max(r.price, L[4]) * 1.15, edges = [0, ...L, top];
    const zc = ["#cfeedd", "#e6f5ec", "#f1f2f4", "#fbe7c6", "#f7cf9b", "#f3b9b3"];
    const zn = ["买入区", "买入–合理", "持有", "减仓① 卖1/3", "减仓② 再卖1/3", "清仓"];
    const shapes = zc.map((c, i) => ({type:"rect", x0:edges[i], x1:edges[i + 1], y0:0, y1:1, yref:"paper", fillcolor:c, line:{width:0}, layer:"below"}));
    const labs = ["买入价", "合理价", "减仓①", "减仓②", "清仓价"];
    const ann = [
      ...zn.map((t, i) => ({x:(edges[i] + edges[i + 1]) / 2, y:0.92, yref:"paper", text:t, showarrow:false, font:{size:11, color:"#555"}})),
      ...L.map((x, i) => ({x, y:0.08, yref:"paper", text:`${labs[i]}<br>${fmt(x, "px")}`, showarrow:false, font:{size:11}}))];
    const tr = r.trim_return, xr = r.exit_return;
    Plotly.newPlot("dPrice", [{type:"scatter", mode:"markers+text", x:[r.price], y:[0.5], text:[`现价 ${fmt(r.price, "px")}`],
        textposition:"top center", marker:{symbol:"triangle-down", size:16, color:"#1d2430"}, hoverinfo:"skip"}],
      {...BASE, margin:{l:20,r:20,t:35,b:25}, showlegend:false, shapes, annotations:ann,
       title:{text:`价格建议（每股）· 现价 ${fmt(r.price, "px")} · 预期年化 ${fmt(r.expected_return, "er")} · ${esc(r.price_zone)}` +
                   ` · 上涨/下跌 ${fmt(r.reward_risk, "x")}` +
                   ` <span style="font-size:11px;color:#6b7380">（合理价=年化${fmt(V.discount_rate, "pct")}，减仓①=${fmt(tr, "pct1")}，清仓=${fmt(xr, "pct1")}）</span>`, font:{size:13}},
       xaxis:{range:[0, top], tickprefix:"$", showgrid:false}, yaxis:{visible:false, range:[0, 1]}}, PCFG);
  } else {
    Plotly.newPlot("dPrice", [], noData("没有价格建议（缺股价，或股东盈余≤0）"), PCFG);
  }
  if (scroll) el.scrollIntoView({behavior:"smooth", block:"start"});
}

drawScatters();
drawTable();
// first draw can happen before the grid settles: refit every chart once the page is laid out
window.addEventListener("load", () => document.querySelectorAll(".plot").forEach(el => el.data && Plotly.Plots.resize(el)));
</script>
</body>
</html>
"""
