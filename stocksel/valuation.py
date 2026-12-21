"""Gate 5 (price vs. intrinsic value): earnings yield, reverse DCF, conservative DCF."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def pv_constant_growth(oe0, g, r, gt, years=10):
    pv, cf = 0.0, oe0
    for t in range(1, years + 1):
        cf *= 1 + g
        pv += cf / (1 + r) ** t
    return pv + cf * (1 + gt) / (r - gt) / (1 + r) ** years


def implied_growth(target, oe0, r, gt, years=10):
    """Growth rate (years 1-N) the current price implies. Reverse DCF."""
    if not (oe0 > 0 and target > 0):
        return np.nan
    lo, hi = -0.5, 1.0
    if pv_constant_growth(oe0, lo, r, gt, years) > target:
        return lo
    if pv_constant_growth(oe0, hi, r, gt, years) < target:
        return hi
    for _ in range(100):
        mid = (lo + hi) / 2
        if pv_constant_growth(oe0, mid, r, gt, years) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def intrinsic_value_fade(oe0, g0, r, gt, years=10):
    """Conservative DCF: growth fades linearly from g0 to terminal gt."""
    if not oe0 > 0:
        return np.nan
    pv, cf = 0.0, oe0
    for t in range(1, years + 1):
        g = g0 + (gt - g0) * (t - 1) / max(years - 1, 1)
        cf *= 1 + g
        pv += cf / (1 + r) ** t
    return pv + cf * (1 + gt) / (r - gt) / (1 + r) ** years


def net_cash(df: pd.DataFrame) -> np.ndarray:
    """Cash + investments - debt, from the latest 10-Q when available (liquid_latest and
    debt_latest always come as a pair), else the last annual report."""
    liquid = df["liquid"].fillna(df["cash"]) if "liquid" in df else df["cash"]
    debt = df["total_debt"]
    if "liquid_latest" in df and "debt_latest" in df:
        q = df["liquid_latest"].notna() & df["debt_latest"].notna()
        liquid, debt = df["liquid_latest"].where(q, liquid), df["debt_latest"].where(q, debt)
    return (liquid.fillna(0) - debt.fillna(0)).to_numpy(dtype=float)


def growth_candidates(row) -> list[float]:
    # latest TTM and latest-quarter revenue growth (10-Q) keep the base case honest when a
    # business decelerates; the lowest candidate wins (conservative by design)
    cands = [row.get("revenue_cagr"), row.get("revenue_cagr_5y"), row.get("oe_cagr"),
             row.get("rev_ttm_yoy"), row.get("rev_q_yoy")]
    return [float(c) for c in cands if c is not None and not math.isnan(c)]


def conservative_growth(row, cap, floor=-0.10):
    """'Lower edge' of history: min of 10y/5y revenue CAGR and owner-earnings CAGR.
    No longer floored at 0: a shrinking business is valued as shrinking (down to `floor`)."""
    cands = growth_candidates(row)
    if not cands:
        return 0.0
    return float(min(max(min(cands), floor), cap))


def terminal_for(g0, gt):
    """A business that has been shrinking gets no perpetual growth."""
    return min(gt, max(g0, 0.0))


def normalised_oe(oe3, margin_median, revenue):
    """Cycle-normalised owner earnings: 10y median OE margin x latest revenue.
    The base case uses the lower of this and the 3-year average, so peak-margin
    years do not make a cyclical look cheap."""
    norm = margin_median * revenue if (margin_median == margin_median and revenue == revenue
                                       and revenue > 0) else np.nan
    if not norm == norm:
        return oe3, np.nan
    if not oe3 == oe3:
        return norm, norm
    return min(oe3, norm), norm


def size_bucket(mc):
    if not mc > 0:
        return "unknown"
    for limit, label in [(3e8, "micro <0.3B"), (2e9, "small 0.3-2B"),
                         (1e10, "mid 2-10B"), (2e11, "large 10-200B")]:
        if mc < limit:
            return label
    return "mega >200B"


def implied_return(op_value, oe0, g0, gt, years=10, lo=None, hi=0.60):
    """Expected annual return (IRR) from buying the operations at `op_value`, given the
    base-case cash flows (oe0 growing at g0, fading to terminal). Bisection on the rate."""
    term = terminal_for(g0, gt)
    lo = term + 0.005 if lo is None else lo
    if not (oe0 > 0) or not (op_value == op_value):
        return np.nan
    if op_value <= 0:
        return hi                       # market cap below net cash: return is "very high"
    pv = lambda r: intrinsic_value_fade(oe0, g0, r, term, years)
    if pv(hi) >= op_value:
        return hi
    if pv(lo) <= op_value:
        return lo
    for _ in range(80):
        mid = (lo + hi) / 2
        if pv(mid) > op_value:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


PRICE_ZONES = ["≤买入价", "买入–合理", "合理–减仓①", "减仓①", "减仓②", "≥清仓价"]


def price_levels(df: pd.DataFrame, vcfg: dict, treasury: float) -> pd.DataFrame:
    """Per-share price suggestions from one base-case DCF at different required returns:
    buy = 70% of fair value; fair = discount rate; staged selling: sell 1/3 at trim1
    (trim_return), 1/3 at trim2 (midway), the rest at exit (Treasury + spread)."""
    df = df.copy()
    r, gt, n = vcfg["discount_rate"], vcfg["terminal_growth"], vcfg["dcf_years"]
    exit_r = max(treasury + vcfg.get("exit_return_spread", 0.01), vcfg.get("exit_return_min", 0.06))
    trim_r = max(vcfg.get("trim_return", 0.075), exit_r + 0.005)
    rates = {"fair": r, "trim1": trim_r, "trim2": (trim_r + exit_r) / 2, "exit": exit_r}
    df["exit_return"], df["trim_return"] = exit_r, trim_r

    nc = net_cash(df)
    shares = (df["market_cap"] / df["price"].where(df["price"] > 0)).to_numpy(dtype=float)
    oe, g = df["oe_base"].to_numpy(dtype=float), df["growth_assumed"].to_numpy(dtype=float)
    for name, rate in rates.items():
        val = np.array([intrinsic_value_fade(o, gg, rate, terminal_for(gg, gt), n) if o > 0 else np.nan
                        for o, gg in zip(oe, g)], dtype=float) + nc
        df[f"price_{name}"] = np.where(val > 0, val / shares, np.nan)
    df["price_buy"] = df["price_fair"] * (1 - vcfg["margin_of_safety"])

    op_value = df["market_cap"].to_numpy(dtype=float) - nc
    df["expected_return"] = [implied_return(v, o, gg, gt, n) for v, o, gg in zip(op_value, oe, g)]

    # risk/reward from the scenarios: upside to bull value vs downside to bear value
    mc = df["market_cap"]
    up, down = df["intrinsic_value_bull"] - mc, mc - df["intrinsic_value_bear"]
    df["reward_risk"] = np.where(down > 0, up / down.where(down > 0), np.inf)
    df.loc[mc.isna() | df["intrinsic_value_bull"].isna(), "reward_risk"] = np.nan
    rr_min = vcfg.get("reward_risk_min", 0.5)
    # noted only where it changes a decision (for EXPENSIVE names it is the norm)
    bad_rr = (df["reward_risk"] < rr_min) & (df["verdict"] != "EXPENSIVE")

    p = df["price"]
    edges = [df["price_buy"], df["price_fair"], df["price_trim1"], df["price_trim2"], df["price_exit"]]
    zone = np.select([p <= edges[0], p <= edges[1], p < edges[2], p < edges[3], p < edges[4], p >= edges[4]],
                     PRICE_ZONES, default="")
    df["price_zone"] = np.where(p.isna() | df["price_fair"].isna(), "", zone)
    df["notes"] = [("; ".join(x for x in (nt, f"风险回报不利(上涨/下跌 {rr:.2f})") if x) if b else nt)
                   for nt, rr, b in zip(df["notes"].fillna(""), df["reward_risk"], bad_rr)]
    return df


VERDICTS = ["BUY-ZONE", "VALUE-TRAP?", "CYCLICAL-PEAK?", "WATCH", "EXPENSIVE", "NO PRICE"]


def estimate_missing_sbc(df: pd.DataFrame) -> pd.DataFrame:
    """When no SBC is reported but the share count grows, assume the dilution is equity pay:
    SBC ~ annual share growth x market cap. Marked in `sbc_estimated`. Deducted from owner
    earnings only for the years that used the cash-flow fallback (`oe_from_fcf`): net income
    has already expensed equity pay, reported separately or not."""
    df = df.copy()
    sbc = df["sbc_3y_avg"] if "sbc_3y_avg" in df else pd.Series(np.nan, index=df.index)
    ch = df["share_change_5y"] if "share_change_5y" in df else pd.Series(np.nan, index=df.index)
    # above ~3%/yr, share growth is more likely issuance or acquisitions than equity pay
    growth = ((1 + ch.clip(lower=0)) ** (1 / 5) - 1).clip(upper=0.03)
    est = (growth * df["market_cap"]).where((sbc.isna() | (sbc <= 0)) & (ch > 0.002))
    df["sbc_estimated"] = est.notna()
    df["sbc_3y_avg"] = sbc.where(~df["sbc_estimated"], est)
    est = est * (df["oe_from_fcf"].fillna(0) if "oe_from_fcf" in df else 0.0)
    rev = df["revenue"].where(df["revenue"] > 0) if "revenue" in df else np.nan
    df["oe_3y_avg"] = df["oe_3y_avg"] - est.fillna(0)
    if "oe_margin_median" in df:
        df["oe_margin_median"] = df["oe_margin_median"] - (est / rev).fillna(0)
    if "oe_margin_3y" in df:
        df["oe_margin_3y"] = df["oe_margin_3y"] - (est / rev).fillna(0)
    return df


def shareholder_yield(df: pd.DataFrame) -> pd.DataFrame:
    """Last fiscal year's cash dividends (regular + special) and buybacks over market cap."""
    df = df.copy()
    mc = df["market_cap"].where(df["market_cap"] > 0)
    div = df["dividends_last"] if "dividends_last" in df else pd.Series(0.0, index=df.index)
    bb = df["buybacks_last"] if "buybacks_last" in df else pd.Series(0.0, index=df.index)
    df["dividend_yield"] = div.fillna(0) / mc
    df["buyback_yield"] = bb.fillna(0) / mc
    df["shareholder_yield"] = df["dividend_yield"] + df["buyback_yield"]
    return df


