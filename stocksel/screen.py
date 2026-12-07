"""Pipeline: SEC frames -> Gate 2 quality -> industry/exchange filter -> Gate 5 valuation -> reports."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd

from . import fundamentals as F
from . import market as M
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
    keep = V.value(keep, vcfg, treasury)
    keep["hunting_ground"] = keep["market_cap"].between(cfg["size"]["hunting_min"], cfg["size"]["hunting_max"])

    # ---------- output ----------
    out = Path(args.out) / dt.date.today().strftime("%Y%m%d")
    out.mkdir(parents=True, exist_ok=True)
    agg.sort_values(["n_fails", "roic_median"], ascending=[True, False]).to_csv(
        out / "quality_all.csv", index=False)
    order = {"BUY-ZONE": 0, "WATCH": 1, "EXPENSIVE": 2, "NO PRICE": 3}
    keep = keep.assign(_o=keep["verdict"].map(order)).sort_values(
        ["quality_pass", "_o", "price_to_value"], ascending=[False, True, True]).drop(columns="_o")
    keep.to_csv(out / "candidates.csv", index=False)
    (out / "summary.md").write_text(_summary(agg, keep, cfg, treasury), encoding="utf-8")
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
        return f"{v:.2f}"
    return str(v)


COLS = [("ticker", "Ticker", ""), ("name", "Name", ""), ("size_bucket", "Size", ""),
        ("market_cap", "Mcap $B", "bn"), ("roic_median", "ROIC med", "pct"),
        ("gm_median", "GM med", "pct"), ("fcf_conversion", "FCF/NI", "x"),
        ("earnings_yield", "OE yield", "pct1"), ("implied_growth", "Implied g", "pct1"),
        ("growth_assumed", "Assumed g", "pct1"), ("price_to_value", "P/IV", "x"),
        ("analysts", "Analysts", ""), ("sic_desc", "Industry", ""), ("notes", "Notes", "")]


QCOLS = [("ticker", "Ticker", ""), ("name", "Name", ""), ("market_cap", "Mcap $B", "bn"),
         ("roic_median", "ROIC med", "pct"), ("roe_median", "ROE med", "pct"),
         ("gm_median", "GM med", "pct"), ("fcf_conversion", "FCF/NI", "x"),
         ("revenue_cagr", "Rev CAGR", "pct1"), ("share_change_5y", "Shares 5y", "pct1"),
         ("oe_3y_avg", "OE 3y $B", "bn"), ("verdict", "Verdict", ""), ("sic_desc", "Industry", ""),
         ("notes", "Notes", "")]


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
         f"- BUY-ZONE: {int((passed['verdict'] == 'BUY-ZONE').sum())} · "
         f"WATCH: {int((passed['verdict'] == 'WATCH').sum())} · "
         f"EXPENSIVE: {int((passed['verdict'] == 'EXPENSIVE').sum())} · "
         f"NO PRICE: {int((passed['verdict'] == 'NO PRICE').sum())}\n",
         "## BUY-ZONE · hunting ground (small/mid cap $0.3–10B)\n",
         _table(buy[buy["hunting_ground"]]),
         "## BUY-ZONE · large / mega cap (>$10B)\n",
         _table(buy[mc > cfg["size"]["hunting_max"]]),
         "## BUY-ZONE · micro cap (<$0.3B, liquidity & governance risk)\n",
         _table(buy[mc < cfg["size"]["hunting_min"]]),
         "## WATCH (price implies less growth than history, but no 30% discount yet)\n",
         _table(passed[passed["verdict"] == "WATCH"]),
         "## Near-miss (failed one quality check) with BUY-ZONE/WATCH price\n",
         _table(near[near["verdict"].isin(["BUY-ZONE", "WATCH"])].head(30)),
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
