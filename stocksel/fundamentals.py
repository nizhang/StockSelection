"""Gate 2 (business quality): per-year derived metrics + 10-year aggregates + checks."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _cagr(a, b, n):
    if n <= 0 or not (a > 0 and b > 0):
        return np.nan
    return (b / a) ** (1 / n) - 1


def split_adjust(s: pd.Series, up: float = 1.8, down: float = 0.55):
    """Old 10-Ks are not restated for later splits (or a year may be tagged in
    thousands). Treat a year-over-year jump beyond [down, up] as a split/unit change
    and rescale all earlier years. Returns (adjusted series, number of adjustments)."""
    s = s.dropna()
    vals = s.to_numpy(dtype=float).copy()
    n_adj = 0
    for i in range(len(vals) - 1, 0, -1):
        a, b = vals[i - 1], vals[i]
        if a > 0 and b > 0 and not (down <= b / a <= up):
            r = b / a
            # snap to a clean split factor (2, 3, 1.5, 1000, 1/10 ...) so that
            # the same year's real buyback/issuance is not absorbed
            big = r if r > 1 else 1 / r
            f = round(big * 2) / 2
            if abs(big / f - 1) < 0.1:
                r = f if r > 1 else 1 / f
            vals[:i] *= r
            n_adj += 1
    return pd.Series(vals, index=s.index), n_adj


def _gm_downside(gm: pd.Series) -> dict:
    """Penalise only falling gross margin.
    gm_down_dev: RMS of year-over-year declines (rises count as 0).
    gm_trend:    last-3y average minus full-window median (slow erosion)."""
    gm = gm.dropna()
    d = gm.diff().dropna()
    down = float(np.sqrt(np.mean(np.minimum(d.to_numpy(), 0) ** 2))) if len(d) >= 3 else np.nan
    trend = gm.tail(3).mean() - gm.median() if len(gm) >= 5 else np.nan
    return {"gm_down_dev": down, "gm_trend": trend}


SCALES = (1e3, 1e6)


def fix_scale(val: pd.Series, ref: pd.Series, lo=0.6, hi=1.6):
    """Some filers tag a fact without its scale (e.g. net income 841 instead of 841,000,000,
    seen for ANET and LOPE in 10-K XBRL from 2021). Where `val` is >100x smaller than the
    reference and x1,000 or x1,000,000 brings it within [lo, hi] of it, rescale.
    Returns (fixed series, boolean mask of rescaled rows)."""
    val = val.copy()
    fixed = pd.Series(False, index=val.index)
    tiny = ref.notna() & val.notna() & (ref.abs() > 0) & (val.abs() * 100 < ref.abs())
    for f in SCALES:
        ok = tiny & ~fixed & ((val * f / ref).between(lo, hi))
        val[ok] = val[ok] * f
        fixed |= ok
    return val, fixed


def add_derived(p: pd.DataFrame) -> pd.DataFrame:
    p = p.copy()
    # net income sanity check against pretax - tax (else operating income after a 21% tax)
    big = lambda s: s.where(s.abs() > p["revenue"].abs() * 0.01)
    ref = big(p["pretax_income"] - p["income_tax"].fillna(0)).fillna(big(p["operating_income"] * 0.79))
    p["net_income"], p["ni_scale_fixed"] = fix_scale(p["net_income"], ref)
    gp = p["gross_profit"].fillna(p["revenue"] - p["cost_of_revenue"])
    p["gross_margin"] = gp / p["revenue"].where(p["revenue"] > 0)

    tax_rate = (p["income_tax"] / p["pretax_income"].where(p["pretax_income"] > 0)).clip(0, 0.35)
    p["tax_rate"] = tax_rate.fillna(0.21)
    p["nopat"] = p["operating_income"] * (1 - p["tax_rate"])

    col = lambda k: p[k] if k in p else pd.Series(np.nan, index=p.index)
    debt = p["debt_total"].fillna(p["debt_noncurrent"].fillna(0) + p["debt_current"].fillna(0))
    # convertible notes tagged separately: max() avoids double counting when also in LongTermDebt
    debt = np.fmax(debt, col("convertible_debt"))
    p["total_debt"] = debt + p["short_term_debt"].fillna(0)
    p["cash"] = p["cash"].fillna(0)
    # valuation only; ROIC keeps plain cash (conservative)
    p["liquid"] = p["cash"] + col("short_term_investments").fillna(0) + col("long_term_investments").fillna(0)

    eq = p["equity"].where(p["equity"] > 0)
    ic = (p["equity"] + p["total_debt"] - p["cash"])
    p["invested_capital"] = ic
    p["roic"] = p["nopat"] / ic.where(ic > 0)
    p["roe"] = p["net_income"] / eq
    # equity <= 0 with debt outstanding => infinitely levered (fails the check)
    p["debt_to_equity"] = np.where(
        p["equity"] > 0, p["total_debt"] / eq,
        np.where(p["equity"].notna() & (p["total_debt"] > 0), np.inf,
                 np.where(p["equity"].notna(), 0.0, np.nan)))

    # PP&E capex + capitalised software (missing software counts as 0)
    sw = col("capex_software").abs()
    p["capex"] = p["capex"].abs().add(sw, fill_value=0).where(p["capex"].notna() | sw.notna())
    p["fcf"] = p["cfo"] - p["capex"].fillna(0)
    # Owner earnings = NI + D&A - maintenance capex; maintenance capex ~= min(capex, D&A).
    # Working-capital swings are smoothed by using a 3-year average downstream.
    maint = np.minimum(p["capex"].fillna(0), p["dna"].fillna(p["capex"].fillna(0)))
    # Stock-based compensation is a real cost to owners, but GAAP net income has already
    # expensed it: deducting it again would double count. Only the fallback that starts from
    # operating cash flow (which adds SBC back) needs the deduction. Missing SBC counts as 0.
    sbc = p["sbc"].abs() if "sbc" in p else pd.Series(np.nan, index=p.index)
    p["sbc"] = sbc
    oe = p["net_income"] + p["dna"].fillna(0) - maint
    p["oe_from_fcf"] = p["dna"].isna()
    p["owner_earnings"] = oe.where(~p["oe_from_fcf"], p["fcf"] - sbc.fillna(0))
    return p


def _oe_margins(oe: pd.Series, rev: pd.Series) -> dict:
    m = (oe / rev.where(rev > 0)).dropna()
    r3 = rev.tail(3).where(rev.tail(3) > 0)
    return {"oe_margin_median": m.median() if len(m) >= 5 else np.nan,
            "oe_margin_3y": oe.tail(3).sum() / r3.sum() if r3.notna().all() and r3.sum() > 0 else np.nan}


def aggregate(p: pd.DataFrame, history_years: int = 10) -> pd.DataFrame:
    """One row per company summarising its last `history_years` fiscal years."""
    p = p[p["net_income"].notna()].sort_values(["cik", "year"])
    out = []
    for cik, g in p.groupby("cik", sort=False):
        g = g.tail(history_years)
        n = len(g)
        last = g.iloc[-1]
        ni_sum = g["net_income"].sum()
        ni3 = g["net_income"].tail(3).mean()
        oe = g["owner_earnings"]
        rev = g["revenue"]

        sh, n_split = split_adjust(g.set_index("year")["diluted_shares"])
        sh_old = sh.get(last["year"] - 5, np.nan)

        rec = {
            "cik": cik, "name": last["name"], "years": n,
            "first_fy": int(g["year"].iloc[0]), "last_fy": int(last["year"]),
            "fy_end": last["end"].date() if pd.notna(last["end"]) else None,
            "revenue": last["revenue"], "net_income": last["net_income"],
            "roic_median": g["roic"].median(), "roic_min": g["roic"].min(),
            "roic_n": int(g["roic"].notna().sum()),
            "roic_years_below_floor": None,  # filled in apply_checks
            "roe_median": g["roe"].median(),
            "debt_to_equity": last["debt_to_equity"],
            "gm_median": g["gross_margin"].median(), "gm_std": g["gross_margin"].std(),
            **_gm_downside(g["gross_margin"]),
            "positive_ni_ratio": (g["net_income"] > 0).mean(),
            "fcf_conversion": g["fcf"].sum() / ni_sum if ni_sum > 0 else np.nan,
            "capex_to_ni": g["capex"].sum() / ni_sum if ni_sum > 0 else np.nan,
            "total_debt": last["total_debt"], "cash": last["cash"], "liquid": last["liquid"],
            "sbc_3y_avg": g["sbc"].tail(3).mean(),
            "ni_scale_fixed": int(g["ni_scale_fixed"].sum()) if "ni_scale_fixed" in g else 0,
            "debt_payback_years": (last["total_debt"] / ni3) if ni3 > 0 else np.nan,
            "share_change_5y": sh.iloc[-1] / sh_old - 1 if sh_old > 0 else np.nan,
            "diluted_shares": sh.iloc[-1] if len(sh) else np.nan,
            "share_splits_adjusted": n_split,
            "buybacks_sum": g["buybacks"].sum(),
            "buybacks_last": abs(last["buybacks"]) if pd.notna(last.get("buybacks")) else 0.0,
            "dividends_last": abs(last["dividends_paid"]) if pd.notna(last.get("dividends_paid", np.nan)) else 0.0,
            "revenue_cagr": _cagr(rev.iloc[0], rev.iloc[-1], n - 1),
            "revenue_cagr_5y": _cagr(rev.iloc[-6], rev.iloc[-1], 5) if n >= 6 else np.nan,
            "oe_3y_avg": oe.tail(3).mean(),
            # share of the last 3 years whose owner earnings came from the cash-flow fallback
            "oe_from_fcf": float(g["oe_from_fcf"].tail(3).mean()),
            # for normalised earnings: OE margin over the cycle vs the last 3 years
            **_oe_margins(oe, rev),
            "oe_cagr": _cagr(oe.head(3).mean(), oe.tail(3).mean(), n - 3) if n >= 6 else np.nan,
            "_roic_series": g["roic"].to_numpy(),
        }
        out.append(rec)
    return pd.DataFrame(out)


def quality_checks(cfg: dict):
    """(column, op, threshold, allow_na, label). allow_na=True means missing data
    is not counted as a failure (e.g. gross margin not reported)."""
    q = cfg
    return [
        ("years", ">=", q["min_years"], False, "历史年数"),
        ("roic_median", ">=", q["roic_median_min"], False, "ROIC中位数"),
        ("roic_years_below_floor", "<=", q["roic_max_years_below_floor"], False, "ROIC低于底线年数"),
        ("roe_median", ">=", q["roe_median_min"], False, "ROE中位数"),
        ("debt_to_equity", "<=", q["max_debt_to_equity"], True, "负债/权益(ROE非杠杆)"),
        ("gm_median", ">=", q["gross_margin_median_min"], True, "毛利率中位数"),
        ("gm_down_dev", "<=", q.get("gross_margin_downside_dev_max", 0.04), True, "毛利率下行波动"),
        ("gm_trend", ">=", q.get("gross_margin_trend_min", -0.03), True, "毛利率近期下滑"),
        ("positive_ni_ratio", ">=", q["min_positive_ni_ratio"], False, "盈利年份占比"),
        ("fcf_conversion", ">=", q["fcf_conversion_min"], False, "自由现金流/净利润"),
        ("capex_to_ni", "<=", q["capex_to_ni_max"], False, "资本开支/净利润"),
        ("debt_payback_years", "<=", q["debt_payback_years_max"], False, "债务偿还年数"),
        ("share_change_5y", "<=", q["share_change_5y_max"], True, "5年股本变化"),
    ]


def apply_checks(agg: pd.DataFrame, qcfg: dict) -> pd.DataFrame:
    agg = agg.copy()
    floor = qcfg["roic_floor"]
    agg["roic_years_below_floor"] = agg["_roic_series"].apply(
        lambda s: int(np.sum(np.nan_to_num(s, nan=-1.0) < floor)))
    agg = agg.drop(columns="_roic_series")

    fails = [[] for _ in range(len(agg))]
    for col, op, thr, allow_na, label in quality_checks(qcfg):
        v = agg[col].astype(float)
        ok = v >= thr if op == ">=" else v <= thr
        na = v.isna()
        bad = (~ok & ~na) | (na & (not allow_na))
        agg[f"ok_{col}"] = ~bad
        for i in np.flatnonzero(bad.to_numpy()):
            fails[i].append(label + ("(缺数据)" if na.iloc[i] else ""))
    agg["quality_fails"] = ["; ".join(f) for f in fails]
    agg["n_fails"] = [len(f) for f in fails]
    agg["quality_pass"] = agg["n_fails"] == 0
    return agg


YEARLY_COLS = ["revenue", "net_income", "fcf", "owner_earnings", "sbc", "capex", "roic", "roe",
               "gross_margin", "debt_to_equity", "total_debt", "cash", "diluted_shares"]


def yearly(p: pd.DataFrame, ciks, history_years: int = 10) -> pd.DataFrame:
    """Long table (cik, year, metrics...) of the same fiscal years `aggregate` used,
    for the given companies. Diluted shares are split-adjusted. Feeds the HTML report."""
    p = p[p["net_income"].notna() & p["cik"].isin(set(ciks))].sort_values(["cik", "year"])
    out = []
    for cik, g in p.groupby("cik", sort=False):
        g = g.tail(history_years)
        rows = g[["cik", "year"] + YEARLY_COLS].copy()
        sh, _ = split_adjust(g.set_index("year")["diluted_shares"])
        rows["diluted_shares"] = rows["year"].map(sh)
        out.append(rows)
    if not out:
        return pd.DataFrame(columns=["cik", "year"] + YEARLY_COLS)
    return pd.concat(out, ignore_index=True)