def cash_flow_check(df: pd.DataFrame, vcfg: dict, nc: np.ndarray) -> pd.DataFrame:
    """Cross-check for heavy investors: owner earnings charge capex only up to D&A, so when
    capex runs far above D&A also value TTM (FCF - SBC) with the base-case growth."""
    df = df.copy()
    col = lambda k: df[k].astype(float) if k in df else pd.Series(np.nan, index=df.index)
    df["capex_to_dna"] = col("capex_ttm") / col("dna_ttm").where(col("dna_ttm") > 0)
    sbc = col("sbc_ttm").abs().fillna(col("sbc_3y_avg")).fillna(0)     # no 10-Q figure: 3y average or estimate
    fcf = df["fcf_sbc_ttm"] = col("cfo_ttm") - col("capex_ttm").fillna(0) - sbc
    iv = np.array([intrinsic_value_fade(f, g, vcfg["discount_rate"], terminal_for(g, vcfg["terminal_growth"]),
                                        vcfg["dcf_years"]) if f > 0 else np.nan
                   for f, g in zip(fcf, df["growth_assumed"])], dtype=float) + nc
    df["price_to_value_fcf"] = np.where(iv > 0, df["market_cap"] / np.where(iv > 0, iv, 1), np.nan)
    df["fcf_sbc_negative"] = (fcf <= 0).to_numpy()
    return df


