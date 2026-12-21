"""Recent trend from 10-Q data: trailing-twelve-month (TTM) figures and red flags.

Annual frames only show the last 10-K, which can be up to a year old. For each
candidate we read SEC companyfacts and build TTM = latest year-to-date (10-Q)
+ prior fiscal year - prior-year year-to-date, then compare with a year earlier.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .concepts import ACQUISITIONS, DURATION, EXTRA_INSTANT, INSTANT
from .sec_client import SecClient

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
KEYS = ["revenue", "cost_of_revenue", "gross_profit", "operating_income", "net_income", "cfo",
        "capex", "capex_software", "dna", "sbc"]
CONCEPTS = {**{k: DURATION[k] for k in KEYS}, "acquisitions": ACQUISITIONS}
BS_KEYS = ["cash", "short_term_investments", "long_term_investments", "debt_total", "debt_noncurrent",
           "debt_current", "short_term_debt", "convertible_debt"]
BS_CONCEPTS = {**{k: INSTANT[k] for k in BS_KEYS}, **EXTRA_INSTANT}
CACHE_DIR = "companyfacts_v5"   # bump when the concepts change: cached files are trimmed to them
_TAGS = {(tax, tag) for d in (CONCEPTS, BS_CONCEPTS) for tags in d.values() for tax, tag, _ in tags}

DAY = pd.Timedelta(days=1)
REDFLAG_DEFAULTS = {"enabled": True, "growth_cap": 0.12, "revenue_ttm_yoy_min": 0.0, "growth_gap_max": 0.05,
                    "oe_ttm_yoy_min": -0.10, "gm_drop_max": 0.03,
                    "stale_days_max": 200, "drawdown_max": 0.60, "drawdown_fresh_days": 120}


def _trim(cf: dict) -> dict:
    """Keep only the concepts we use (full companyfacts can be several MB)."""
    out = {}
    for tax, tags in (cf.get("facts") or {}).items():
        keep = {t: v for t, v in tags.items() if (tax, t) in _TAGS}
        if keep:
            out[tax] = keep
    return {"cik": cf.get("cik"), "facts": out}


def _facts(cf: dict, key: str) -> pd.DataFrame:
    """Duration facts for one key, merged over fallback tags (earlier tag wins per period)."""
    rows = []
    for prio, (tax, tag, unit) in enumerate(CONCEPTS[key]):
        for f in (((cf.get("facts") or {}).get(tax) or {}).get(tag) or {}).get("units", {}).get(unit, []):
            if f.get("start") and f.get("end") and f.get("val") is not None:
                rows.append((prio, f["start"], f["end"], float(f["val"]), f.get("filed", "")))
    if not rows:
        return pd.DataFrame(columns=["start", "end", "val", "dur"])
    df = pd.DataFrame(rows, columns=["prio", "start", "end", "val", "filed"])
    df["start"], df["end"] = pd.to_datetime(df["start"]), pd.to_datetime(df["end"])
    # same period reported in several filings: keep preferred tag, then latest filing
    df = (df.sort_values(["prio", "filed"], ascending=[True, False])
            .drop_duplicates(["start", "end"]))
    df["dur"] = (df["end"] - df["start"]).dt.days
    return df[["start", "end", "val", "dur"]].reset_index(drop=True)


def _instants(cf: dict, key: str) -> dict:
    """Balance-sheet facts for one key: {period end: value}. Earlier tag wins, then latest filing."""
    best = {}
    for prio, (tax, tag, unit) in enumerate(BS_CONCEPTS[key]):
        for f in (((cf.get("facts") or {}).get(tax) or {}).get(tag) or {}).get("units", {}).get(unit, []):
            if f.get("end") and not f.get("start") and f.get("val") is not None:
                end, rank = pd.Timestamp(f["end"]), (-prio, f.get("filed", ""))
                if end not in best or rank > best[end][0]:
                    best[end] = (rank, float(f["val"]))
    return {e: v for e, (_, v) in best.items()}


def latest_balance(cf: dict, end, fy_end) -> dict:
    """Cash, investments and debt at the latest quarter end, for the net cash used in valuation
    (the annual frames can be almost a year old). Returns {} when there is no 10-Q after the
    last fiscal year end or it has no cash figure: the caller then keeps the annual numbers.

    Gaps are resolved conservatively: investments not reported in the 10-Q count as 0 (they may
    have been sold); long-term debt that disappears from the 10-Q keeps its year-end value."""
    inst = {k: _instants(cf, k) for k in BS_CONCEPTS}

    def at(key, when):
        if when is None:
            return np.nan
        hits = [(abs((e - when).days), v) for e, v in inst[key].items() if abs((e - when).days) <= 5]
        return min(hits)[1] if hits else np.nan
    z = lambda x: 0.0 if x != x else x

    def debt(when):
        """Same definition as fundamentals.add_derived; second value: any long-term tag reported?"""
        total, nonc, conv = (at(k, when) for k in ("debt_total", "debt_noncurrent", "convertible_debt"))
        d = total if total == total else z(nonc) + z(at("debt_current", when))
        return max(d, z(conv)) + z(at("short_term_debt", when)), any(x == x for x in (total, nonc, conv))

    def lease(when):
        t = at("lease_total", when)
        parts = [at("lease_current", when), at("lease_noncurrent", when)]
        return t if t == t else (sum(map(z, parts)) if any(p == p for p in parts) else np.nan)

    first = lambda *xs: next((x for x in xs if x == x), np.nan)
    out = {"lease_liability": first(lease(end), lease(fy_end)),
           "customer_deposits": first(at("customer_deposits", end), at("customer_deposits", fy_end))}
    cash = at("cash", end)
    if fy_end is None or (end - fy_end).days <= 15 or cash != cash:
        return out
    notes = []
    inv = 0.0
    for k in ("short_term_investments", "long_term_investments"):
        v = at(k, end)
        if v != v and z(at(k, fy_end)) > 0.05 * (cash + z(at(k, fy_end))):
            notes.append(("短期" if k.startswith("short") else "长期") + "投资最新季报未披露, 按0计")
        inv += z(v)
    d, has_lt = debt(end)
    d_fy, had_lt = debt(fy_end)
    if had_lt and not has_lt and d_fy > d:
        d = d_fy
        notes.append("债务最新季报未披露, 沿用年报")
    return {**out, "bs_end": end.date(), "liquid_latest": cash + inv, "debt_latest": d,
            "bs_note": "; ".join(notes)}


def _near(f: pd.DataFrame, end, tol_days: int) -> pd.DataFrame:
    return f[(f["end"] - end).abs() <= pd.Timedelta(days=tol_days)]


def ttm_at(f: pd.DataFrame, end) -> float:
    """TTM value for the period ending at `end` (±3 days)."""
    here = _near(f, end, 3)
    if here.empty:
        return np.nan
    annual = here[here["dur"].between(350, 380)]
    if not annual.empty:
        return float(annual["val"].iloc[0])
    ytd = here[here["dur"] < 350].sort_values("dur").tail(1)
    if ytd.empty:
        return np.nan
    y, start, d = float(ytd["val"].iloc[0]), ytd["start"].iloc[0], int(ytd["dur"].iloc[0])
    a_prev = _near(f, start - DAY, 10)
    a_prev = a_prev[a_prev["dur"].between(350, 380)]
    y_prev = _near(f, end - pd.Timedelta(days=365), 12)
    y_prev = y_prev[(y_prev["dur"] - d).abs() <= 20]
    if a_prev.empty or y_prev.empty:
        return np.nan
    a, yp = float(a_prev["val"].iloc[0]), float(y_prev["val"].iloc[0])
    # a 10-K annual fact tagged without its scale (see fundamentals.fix_scale): the prior-year
    # year-to-date must be a sensible fraction of that same year's annual figure
    if a != 0 and abs(a) * 100 < abs(yp):
        for k in (1e3, 1e6):
            if 0.15 <= yp / (a * k) <= 1.2:
                a *= k
                break
    return y + a - yp


def quarter_at(f: pd.DataFrame, end) -> float:
    """Discrete (3-month) value for the quarter ending at `end` (±3 days). Uses a reported
    3-month fact; otherwise the longest period ending there (year-to-date or annual) minus
    the year-to-date that ended one quarter earlier with the same start. That is how a
    fiscal Q4, which 10-Ks rarely report on its own, is derived."""
    here = _near(f, end, 3)
    if here.empty:
        return np.nan
    q = here[here["dur"].between(80, 100)]
    if not q.empty:
        return float(q["val"].iloc[0])
    long = here.sort_values("dur").tail(1)
    if long.empty or int(long["dur"].iloc[0]) < 150:
        return np.nan
    start = long["start"].iloc[0]
    before = _near(f, end - pd.Timedelta(days=91), 12)
    before = before[(before["start"] - start).abs() <= pd.Timedelta(days=5)]
    if before.empty:
        return np.nan
    return float(long["val"].iloc[0]) - float(before.sort_values("dur").tail(1)["val"].iloc[0])


def margin_jumps(rev: pd.DataFrame, oi: pd.DataFrame, end, threshold: float = 0.03):
    """Quarters in the TTM window whose operating margin rose more than `threshold` vs the
    same quarter a year earlier: often a one-off (settlement, asset sale, refund) worth
    checking by hand. Returns [(quarter end, margin change)]."""
    if rev.empty or oi.empty or end is None:
        return []
    ends = sorted({e for e in rev["end"].unique() if end - pd.Timedelta(days=280) <= e <= end})
    out = []
    for e in ends:
        e = pd.Timestamp(e)
        prev = _prev_end(rev, e)
        if prev is None:
            continue
        r1, o1, r0, o0 = quarter_at(rev, e), quarter_at(oi, e), quarter_at(rev, prev), quarter_at(oi, prev)
        if all(x == x for x in (r1, o1, r0, o0)) and r1 > 0 and r0 > 0:
            d = o1 / r1 - o0 / r0
            if d > threshold:
                out.append((e.date(), d))
    return out


def _latest_end(f: pd.DataFrame):
    """Most recent period end for which a TTM can be built (checks a few)."""
    for end in sorted(f["end"].unique(), reverse=True)[:4]:
        if not np.isnan(ttm_at(f, end)):
            return pd.Timestamp(end)
    return None


def _prev_end(f: pd.DataFrame, end):
    cand = _near(f, end - pd.Timedelta(days=365), 12)
    return None if cand.empty else cand["end"].iloc[0]


def _oe(ttm: dict) -> float:
    """Same owner-earnings definition as fundamentals.add_derived: SBC is deducted only when
    starting from operating cash flow (net income has already expensed it)."""
    ni, dna, capex, cfo, sbc = (ttm.get(k, np.nan) for k in ("net_income", "dna", "capex", "cfo", "sbc"))
    sw = ttm.get("capex_software", np.nan)
    capex = (abs(capex) if capex == capex else 0.0) + (abs(sw) if sw == sw else 0.0)
    sbc = abs(sbc) if sbc == sbc else 0.0
    if dna == dna and ni == ni:
        return ni + dna - min(capex, dna)
    return cfo - capex - sbc if cfo == cfo else np.nan


def company_ttm(cf: dict) -> dict:
    facts = {k: _facts(cf, k) for k in CONCEPTS}
    anchor = facts["revenue"] if not facts["revenue"].empty else facts["net_income"]
    if anchor.empty:
        return {}
    end = _latest_end(anchor)
    if end is None:
        return {}
    prev = _prev_end(anchor, end)

    def at(e):
        return {k: (ttm_at(f, e) if (e is not None and not f.empty) else np.nan) for k, f in facts.items()}
    now, before = at(end), at(prev)

    def gm(t):
        gp = t["gross_profit"]
        if gp != gp and t["cost_of_revenue"] == t["cost_of_revenue"]:
            gp = t["revenue"] - t["cost_of_revenue"]
        return gp / t["revenue"] if t["revenue"] and t["revenue"] > 0 else np.nan

    def yoy(a, b):
        return a / b - 1 if (a == a and b == b and b > 0) else np.nan

    oe_now, oe_prev = _oe(now), _oe(before)
    # same 12 months, for the cash cross-check and the notes in valuation.py
    z = lambda x: 0.0 if x != x else abs(x)
    capex = z(now["capex"]) + z(now["capex_software"])
    annual = anchor[(anchor["end"] <= end + 3 * DAY) & anchor["dur"].between(350, 380)]
    fy_end = pd.Timestamp(annual["end"].max()) if not annual.empty else None
    acq = now["acquisitions"]
    if acq != acq and fy_end is not None and not facts["acquisitions"].empty:
        acq = ttm_at(facts["acquisitions"], fy_end)   # no 10-Q figures to roll forward: last fiscal year
    # latest single quarter vs the same quarter a year earlier: reacts faster than TTM
    rev_f = facts["revenue"]
    q_now = quarter_at(rev_f, end) if not rev_f.empty else np.nan
    q_prev = quarter_at(rev_f, prev) if (prev is not None and not rev_f.empty) else np.nan
    jumps = margin_jumps(rev_f, facts["operating_income"], end)
    hint = "; ".join(f"{e:%Y-%m-%d}季度营业利润率+{d * 100:.1f}pp" for e, d in jumps)
    return {"one_off_hint": hint, "ttm_end": end.date(), "rev_ttm": now["revenue"],
            "rev_ttm_yoy": yoy(now["revenue"], before["revenue"]),
            "rev_q": q_now, "rev_q_yoy": yoy(q_now, q_prev),
            "ni_ttm": now["net_income"], "oe_ttm": oe_now, "oe_ttm_yoy": yoy(oe_now, oe_prev),
            "gm_ttm": gm(now), "gm_ttm_prev": gm(before),
            "cfo_ttm": now["cfo"], "capex_ttm": capex, "dna_ttm": now["dna"], "acquisitions_ttm": acq,
            "sbc_ttm": now["sbc"],
            **latest_balance(cf, end, fy_end)}


def ttm_metrics(client: SecClient, ciks, max_age_days: float = 7, log=print) -> pd.DataFrame:
    ciks = [int(c) for c in ciks]
    log(f"[ttm] companyfacts for {len(ciks)} companies (cached {max_age_days:g} days)")
    rows = []
    for i, cik in enumerate(ciks, 1):
        try:
            cf = client.get_json(FACTS_URL.format(cik=cik), f"{CACHE_DIR}/CIK{cik:010d}.json",
                                 max_age_days, transform=_trim)
        except Exception as e:  # noqa: BLE001  (one bad company must not stop the run)
            log(f"  CIK {cik}: {e}")
            cf = None
        rows.append({"cik": cik, **(company_ttm(cf) if cf else {})})
        if i % 25 == 0:
            log(f"  {i}/{len(ciks)}  (downloaded {client.n_fetched})")
    cols = ["cik", "one_off_hint", "ttm_end", "rev_ttm", "rev_ttm_yoy", "rev_q", "rev_q_yoy", "ni_ttm", "oe_ttm", "oe_ttm_yoy", "gm_ttm", "gm_ttm_prev",
            "cfo_ttm", "capex_ttm", "dna_ttm", "acquisitions_ttm", "sbc_ttm", "bs_end", "liquid_latest",
            "debt_latest", "bs_note", "lease_liability", "customer_deposits"]
    return pd.DataFrame(rows).reindex(columns=cols)


def data_age_days(df: pd.DataFrame, today=None) -> pd.Series:
    """Days from the end of the latest reported period (TTM end, else fiscal year end) to today.
    Foreign filers (20-F) file no 10-Q, so their 'TTM' is the last annual report: often 9-15
    months old while the business may have changed completely (ODDITY 2026)."""
    today = pd.Timestamp(today or pd.Timestamp.today().normalize())
    end = pd.to_datetime(df["ttm_end"], errors="coerce") if "ttm_end" in df else pd.Series(pd.NaT, index=df.index)
    if "fy_end" in df:
        end = end.fillna(pd.to_datetime(df["fy_end"], errors="coerce"))
    return (today - end).dt.days


def apply_red_flags(df: pd.DataFrame, rcfg: dict | None, today=None) -> pd.DataFrame:
    """Flag deteriorating recent trends; a flagged BUY-ZONE is downgraded to WATCH."""
    rc = {**REDFLAG_DEFAULTS, **(rcfg or {})}
    df = df.copy()
    df["data_age_days"] = data_age_days(df, today)
    if "year_high" in df and "price" in df:
        df["drawdown_52w"] = df["price"] / df["year_high"].where(df["year_high"] > 0) - 1
    flags = []
    for r in df.to_dict("records"):
        f = []
        # deceleration vs the business's own recent history (5y revenue CAGR, else 10y).
        # The base-case growth already includes TTM growth, so it is not the yardstick.
        ry = r.get("rev_ttm_yoy")
        g = r.get("revenue_cagr_5y")
        if g is None or g != g:
            g = r.get("revenue_cagr")
        if g == g and g is not None:
            g = min(g, rc["growth_cap"])   # 38% -> 25% is not a problem when valuation caps at 12%
        if ry == ry and ry is not None:
            if ry < rc["revenue_ttm_yoy_min"]:
                f.append(f"营收TTM下滑 {ry:+.1%}")
            elif g == g and g is not None and ry < g - rc["growth_gap_max"]:
                f.append(f"营收减速 TTM {ry:+.1%} vs 历史 {g:.1%}")
        qy = r.get("rev_q_yoy")
        if qy == qy and qy is not None and qy < rc["revenue_ttm_yoy_min"] and not (ry == ry and ry is not None and ry < rc["revenue_ttm_yoy_min"]):
            f.append(f"最新季度营收下滑 {qy:+.1%}")
        oy = r.get("oe_ttm_yoy")
        if oy == oy and oy is not None and oy < rc["oe_ttm_yoy_min"]:
            f.append(f"股东盈余TTM下滑 {oy:+.1%}")
        gt, gmed = r.get("gm_ttm"), r.get("gm_median")
        if gt == gt and gmed == gmed and gt is not None and gmed is not None and gt < gmed - rc["gm_drop_max"]:
            f.append(f"毛利率TTM {gt:.1%} 低于10年中位数 {gmed:.1%}")
        # stale numbers: the screen is valuing a business as it was, not as it is
        age = r.get("data_age_days")
        if age == age and age is not None and age > rc["stale_days_max"]:
            f.append(f"财务数据陈旧({int(age)}天{'，20-F无季报' if r.get('annual_form') in ('20-F', '40-F') else ''})")
        # a deep drawdown means the market knows something; require recent numbers to keep BUY-ZONE
        dd = r.get("drawdown_52w")
        if (dd == dd and dd is not None and dd <= -rc["drawdown_max"] and age == age and age is not None
                and age > rc["drawdown_fresh_days"] and not age > rc["stale_days_max"]):
            f.append(f"较52周高点{dd:+.0%}且最新数据已{int(age)}天")
        flags.append(f if rc["enabled"] else [])
    df["red_flags"] = ["; ".join(f) for f in flags]
    # upward margin jumps are not red flags, but a one-off may flatter TTM earnings
    if "one_off_hint" in df:
        h = df["one_off_hint"].fillna("")
        df["notes"] = [("; ".join(x for x in (n, f"可能含一次性项目({t})" if t else "") if x))
                       for n, t in zip(df["notes"].fillna(""), h)]
    df["n_red_flags"] = [len(f) for f in flags]
    down = (df["verdict"] == "BUY-ZONE") & (df["n_red_flags"] > 0)
    df.loc[down, "verdict"] = "WATCH"
    df.loc[down, "notes"] = [("; ".join(x for x in (n, "红旗降级(原BUY-ZONE)") if x))
                             for n in df.loc[down, "notes"].fillna("")]
    df["downgraded"] = down
    no_q = df["ttm_end"].isna() if "ttm_end" in df else pd.Series(True, index=df.index)
    df.loc[no_q, "red_flags"] = ["; ".join(x for x in ("无季度数据", f) if x)
                                 for f in df.loc[no_q, "red_flags"].fillna("")]
    return df

