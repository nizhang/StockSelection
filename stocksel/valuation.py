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


def conservative_growth(row, cap):
    """'Lower edge' of history: min of 10y/5y revenue CAGR and owner-earnings CAGR."""
    cands = [row.get("revenue_cagr"), row.get("revenue_cagr_5y"), row.get("oe_cagr")]
    cands = [c for c in cands if c is not None and not math.isnan(c)]
    if not cands:
        return 0.0
    return float(min(max(min(cands), 0.0), cap))


def size_bucket(mc):
    if not mc > 0:
        return "unknown"
    for limit, label in [(3e8, "micro <0.3B"), (2e9, "small 0.3-2B"),
                         (1e10, "mid 2-10B"), (2e11, "large 10-200B")]:
        if mc < limit:
            return label
    return "mega >200B"


def value(df: pd.DataFrame, vcfg: dict, treasury: float) -> pd.DataFrame:
    df = df.copy()
    r, gt, n = vcfg["discount_rate"], vcfg["terminal_growth"], vcfg["dcf_years"]
    net_cash = df["cash"].fillna(0) - df["total_debt"].fillna(0)
    # value the operations: market cap minus net cash
    op_value = df["market_cap"] - net_cash

    df["earnings_yield"] = df["oe_3y_avg"] / df["market_cap"]
    df["ey_spread_vs_10y"] = df["earnings_yield"] - treasury
    df["implied_growth"] = [implied_growth(t, oe, r, gt, n) for t, oe in zip(op_value, df["oe_3y_avg"])]
    df["growth_assumed"] = [conservative_growth(row, vcfg["growth_cap"]) for row in df.to_dict("records")]
    dcf = np.array([intrinsic_value_fade(oe, g, r, gt, n) for oe, g in
                    zip(df["oe_3y_avg"], df["growth_assumed"])], dtype=float)
    df["intrinsic_value"] = dcf + net_cash.to_numpy()
    df["price_to_value"] = df["market_cap"] / df["intrinsic_value"].where(df["intrinsic_value"] > 0)
    df["size_bucket"] = df["market_cap"].apply(size_bucket)

    mos_ok = df["price_to_value"] <= 1 - vcfg["margin_of_safety"]
    ey_ok = df["ey_spread_vs_10y"] >= vcfg["min_earnings_yield_spread"]
    growth_ok = df["implied_growth"] <= df["growth_assumed"]
    df["verdict"] = np.select(
        [df["market_cap"].isna(), mos_ok & ey_ok, growth_ok & ey_ok],
        ["NO PRICE", "BUY-ZONE", "WATCH"], default="EXPENSIVE")

    def notes(row, opv):
        n = []
        if row.get("annual_form") in ("20-F", "40-F"):
            c = row.get("country")
            n.append(f"外国公司({row['annual_form']}, {c if isinstance(c, str) and c else '?'})")
        if opv <= 0:
            n.append("市值<净现金")
        if row.get("roic_median", 0) > 2:
            n.append("资本极轻(ROIC>200%)")
        if row.get("share_splits_adjusted", 0) > 0:
            n.append("股数已按拆股调整")
        return "; ".join(n)
    df["notes"] = [notes(r, opv) for r, opv in zip(df.to_dict("records"), op_value.fillna(1))]
    return df