def context_notes(row, vcfg: dict) -> list[str]:
    """Things to check by hand. They never change the verdict."""
    out = []
    num = lambda k: row.get(k) if row.get(k) is not None and row.get(k) == row.get(k) else None
    ratio, piv = num("capex_to_dna"), num("price_to_value_fcf")
    if ratio is not None and ratio > vcfg.get("capex_to_dna_note", 1.5):
        if row.get("fcf_sbc_negative"):
            out.append(f"资本开支为折旧的{ratio:.1f}倍, 自由现金流−SBC为负")
        elif piv is not None:
            out.append(f"资本开支为折旧的{ratio:.1f}倍, 按自由现金流−SBC估 P/IV {piv:.2f}")
    acq, cfo = num("acquisitions_ttm"), num("cfo_ttm")
    if acq is not None and cfo is not None and cfo > 0 and acq / cfo > vcfg.get("acquisition_to_cfo_note", 0.20):
        out.append(f"收购支出占经营现金流{acq / cfo:.0%}, 查同店/有机增长")
    lease, dep, mc, liq = num("lease_liability"), num("customer_deposits"), num("market_cap"), num("liquid_latest")
    if liq is None:
        liq = num("liquid")
    if lease is not None and mc is not None and mc > 0 and lease / mc > vcfg.get("lease_to_mcap_note", 0.25):
        out.append(f"经营租赁负债${lease / 1e6:,.0f}M(市值的{lease / mc:.0%}), 未计入债务")
    if dep is not None and liq is not None and liq > 0 and dep / liq > vcfg.get("deposits_to_cash_note", 0.25):
        out.append(f"客户预付款/递延收入${dep / 1e6:,.0f}M(现金的{dep / liq:.0%})")
    if isinstance(row.get("bs_note"), str) and row["bs_note"]:
        out.append(row["bs_note"])
    return out


