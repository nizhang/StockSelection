"""Pipeline: SEC frames -> Gate 2 quality -> industry/exchange filter -> Gate 5 valuation -> reports."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

from . import fundamentals as F
from . import market as M
from . import profile as P
from . import quarterly as Q
from . import report as R
from . import valuation as V
from .frames import build_panel, load_company_info, load_ticker_map
from .sec_client import SecClient


def _excluded_sic(sic, ranges, include):
    if include:
        return sic not in include
    if sic is None:
        return False
    return any(lo <= sic <= hi for lo, hi in ranges)


def run(cfg: dict, args, log=print) -> Path:
    scfg, ucfg, qcfg, vcfg = cfg["sec"], cfg["universe"], cfg["quality"], cfg["valuation"]
    client = SecClient(scfg["user_agent"], scfg["cache_dir"], offline=args.offline)

    this_year = dt.date.today().year
    years = list(range(this_year - ucfg["history_years"] - 1, this_year + 1))

    # ---------- data ----------
    panel = build_panel(client, years, scfg["recent_max_age_days"], log)
    panel = F.add_derived(panel)
    fx = panel[panel["ni_scale_fixed"]]
    if len(fx):
        log(f"[frames] net income tagged without scale, rescaled: {len(fx)} company-years "
            f"({fx['cik'].nunique()} companies)")
    if panel["sbc"].notna().sum() == 0:
        log("[frames] WARNING: no stock-based compensation data cached; owner earnings are NOT "
            "reduced by SBC. Run once without --offline to download the SBC frames.")
    if "short_term_investments" not in panel or panel["short_term_investments"].notna().sum() == 0:
        log("[frames] WARNING: no short-term investment data cached; net cash uses cash only. "
            "Run once without --offline to download it.")
    tickers = load_ticker_map(client)
    panel = panel[panel["cik"].isin(tickers["cik"])]  # currently listed filers only
    if args.tickers:
        want = {t.strip().upper() for t in args.tickers.split(",")}
        panel = panel[panel["cik"].isin(tickers.loc[tickers["ticker"].isin(want), "cik"])]

    # ---------- Gate 2: business quality ----------
    agg = F.aggregate(panel, ucfg["history_years"])
    agg = F.apply_checks(agg, qcfg)
    agg = agg.merge(tickers, on="cik", how="left")
    # skip companies whose latest 10-K is stale (delisted / acquired)
    agg = agg[agg["last_fy"] >= this_year - 2]
    log(f"[gate2] companies with data: {len(agg)}, quality pass: {int(agg['quality_pass'].sum())}")

    keep = agg[agg["n_fails"] <= qcfg["near_miss_max_fails"]].copy()

    # ---------- industry & exchange ----------
    # --offline only skips the heavy frames download; company info (SIC, exchange)
    # for newly surviving companies is still fetched, otherwise they'd bypass the filters
    info_client = client
    if args.offline:
        try:
            info_client = SecClient(scfg["user_agent"], scfg["cache_dir"])
        except ValueError:
            log("[filter] WARNING: no valid user_agent; companies without cached info skip SIC/exchange filter")
    info = pd.DataFrame([{"cik": c, **load_company_info(info_client, int(c))} for c in keep["cik"]])
    if info.empty:
        info = pd.DataFrame(columns=["cik", "sic", "sic_desc", "exchanges"])
    keep = keep.merge(info, on="cik", how="left")
    ex_sic = keep["sic"].apply(lambda s: _excluded_sic(
        None if pd.isna(s) else int(s), ucfg["exclude_sic_ranges"], ucfg["include_sic"]))
    allowed = set(ucfg["allowed_exchanges"])
    ex_exch = keep["exchanges"].fillna("").apply(
        lambda e: bool(e) and not (set(e.split(",")) & allowed))
    keep = keep[~ex_sic & ~ex_exch]
    log(f"[filter] after SIC/exchange filter: {len(keep)} "
        f"(pass {int(keep['quality_pass'].sum())}, near-miss {int((~keep['quality_pass']).sum())})")

    # ---------- Gate 5: valuation ----------
    # --offline only applies to SEC data; Treasury yield and prices are always live
    treasury = M.treasury_10y(vcfg["treasury_10y"], vcfg["fetch_treasury"] and not args.no_market, log)
    mkt = M.market_data(keep["ticker"].dropna().tolist(), use_yf=not args.no_market,
                        analysts=args.analysts, prices_file=args.prices, log=log)
    keep = keep.merge(mkt, on="ticker", how="left")
    # recent trend (10-Q TTM) first: TTM revenue growth is one of the base-case growth candidates
    ttm = Q.ttm_metrics(info_client, keep["cik"], scfg["recent_max_age_days"], log)
    keep = keep.merge(ttm, on="cik", how="left")
    keep = V.value(keep, vcfg, treasury)
    keep = V.price_levels(keep, vcfg, treasury)
    keep = Q.apply_red_flags(keep, {"growth_cap": vcfg["growth_cap"], **(cfg.get("redflags") or {})})
    keep = M.earnings_soon(keep, cfg.get("report", {}).get("earnings_warn_days", 7))
    log(f"[ttm] with TTM data: {int(keep['ttm_end'].notna().sum())}/{len(keep)}, "
        f"BUY-ZONE downgraded by red flags: {int(keep['downgraded'].sum())}")
    keep["hunting_ground"] = keep["market_cap"].between(cfg["size"]["hunting_min"], cfg["size"]["hunting_max"])

    # ---------- output ----------
    out = Path(args.out) / dt.date.today().strftime("%Y%m%d")
    out.mkdir(parents=True, exist_ok=True)
    agg.sort_values(["n_fails", "roic_median"], ascending=[True, False]).to_csv(
        out / "quality_all.csv", index=False)
    order = {v: i for i, v in enumerate(V.VERDICTS)}
    keep = keep.assign(_o=keep["verdict"].map(order)).sort_values(
        ["quality_pass", "_o", "price_to_value"], ascending=[False, True, True]).drop(columns="_o")
    keep.to_csv(out / "candidates.csv", index=False)
    (out / "summary.md").write_text(_summary(agg, keep, cfg, treasury), encoding="utf-8")
    F.yearly(panel, keep["cik"], ucfg["history_years"]).to_csv(out / "history.csv", index=False)
    R.write_meta(out, agg, treasury)
    if not args.no_market:
        try:
            P.fetch(info_client, out, keep, cfg.get("profile"), log=log)
        except Exception as e:  # noqa: BLE001  (profiles are optional: still build the report)
            log(f"[profile] skipped: {e}")
    R.build_report(out, cfg, log)
    log(f"[done] {out.resolve()}")
    return out


def _fmt(v, kind):
    if pd.isna(v):
        return "–"
    if kind == "pct":
        return f"{v:.0%}"
    if kind == "pct1":
        return f"{v:.1%}"
    if kind == "bn":
        return f"{v / 1e9:.1f}"
    if kind == "x":
        return "∞" if v == float("inf") else f"{v:.2f}"
    if kind == "er":
        return "≥60%" if v >= 0.6 else f"{v:.1%}"
    if kind == "px":
        return f"{v:,.2f}"
    if kind == "q":
        return "pass" if v else "near-miss"
    return str(v)


COLS = [("ticker", "Ticker", ""), ("name", "Name", ""), ("size_bucket", "Size", ""),
        ("market_cap", "Mcap $B", "bn"), ("roic_median", "ROIC med", "pct"),
        ("gm_median", "GM med", "pct"), ("fcf_conversion", "FCF/NI", "x"),
        ("earnings_yield", "OE yield", "pct1"), ("implied_growth", "Implied g", "pct1"),
        ("growth_assumed", "Assumed g", "pct1"), ("price_to_value", "P/IV", "x"),
        ("price_to_value_bear", "P/IV bear", "x"), ("margin_vs_median", "Margin/10y", "x"),
        ("rev_ttm_yoy", "Rev TTM yoy", "pct1"), ("rev_q_yoy", "Rev Q yoy", "pct1"),
        ("shareholder_yield", "Sh. yield", "pct1"),
        ("red_flags", "Red flags", ""),
        ("analysts", "Analysts", ""), ("sic_desc", "Industry", ""), ("notes", "Notes", "")]


QCOLS = [("ticker", "Ticker", ""), ("name", "Name", ""), ("market_cap", "Mcap $B", "bn"),
         ("roic_median", "ROIC med", "pct"), ("roe_median", "ROE med", "pct"),
         ("gm_median", "GM med", "pct"), ("fcf_conversion", "FCF/NI", "x"),
         ("revenue_cagr", "Rev CAGR", "pct1"), ("share_change_5y", "Shares 5y", "pct1"),
         ("oe_3y_avg", "OE 3y $B", "bn"), ("verdict", "Verdict", ""), ("sic_desc", "Industry", ""),
         ("notes", "Notes", "")]


PCOLS = [("ticker", "Ticker", ""), ("name", "Name", ""), ("verdict", "Verdict", ""),
         ("quality_pass", "Quality", "q"), ("price", "Price", "px"), ("expected_return", "Exp. return", "er"),
         ("price_buy", "买入价", "px"), ("price_fair", "合理价", "px"), ("price_trim1", "减仓①", "px"),
         ("price_trim2", "减仓②", "px"), ("price_exit", "清仓价", "px"), ("price_zone", "Zone", ""),
         ("reward_risk", "Up/Down", "x"), ("red_flags", "Red flags", ""), ("next_earnings", "Earnings", "")]


def _table(df, cols=COLS):
    if df.empty:
        return "_none_\n"
    lines = ["| " + " | ".join(h for _, h, _ in cols) + " |",
             "|" + "---|" * len(cols)]
    for r in df.to_dict("records"):
        lines.append("| " + " | ".join(_fmt(r.get(c), k) for c, _, k in cols) + " |")
    return "\n".join(lines) + "\n"


def _summary(agg, keep, cfg, treasury):
    v = cfg["valuation"]
    passed = keep[keep["quality_pass"]]
    near = keep[~keep["quality_pass"]]
    buy = passed[passed["verdict"] == "BUY-ZONE"]
    mc = buy["market_cap"]
    s = [f"# Stock screen {dt.date.today():%Y-%m-%d}\n",
         f"10y Treasury {treasury:.2%} · discount rate {v['discount_rate']:.0%} · "
         f"terminal g {v['terminal_growth']:.1%} · margin of safety {v['margin_of_safety']:.0%}\n",
         "## Funnel\n",
         f"- Companies with 10-K data: {len(agg)}",
         f"- Gate 2 quality pass: {int(agg['quality_pass'].sum())}",
         f"- After industry/exchange filter: {len(passed)} (+{len(near)} near-miss)",
         "- " + " · ".join(f"{vv}: {int((passed['verdict'] == vv).sum())}" for vv in V.VERDICTS) + "\n",
         "估值三情形：base 用正常化盈余和保守增长；bear 增长-"
         f"{v.get('scenario_growth_spread', 0.03):.0%}、折现率+{v.get('scenario_rate_spread', 0.01):.0%}；"
         "BUY-ZONE 要求 base P/IV ≤ "
         f"{1 - v['margin_of_safety']:.1f} 且 bear P/IV ≤ {v.get('bear_max_price_to_value', 1.0):.1f}\n",
         "## BUY-ZONE · hunting ground (small/mid cap $0.3–10B)\n",
         _table(buy[buy["hunting_ground"]]),
         "## BUY-ZONE · large / mega cap (>$10B)\n",
         _table(buy[mc > cfg["size"]["hunting_max"]]),
         "## BUY-ZONE · micro cap (<$0.3B, liquidity & governance risk)\n",
         _table(buy[mc < cfg["size"]["hunting_min"]]),
         "## Downgraded BUY-ZONE → WATCH by red flags (recent 10-Q trend)\n",
         _table(passed[passed["downgraded"]]),
         "## 价格建议 Price levels — all BUY-ZONE and all near-miss (per share)\n",
         "预期年化 = 按 base 情形现金流、以现价买入的隐含年回报。买入价 = 合理价×"
         f"{1 - v['margin_of_safety']:.0%}；合理价 = 预期年化 {v['discount_rate']:.0%}；"
         "分批卖出：减仓①卖1/3、减仓②卖1/3、清仓价卖完"
         f"（对应预期年化 {keep['trim_return'].iloc[0]:.1%} / 中间值 / {keep['exit_return'].iloc[0]:.1%}）。"
         "价位随每周财报和股价更新，只作参考。\n" if len(keep) else "",
         _table(keep[(keep["verdict"] == "BUY-ZONE") | ~keep["quality_pass"]]
                .assign(_b=lambda d: d["verdict"] != "BUY-ZONE")
                .sort_values(["_b", "quality_pass", "expected_return"], ascending=[True, False, False]), PCOLS),
         "## VALUE-TRAP? (cheap, but the business has been shrinking — why is it cheap?)\n",
         _table(passed[passed["verdict"] == "VALUE-TRAP?"]),
         "## CYCLICAL-PEAK? (cheap only on peak-margin earnings; not cheap on normalised earnings)\n",
         _table(passed[passed["verdict"] == "CYCLICAL-PEAK?"]),
         "## WATCH (price implies less growth than history, or cheap but not in the bear case)\n",
         _table(passed[passed["verdict"] == "WATCH"]),
         "## Near-miss (failed one quality check) with BUY-ZONE/WATCH price\n",
         _table(near[near["verdict"].isin(["BUY-ZONE", "VALUE-TRAP?", "CYCLICAL-PEAK?", "WATCH"])].head(30)),
         f"## All Gate-2 quality passes ({len(passed)}), by ROIC\n",
         _table(passed.sort_values("roic_median", ascending=False), QCOLS),
         f"## Near-miss ({len(near)}): which check failed\n",
         _table(near.sort_values("roic_median", ascending=False),
                QCOLS[:4] + [("quality_fails", "Failed check", "")] + QCOLS[-3:]),
         "\n## Manual gates before any decision\n",
         "1. 能力圈：我能讲清楚它10年后靠什么赚钱吗？",
         "3. 护城河：哪一条？涨价10%客户会流失吗？在变宽还是变窄？",
         "4. 管理层：回购时机、并购纪律、股东信是否坦诚、薪酬与每股价值挂钩？",
         "5. 便宜的原因是暂时的，还是永久的？",
         "6. 如果股市关闭5年，我还愿意持有吗？\n"]
    return "\n".join(s)