def value(df: pd.DataFrame, vcfg: dict, treasury: float) -> pd.DataFrame:
    df = shareholder_yield(estimate_missing_sbc(df.copy()))
    r, gt, n = vcfg["discount_rate"], vcfg["terminal_growth"], vcfg["dcf_years"]
    cap, floor = vcfg["growth_cap"], vcfg.get("growth_floor", -0.10)
    dg, dr = vcfg.get("scenario_growth_spread", 0.03), vcfg.get("scenario_rate_spread", 0.01)
    peak_ratio = vcfg.get("peak_margin_ratio", 1.25)
    bear_max = vcfg.get("bear_max_price_to_value", 1.0)
    buy_max = 1 - vcfg["margin_of_safety"]

    nc = net_cash(df)
    df["net_cash"] = nc
    mcap = df["market_cap"].to_numpy(dtype=float)
    op_value = mcap - nc                # value the operations: market cap minus net cash

    # ---- B: normalised earnings ----
    rows = df.to_dict("records")
    oe3 = df["oe_3y_avg"].to_numpy(dtype=float)
    base_norm = [normalised_oe(o, row.get("oe_margin_median", np.nan), row.get("revenue", np.nan))
                 for o, row in zip(oe3, rows)]
    oe_base = np.array([b for b, _ in base_norm], dtype=float)
    oe_norm = np.array([x for _, x in base_norm], dtype=float)
    df["oe_normalized"] = oe_norm
    df["oe_base"] = oe_base
    df["oe_bull"] = np.fmax(oe3, oe_norm)
    m3 = df.get("oe_margin_3y", pd.Series(np.nan, index=df.index)).to_numpy(dtype=float)
    mmed = df.get("oe_margin_median", pd.Series(np.nan, index=df.index)).to_numpy(dtype=float)
    df["margin_vs_median"] = np.where(mmed > 0, m3 / mmed, np.nan)
    peak = df["margin_vs_median"].to_numpy() > peak_ratio

    # ---- A: three scenarios ----
    g_base = np.array([conservative_growth(row, cap, floor) for row in rows])
    g_bear = np.maximum(g_base - dg, floor)
    g_bull = np.array([min(max(max(growth_candidates(row), default=0.0), g + dg), cap)
                       for row, g in zip(rows, g_base)])
    df["growth_assumed"], df["growth_bear"], df["growth_bull"] = g_base, g_bear, g_bull

    df = cash_flow_check(df, vcfg, nc)

    def ivs(oe, g, rate):
        return np.array([intrinsic_value_fade(o, gg, rate, terminal_for(gg, gt), n)
                         for o, gg in zip(oe, g)], dtype=float) + nc

    iv_bear = ivs(oe_base, g_bear, r + dr)
    iv_base = ivs(oe_base, g_base, r)
    iv_bull = ivs(df["oe_bull"].to_numpy(dtype=float), g_bull, max(r - dr, gt + 0.02))
    iv_raw = ivs(oe3, g_base, r)        # base case without normalisation, for the peak check
    ptv = lambda iv: np.where(iv > 0, mcap / np.where(iv > 0, iv, 1), np.nan)
    df["intrinsic_value_bear"], df["intrinsic_value"], df["intrinsic_value_bull"] = iv_bear, iv_base, iv_bull
    df["price_to_value_bear"], df["price_to_value"], df["price_to_value_bull"] = ptv(iv_bear), ptv(iv_base), ptv(iv_bull)
    ptv_raw = ptv(iv_raw)

    df["earnings_yield"] = oe_base / mcap
    df["ey_spread_vs_10y"] = df["earnings_yield"] - treasury
    df["implied_growth"] = [implied_growth(t, oe, r, gt, n) for t, oe in zip(op_value, oe_base)]
    df["size_bucket"] = df["market_cap"].apply(size_bucket)

    ey_ok = (df["ey_spread_vs_10y"] >= vcfg["min_earnings_yield_spread"]).to_numpy()
    p_base, p_bear = df["price_to_value"].to_numpy(), df["price_to_value_bear"].to_numpy()
    cheap = (p_base <= buy_max) & ey_ok
    robust = p_bear <= bear_max
    shrinking = g_base < 0
    growth_ok = (df["implied_growth"] <= df["growth_assumed"]).to_numpy() & ey_ok
    df["verdict"] = np.select(
        [np.isnan(mcap),
         cheap & shrinking,                       # cheap only because the business is shrinking
         cheap & robust,
         peak & ~cheap & (ptv_raw <= buy_max),    # looks cheap on peak earnings only
         growth_ok | cheap],                      # cheap but fragile (bear case > 1) lands here
        ["NO PRICE", "VALUE-TRAP?", "BUY-ZONE", "CYCLICAL-PEAK?", "WATCH"], default="EXPENSIVE")

    def notes(row, opv, pk, chp, rob):
        out = []
        if row.get("annual_form") in ("20-F", "40-F"):
            c = row.get("country")
            out.append(f"外国公司({row['annual_form']}, {c if isinstance(c, str) and c else '?'})")
        if opv <= 0:
            out.append("市值<净现金")
        if row.get("roic_median", 0) > 2:
            out.append("资本极轻(ROIC>200%)")
        if row.get("share_splits_adjusted", 0) > 0:
            out.append("股数已按拆股调整")
        if row.get("sbc_estimated"):
            how = "已从现金流口径扣除" if row.get("oe_from_fcf", 0) > 0 else "已含于净利润, 未另扣"
            out.append(f"SBC为估算(股本年增{(1 + row['share_change_5y']) ** 0.2 - 1:.1%}, 约${row['sbc_3y_avg'] / 1e6:,.0f}M, {how})")
        if row.get("ni_scale_fixed", 0) > 0:
            out.append(f"净利润单位已修正({int(row['ni_scale_fixed'])}年, SEC数据缺比例)")
        if pk:
            out.append(f"利润率处于10年高位(近3年/中位数 {row['margin_vs_median']:.1f}x)")
        if row.get("growth_assumed", 0) < 0:
            out.append(f"历史在萎缩(保守增长 {row['growth_assumed']:.1%})")
        if chp and not rob:
            out.append("悲观情形不便宜")
        if row["verdict"] not in ("EXPENSIVE", "NO PRICE"):   # only where a decision is near
            out.extend(context_notes(row, vcfg))
        return "; ".join(out)
    recs = df.to_dict("records")
    op_safe = np.where(np.isnan(op_value), 1, op_value)
    df["notes"] = [notes(row, o, pk, c, rb) for row, o, pk, c, rb in
                   zip(recs, op_safe, peak, cheap, robust)]
    return df
