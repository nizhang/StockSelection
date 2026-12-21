"""Offline end-to-end test with synthetic SEC frames.  Run:  py -m pytest tests -q"""
import datetime as dt
import json
import types

import numpy as np
import pandas as pd

from stocksel import valuation as V
from stocksel.screen import run

TODAY = dt.date.today()
YEARS = list(range(TODAY.year - 11, TODAY.year))  # complete fiscal years

# cik, ticker, sic, fy_end_month, op_margin, gross_margin, equity/rev, debt/NI
COMPANIES = [
    (1, "GOOD", 3674, 12, 0.28, 0.60, 0.60, 0.5),   # quality, will be priced cheap
    (2, "PRICY", 7372, 9, 0.30, 0.70, 0.60, 0.5),   # quality, priced high; Sep FYE
    (3, "LOWQ", 3711, 12, 0.05, 0.15, 1.50, 6.0),   # poor ROIC, thin margins, debt
    (4, "BANK", 6022, 12, 0.35, 0.80, 0.60, 0.5),   # financial -> excluded by SIC
    (5, "NEGEQ", 5531, 12, 0.20, 0.50, -0.30, 2.0), # negative equity + debt -> fails leverage
    (6, "ADR", 7372, 12, 0.28, 0.60, 0.60, 0.5),    # 20-F foreign filer -> flagged
]
SPLIT_AT = 7  # GOOD does a 4:1 split from this year index on (old 10-Ks not restated)


def _write(cache, tax, tag, unit, period, rows):
    p = cache / "frames" / f"{tax}_{tag}_{unit}_{period}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(p.read_text())["data"] if p.exists() else []
    p.write_text(json.dumps({"data": old + rows}))


def make_cache(cache):
    tickers = {}
    for i, (cik, tic, sic, m, opm, gm, eq_r, debt_ni) in enumerate(COMPANIES):
        tickers[str(i)] = {"cik_str": cik, "ticker": tic, "title": tic + " Inc"}
        sub = cache / "submissions" / f"CIK{cik:010d}.json"
        sub.parent.mkdir(parents=True, exist_ok=True)
        form = "20-F" if tic == "ADR" else "10-K"
        sub.write_text(json.dumps({"sic": str(sic), "sicDescription": f"SIC {sic}", "exchanges": ["Nasdaq"],
                                   "filings": {"recent": {"form": ["8-K", form, "10-Q"]}},
                                   "addresses": {"business": {"stateOrCountryDescription":
                                                 "China" if tic == "ADR" else "CA"}}}))
        for k, y in enumerate(YEARS):
            end = dt.date(y, m, 30 if m == 9 else 31)
            start = end - dt.timedelta(days=364)
            rev = 1e9 * 1.08 ** k
            op = rev * opm
            ni = op * 0.79
            dur = {
                "RevenueFromContractWithCustomerExcludingAssessedTax": rev,
                "GrossProfit": rev * gm, "OperatingIncomeLoss": op, "NetIncomeLoss": ni,
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": op,
                "IncomeTaxExpenseBenefit": op * 0.21,
                "NetCashProvidedByUsedInOperatingActivities": ni * 1.15,
                "PaymentsToAcquirePropertyPlantAndEquipment": rev * 0.03,
                "DepreciationDepletionAndAmortization": rev * 0.03,
                "PaymentsForRepurchaseOfCommonStock": ni * 0.3,
            }
            base = {"cik": cik, "entityName": tic + " Inc", "start": str(start), "end": str(end)}
            for tag, val in dur.items():
                _write(cache, "us-gaap", tag, "USD", f"CY{y}", [{**base, "val": val}])
            _write(cache, "us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares",
                   f"CY{y}", [{**base, "val": 1e8 * 0.99 ** k * (4 if tic == "GOOD" and k >= SPLIT_AT else 1)}])
            q = (m - 1) // 3 + 1
            inst = {"StockholdersEquity": rev * eq_r, "LongTermDebt": ni * debt_ni,
                    "CashAndCashEquivalentsAtCarryingValue": rev * 0.2}
            for tag, val in inst.items():
                _write(cache, "us-gaap", tag, "USD", f"CY{y}Q{q}I",
                       [{"cik": cik, "entityName": tic + " Inc", "end": str(end), "val": val}])
    (cache / "company_tickers.json").write_text(json.dumps(tickers))
    # companyfacts (10-Q data): GOOD gets annual + a Q3 year-to-date, the others none
    for cik, tic, *_ in COMPANIES:
        from stocksel.quarterly import CACHE_DIR
        p = cache / CACHE_DIR / f"CIK{cik:010d}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(companyfacts(YEARS, 1e9, 0.08) if tic == "GOOD" else None))


def companyfacts(years, rev0, g, last_ytd_growth=None, fye=(12, 31)):
    """Minimal SEC companyfacts: annual revenue/NI for `years`, plus Q3 year-to-date
    facts for the last full year and the year after it (the 'current' 10-Q)."""
    def fact(start, end, val):
        return {"start": str(start), "end": str(end), "val": val, "filed": str(end), "form": "10-Q"}
    rev, ni = [], []
    for k, y in enumerate(years):
        end = dt.date(y, *fye)
        start = dt.date(y - 1, *fye) + dt.timedelta(days=1)
        r = rev0 * (1 + g) ** k
        rev.append(fact(start, end, r)); ni.append(fact(start, end, r * 0.2))
    # Q3 year-to-date (9 months) for every year, plus the current year's 10-Q
    nxt = rev0 * (1 + g) ** (len(years) - 1) * (1 + (g if last_ytd_growth is None else last_ytd_growth))
    for k, y in enumerate(years + [years[-1] + 1]):
        r_year = nxt if k == len(years) else rev0 * (1 + g) ** k
        start = dt.date(y - 1, *fye) + dt.timedelta(days=1)
        end = start + dt.timedelta(days=272)
        rev.append(fact(start, end, r_year * 0.75)); ni.append(fact(start, end, r_year * 0.75 * 0.2))
    usd = lambda xs: {"units": {"USD": xs}}
    return {"cik": 0, "facts": {"us-gaap": {"Revenues": usd(rev), "NetIncomeLoss": usd(ni)}}}


def test_end_to_end(tmp_path):
    cache = tmp_path / "cache"
    make_cache(cache)
    prices = tmp_path / "prices.csv"
    pd.DataFrame({"ticker": ["GOOD", "PRICY", "LOWQ", "BANK", "NEGEQ", "ADR"],
                  "market_cap": [2.0e9, 40e9, 1e9, 2e9, 2e9, 2e9]}).to_csv(prices, index=False)

    import tomllib
    from pathlib import Path
    root = Path(__file__).parents[1]                # a fresh clone has no config.toml (git-ignored)
    cfg_path = next(p for p in (root / "config.toml", root / "config.example.toml") if p.exists())
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["sec"]["cache_dir"] = str(cache)
    args = types.SimpleNamespace(offline=True, tickers=None, no_market=True, analysts=False,
                                 prices=str(prices), out=str(tmp_path / "out"))
    out = run(cfg, args, log=lambda *a: None)

    q = pd.read_csv(out / "quality_all.csv").set_index("ticker")
    assert q.loc["GOOD", "quality_pass"] and q.loc["PRICY", "quality_pass"]
    assert not q.loc["LOWQ", "quality_pass"]
    # split: 4:1 split must not look like dilution (real change ~ 0.99^5 - 1 = -4.9%)
    assert abs(q.loc["GOOD", "share_change_5y"] - (0.99 ** 5 - 1)) < 1e-6
    assert q.loc["GOOD", "share_splits_adjusted"] == 1
    # negative equity with debt fails leverage check
    assert not q.loc["NEGEQ", "ok_debt_to_equity"]
    assert abs(q.loc["GOOD", "roic_median"] - 0.28 * 0.79 / (0.6 + 0.28 * 0.79 * 0.5 - 0.2)) < 0.01

    c = pd.read_csv(out / "candidates.csv").set_index("ticker")
    assert "BANK" not in c.index and "LOWQ" not in c.index
    assert c.loc["GOOD", "verdict"] == "BUY-ZONE"
    assert abs(c.loc["GOOD", "rev_ttm_yoy"] - 0.08) < 1e-9 and c.loc["GOOD", "n_red_flags"] == 0
    assert c.loc["PRICY", "red_flags"].startswith("无季度数据")
    assert "财务数据陈旧" in c.loc["PRICY", "red_flags"]           # last 10-K is >200 days old
    assert c.loc["PRICY", "verdict"] == "EXPENSIVE"
    assert "外国公司(20-F, China)" in c.loc["ADR", "notes"]
    assert "股数已按拆股调整" in c.loc["GOOD", "notes"]
    assert (out / "summary.md").read_text(encoding="utf-8").count("GOOD") >= 1

    # history.csv: per-year data for candidates, split-adjusted shares
    h = pd.read_csv(out / "history.csv")
    good = c.loc["GOOD", "cik"]
    hg = h[h["cik"] == good].sort_values("year")
    assert len(hg) == 10 and set(h["cik"]) <= set(c["cik"])
    assert abs(hg["diluted_shares"].iloc[-1] / hg["diluted_shares"].iloc[0] - 0.99 ** 9) < 1e-6

    # report.html: embedded JSON parses and holds candidates + history
    html = (out / "report.html").read_text(encoding="utf-8")
    assert "cdn.plot.ly" in html
    data = json.loads(html.split("const D = ", 1)[1].split(";\n", 1)[0])
    assert {r["ticker"] for r in data["candidates"]} == set(c.index)
    assert len(data["history"][str(good)]) == 10
    assert data["meta"]["universe"] == len(q)

    # --report-only on an older folder without history.csv / meta.json still works
    (out / "history.csv").unlink()
    (out / "meta.json").unlink()
    from stocksel.report import build_report
    build_report(out, cfg, log=lambda *a: None)
    data = json.loads((out / "report.html").read_text(encoding="utf-8").split("const D = ", 1)[1].split(";\n", 1)[0])
    assert data["history"] == {} and data["meta"]["universe"] == len(q)


def test_split_adjust_units():
    from stocksel.fundamentals import split_adjust
    s = pd.Series([100e3, 101e3, 102e6, 103e6], index=[1, 2, 3, 4])  # thousands -> units
    adj, n = split_adjust(s)
    assert n == 1 and abs(adj.iloc[0] / adj.iloc[-1] - 100 / 103 * 1.02 / 1.01 * 1.01 / 1.02) < 0.02


def test_reverse_dcf_roundtrip():
    pv = V.pv_constant_growth(100, 0.07, 0.10, 0.025)
    assert abs(V.implied_growth(pv, 100, 0.10, 0.025) - 0.07) < 1e-6


def test_gross_margin_downside_only():
    from stocksel.fundamentals import _gm_downside
    # NVDA-like: rising margins with one sharp dip -> should pass (<= 4pp, trend >= -3pp)
    nvda = _gm_downside(pd.Series([.568, .588, .599, .612, .620, .623, .649, .569, .727, .750, .710]))
    assert nvda["gm_down_dev"] <= 0.04 and nvda["gm_trend"] >= -0.03
    # slow eroder: -1.5pp every year -> small downside dev, but trend check fails
    erode = _gm_downside(pd.Series([.50 - .015 * i for i in range(10)]))
    assert erode["gm_down_dev"] <= 0.04 and erode["gm_trend"] < -0.03
    # choppy cyclical -> downside dev fails
    choppy = _gm_downside(pd.Series([.40, .30, .42, .28, .41, .30, .40, .29, .41, .40]))
    assert choppy["gm_down_dev"] > 0.04
    print(nvda, erode, choppy)


VCFG = {"discount_rate": 0.10, "terminal_growth": 0.025, "growth_cap": 0.12, "dcf_years": 10,
        "margin_of_safety": 0.30, "min_earnings_yield_spread": 0.0, "growth_floor": -0.10,
        "scenario_growth_spread": 0.03, "scenario_rate_spread": 0.01,
        "bear_max_price_to_value": 1.0, "peak_margin_ratio": 1.25}


def _co(g, m_med, m3, rev=1e9):
    return {"ticker": "X", "revenue": rev, "revenue_cagr": g, "revenue_cagr_5y": g, "oe_cagr": g,
            "oe_3y_avg": m3 * rev, "oe_margin_median": m_med, "oe_margin_3y": m3,
            "cash": 0.0, "total_debt": 0.0, "roic_median": 0.3}


def _iv(oe, g):
    return V.intrinsic_value_fade(oe, g, 0.10, V.terminal_for(g, 0.025), 10)


def test_scenarios_and_normalisation():
    co = _co(0.05, 0.10, 0.10)
    d = V.value(pd.DataFrame([{**co, "market_cap": 0.5 * _iv(1e8, 0.05)}]), VCFG, 0.04).iloc[0]
    assert d["intrinsic_value_bear"] < d["intrinsic_value"] < d["intrinsic_value_bull"]
    assert d["verdict"] == "BUY-ZONE" and abs(d["price_to_value"] - 0.5) < 1e-9


def test_cyclical_peak():
    # margin 20% now vs 10% over the cycle: cheap on peak earnings, not on normalised
    co = _co(0.05, 0.10, 0.20)
    d = V.value(pd.DataFrame([{**co, "market_cap": 0.6 * _iv(2e8, 0.05)}]), VCFG, 0.04).iloc[0]
    assert d["oe_base"] == 1e8 and d["price_to_value"] > 0.7
    assert d["verdict"] == "CYCLICAL-PEAK?" and "利润率处于10年高位" in d["notes"]


def test_shrinking_business_is_not_floored():
    co = _co(-0.05, 0.10, 0.10)
    d = V.value(pd.DataFrame([{**co, "market_cap": 0.3 * _iv(1e8, -0.05)}]), VCFG, 0.04).iloc[0]
    assert abs(d["growth_assumed"] + 0.05) < 1e-12 and V.terminal_for(-0.05, 0.025) == 0
    assert d["verdict"] == "VALUE-TRAP?" and "历史在萎缩" in d["notes"]


def test_cheap_but_fragile_is_watch():
    co = _co(0.05, 0.10, 0.10)
    cfg = {**VCFG, "bear_max_price_to_value": 0.7}
    d = V.value(pd.DataFrame([{**co, "market_cap": 0.69 * _iv(1e8, 0.05)}]), cfg, 0.04).iloc[0]
    assert d["price_to_value_bear"] > 0.7
    assert d["verdict"] == "WATCH" and "悲观情形不便宜" in d["notes"]


def test_ttm_from_ytd():
    from stocksel import quarterly as Qm
    # 53-week fiscal year ending ~Feb 1 (retail calendar) still matches within tolerances
    cf = companyfacts(list(range(2016, 2026)), 1e9, 0.10, last_ytd_growth=0.02, fye=(2, 1))
    t = Qm.company_ttm(cf)
    r24 = 1e9 * 1.1 ** 9
    # TTM = YTD(now) + FY(prev) - YTD(prev) = 0.75*1.02*r + r - 0.75*r
    assert abs(t["rev_ttm"] - (0.75 * r24 * 1.02 + 0.25 * r24)) < 1
    # a year earlier: 0.75*r + 0.25*r/1.1  ->  growth slowed from 10% to ~4%
    assert abs(t["rev_ttm_yoy"] - ((0.75 * 1.02 + 0.25) / (0.75 + 0.25 / 1.1) - 1)) < 1e-9
    assert t["rev_ttm_yoy"] < 0.05
    assert t["oe_ttm"] != t["oe_ttm"]  # no D&A and no CFO -> owner earnings unknown, as in the annual data


def test_red_flags_downgrade():
    from stocksel import quarterly as Qm
    df = pd.DataFrame([
        {"verdict": "BUY-ZONE", "notes": "", "revenue_cagr_5y": 0.12, "rev_ttm_yoy": 0.048,
         "oe_ttm_yoy": -0.13, "gm_ttm": 0.55, "gm_median": 0.56, "ttm_end": "2026-10-31"},   # LULU-like
        {"verdict": "BUY-ZONE", "notes": "", "revenue_cagr_5y": 0.05, "rev_ttm_yoy": 0.06,
         "oe_ttm_yoy": 0.05, "gm_ttm": 0.40, "gm_median": 0.41, "ttm_end": "2026-10-31"},   # healthy
        {"verdict": "EXPENSIVE", "notes": "", "revenue_cagr_5y": 0.05, "rev_ttm_yoy": -0.05,
         "oe_ttm_yoy": 0.0, "gm_ttm": 0.30, "gm_median": 0.40, "ttm_end": "2026-10-31"}])
    d = Qm.apply_red_flags(df, {})
    assert list(d["verdict"]) == ["WATCH", "BUY-ZONE", "EXPENSIVE"]
    assert "营收减速" in d.loc[0, "red_flags"] and "股东盈余TTM下滑" in d.loc[0, "red_flags"]
    assert "红旗降级" in d.loc[0, "notes"] and d.loc[1, "n_red_flags"] == 0
    assert "营收TTM下滑" in d.loc[2, "red_flags"] and "毛利率TTM" in d.loc[2, "red_flags"]
    # fast grower slowing from 38% to 25%: above the 12% growth cap, so no deceleration flag
    fast = Qm.apply_red_flags(pd.DataFrame([{"verdict": "BUY-ZONE", "notes": "", "revenue_cagr_5y": 0.38,
                                              "rev_ttm_yoy": 0.25, "ttm_end": "2026-10-31"}]), {})
    assert fast.loc[0, "verdict"] == "BUY-ZONE" and fast.loc[0, "n_red_flags"] == 0


def test_price_levels_and_expected_return():
    co = _co(0.05, 0.10, 0.10)                    # OE 1e8, 5% growth, no net cash
    fair = _iv(1e8, 0.05)                         # value at the 10% discount rate
    rows = []
    for mult in (0.5, 0.9, 3.0):                  # cheap / near fair / very expensive
        rows.append({**co, "market_cap": fair * mult, "price": fair * mult / 1e8})  # 1e8 shares
    d = V.price_levels(V.value(pd.DataFrame(rows), VCFG, 0.05), VCFG, 0.05)
    r = d.iloc[0]
    # ladder is ordered and fair value equals the 10%-rate DCF per share
    assert r["price_buy"] < r["price_fair"] < r["price_trim1"] < r["price_trim2"] < r["price_exit"]
    assert abs(r["price_fair"] - fair / 1e8) < 1e-6 and abs(r["price_buy"] - 0.7 * fair / 1e8) < 1e-6
    assert abs(r["exit_return"] - 0.06) < 1e-12 and abs(r["trim_return"] - 0.075) < 1e-12
    # expected return: price at fair value <-> 10%; cheaper -> higher, dearer -> lower
    at_fair = V.implied_return(fair, 1e8, 0.05, 0.025)
    assert abs(at_fair - 0.10) < 1e-6
    er = d["expected_return"]
    assert er.iloc[0] > er.iloc[1] > 0.10 > er.iloc[2]
    assert list(d["price_zone"]) == ["≤买入价", "买入–合理", d["price_zone"].iloc[2]]
    assert d["price_zone"].iloc[2] in ("减仓②", "≥清仓价")
    # 3x fair value: downside to bear far exceeds upside to bull
    assert d["reward_risk"].iloc[2] < 0.5 and d["verdict"].iloc[2] == "EXPENSIVE"
    assert "风险回报不利" not in d["notes"].iloc[2]   # not noted where it is the norm
    w = V.price_levels(V.value(pd.DataFrame(rows[2:]), VCFG, 0.05).assign(verdict="WATCH"), VCFG, 0.05)
    assert "风险回报不利" in w["notes"].iloc[0]
    assert d["reward_risk"].iloc[0] > 1 and "风险回报不利" not in d["notes"].iloc[0]


def test_expected_return_net_cash_above_market_cap():
    assert V.implied_return(-1.0, 1e8, 0.05, 0.025) == 0.60
    assert V.implied_return(1e9, -1.0, 0.05, 0.025) != V.implied_return(1e9, -1.0, 0.05, 0.025)  # NaN


def test_owner_earnings_sbc_not_double_counted_and_liquid_cash():
    from stocksel.fundamentals import add_derived
    from stocksel.concepts import DURATION, INSTANT
    row = {k: np.nan for k in list(DURATION) + list(INSTANT)}
    row.update(revenue=1000.0, net_income=100.0, dna=30.0, capex=50.0, cfo=140.0, sbc=20.0,
               cash=40.0, short_term_investments=60.0, equity=500.0)
    p = add_derived(pd.DataFrame([row]))
    assert p["owner_earnings"].iloc[0] == 100 + 30 - 30          # NI (already after SBC) + D&A - min(capex, D&A)
    p1 = add_derived(pd.DataFrame([{**row, "dna": np.nan}]))
    assert p1["owner_earnings"].iloc[0] == 140 - 50 - 20          # cash-flow fallback adds SBC back: deduct it
    assert p["liquid"].iloc[0] == 100 and p["cash"].iloc[0] == 40  # ROIC still uses plain cash
    # no SBC reported -> same result
    p2 = add_derived(pd.DataFrame([{**row, "sbc": np.nan}]))
    assert p2["owner_earnings"].iloc[0] == 100


def test_net_cash_uses_liquid_and_ttm_growth_caps_base():
    co = _co(0.12, 0.10, 0.10)
    d = V.value(pd.DataFrame([{**co, "market_cap": 1e9, "liquid": 3e8, "cash": 1e8, "total_debt": 1e8}]), VCFG, 0.04)
    assert abs(V.net_cash(d)[0] - 2e8) < 1
    # LULU-like: 12% history but TTM revenue +1.7% -> base growth follows the TTM
    d = V.value(pd.DataFrame([{**co, "rev_ttm_yoy": 0.017, "market_cap": 1e9}]), VCFG, 0.04).iloc[0]
    assert abs(d["growth_assumed"] - 0.017) < 1e-12
    assert d["growth_bull"] > d["growth_assumed"]                 # bull still sees the 12% history


def test_ttm_owner_earnings_sbc():
    from stocksel import quarterly as Qm
    assert Qm._oe({"net_income": 100, "dna": 30, "capex": -50, "cfo": 140, "sbc": 20}) == 100
    assert Qm._oe({"net_income": np.nan, "dna": np.nan, "capex": 50, "cfo": 140, "sbc": 20}) == 70


def test_net_income_scale_fix():
    from stocksel.fundamentals import fix_scale
    # ANET-like: 841 (millions, unscaled) vs pretax-tax 845M; LOPE-like: 260,344 (thousands)
    ni = pd.Series([841.0, 260344.0, 5e8, -2e6, 3e8])
    ref = pd.Series([8.45e8, 2.58e8, 5.1e8, 4e8, np.nan])
    fixed, mask = fix_scale(ni, ref)
    assert fixed.tolist()[:2] == [841e6, 260344e3] and mask.tolist() == [True, True, False, False, False]
    assert fixed.iloc[3] == -2e6  # a real small loss next to a big pretax figure is not "fixed" (no factor fits)


def test_ttm_with_unscaled_annual_fact():
    from stocksel import quarterly as Qm
    cf = companyfacts(list(range(2016, 2026)), 1e9, 0.10)
    # break the last annual revenue fact: drop its scale (like ANET's 10-K net income)
    rev = cf["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    last_annual = [f for f in rev if f["end"].startswith("2025-12")][0]
    good = Qm.company_ttm(companyfacts(list(range(2016, 2026)), 1e9, 0.10))["rev_ttm"]
    last_annual["val"] = last_annual["val"] / 1e6
    assert abs(Qm.company_ttm(cf)["rev_ttm"] - good) < 1


def test_latest_quarter_growth_and_q4_derivation():
    from stocksel import quarterly as Qm
    # annual 2024: 1000 (Q1-Q3 YTD 700); annual 2025: 1100 (YTD 800) -> Q4 = 300 vs 300 = 0%
    # 2026: Q1 3-month 260 vs 2025 Q1 3-month 200 -> +30%
    def F(s, e, v):
        return pd.DataFrame([{"start": pd.Timestamp(s), "end": pd.Timestamp(e), "val": v}])
    f = pd.concat([F("2024-01-01", "2024-12-31", 1000), F("2024-01-01", "2024-09-30", 700),
                   F("2025-01-01", "2025-12-31", 1100), F("2025-01-01", "2025-09-30", 800),
                   F("2025-01-01", "2025-03-31", 200), F("2026-01-01", "2026-03-31", 260)])
    f["dur"] = (f["end"] - f["start"]).dt.days
    assert Qm.quarter_at(f, pd.Timestamp("2025-12-31")) == 300
    assert Qm.quarter_at(f, pd.Timestamp("2024-12-31")) == 300
    assert Qm.quarter_at(f, pd.Timestamp("2026-03-31")) == 260
    # the latest quarter joins the growth candidates and gets its own red flag
    co = _co(0.12, 0.10, 0.10)
    d = V.value(pd.DataFrame([{**co, "rev_ttm_yoy": 0.017, "rev_q_yoy": -0.04, "market_cap": 1e9}]), VCFG, 0.04).iloc[0]
    assert abs(d["growth_assumed"] + 0.04) < 1e-12
    r = Qm.apply_red_flags(pd.DataFrame([{"verdict": "BUY-ZONE", "notes": "", "revenue_cagr_5y": 0.03,
                                          "rev_ttm_yoy": 0.017, "rev_q_yoy": -0.04, "ttm_end": "2026-08-02"}]), {})
    assert "最新季度营收下滑 -4.0%" in r.loc[0, "red_flags"] and r.loc[0, "verdict"] == "WATCH"


def test_earnings_date_parsing_and_warning():
    import datetime as dtm
    from stocksel import market as M
    today = dtm.date(2026, 12, 7)
    assert M.next_earnings_date({"Earnings Date": [dtm.date(2026, 12, 8)]}, today) == dtm.date(2026, 12, 8)
    assert M.next_earnings_date({"Earnings Date": [dtm.date(2026, 9, 3)]}, today) is None  # past only
    assert M.next_earnings_date({}, today) is None and M.next_earnings_date(None, today) is None
    df = pd.DataFrame({"notes": ["", "x"], "next_earnings": ["2026-12-08", "2027-03-17"]})
    out = M.earnings_soon(df, 7, today)
    assert list(out["days_to_earnings"]) == [1, 100]
    assert out.loc[0, "notes"] == "财报临近(12/08)" and out.loc[1, "notes"] == "x"


def test_missing_sbc_is_estimated_from_dilution():
    co = {**_co(0.03, 0.16, 0.16, rev=1.3e9), "sbc_3y_avg": np.nan, "share_change_5y": 0.0344,
          "market_cap": 2.046e9}                                   # BKE-like
    d = V.value(pd.DataFrame([co]), VCFG, 0.05).iloc[0]
    est = ((1.0344) ** 0.2 - 1) * 2.046e9
    assert d["sbc_estimated"] and abs(d["sbc_3y_avg"] - est) < 1
    # net income basis: equity pay is already expensed, so the estimate is only a note
    assert abs(d["oe_3y_avg"] - 0.16 * 1.3e9) < 1 and "已含于净利润" in d["notes"]
    f = V.value(pd.DataFrame([{**co, "oe_from_fcf": 1.0}]), VCFG, 0.05).iloc[0]
    assert abs(f["oe_3y_avg"] - (0.16 * 1.3e9 - est)) < 1 and "已从现金流口径扣除" in f["notes"]
    # reported SBC is left alone; shrinking share count -> no estimate
    d2 = V.value(pd.DataFrame([{**co, "sbc_3y_avg": 5e6}, {**co, "share_change_5y": -0.05}]), VCFG, 0.05)
    assert not d2["sbc_estimated"].any() and d2["sbc_3y_avg"].iloc[0] == 5e6


def test_shareholder_yield():
    d = V.shareholder_yield(pd.DataFrame([{"market_cap": 2e9, "dividends_last": 2.2e8, "buybacks_last": 0.0},
                                          {"market_cap": 5e10, "dividends_last": 0.0, "buybacks_last": 6e9}]))
    assert abs(d["dividend_yield"].iloc[0] - 0.11) < 1e-12 and abs(d["shareholder_yield"].iloc[1] - 0.12) < 1e-12


def test_one_off_margin_jump_hint():
    from stocksel import quarterly as Qm
    def F(rows):
        f = pd.DataFrame([{"start": pd.Timestamp(a), "end": pd.Timestamp(b), "val": v} for a, b, v in rows])
        f["dur"] = (f["end"] - f["start"]).dt.days
        return f
    # Q1 margin 16% -> 20.6% (settlement); Q2 unchanged
    rev = F([("2025-02-02", "2025-05-03", 272), ("2026-02-01", "2026-05-02", 289),
             ("2025-05-04", "2025-08-02", 306), ("2026-05-03", "2026-08-01", 320)])
    oi = F([("2025-02-02", "2025-05-03", 43.5), ("2026-02-01", "2026-05-02", 59.5),
            ("2025-05-04", "2025-08-02", 55), ("2026-05-03", "2026-08-01", 57.6)])
    j = Qm.margin_jumps(rev, oi, pd.Timestamp("2026-08-01"))
    assert len(j) == 1 and str(j[0][0]) == "2026-05-02" and abs(j[0][1] - (59.5 / 289 - 43.5 / 272)) < 1e-12
    d = Qm.apply_red_flags(pd.DataFrame([{"verdict": "BUY-ZONE", "notes": "", "ttm_end": "2026-08-01",
                                          "one_off_hint": "2026-05-02季度营业利润率+4.6pp"}]), {})
    assert "可能含一次性项目" in d.loc[0, "notes"] and d.loc[0, "verdict"] == "BUY-ZONE"


def test_convertible_debt_long_term_investments_and_software_capex():
    """ODDITY FY2025: $550M exchangeable notes outside LongTermDebt, $362M long-term marketable
    securities, $11.5M capitalised software next to $3.9M PP&E capex."""
    from stocksel.fundamentals import add_derived
    from stocksel.concepts import DURATION, INSTANT
    row = {k: np.nan for k in list(DURATION) + list(INSTANT)}
    row.update(revenue=809.8, net_income=110.7, cfo=87.6, capex=3.9, capex_software=11.5,
               cash=402.2, short_term_investments=11.2, long_term_investments=362.6,
               convertible_debt=550.0, equity=396.5)
    p = add_derived(pd.DataFrame([row])).iloc[0]
    assert abs(p["capex"] - 15.4) < 1e-9 and abs(p["fcf"] - 72.2) < 1e-9
    assert p["total_debt"] == 550.0
    assert abs(p["liquid"] - 776.0) < 1e-9 and p["cash"] == 402.2
    # notes also inside LongTermDebt: not double counted
    both = add_derived(pd.DataFrame([{**row, "debt_total": 600.0}])).iloc[0]
    assert both["total_debt"] == 600.0
    # no software tag -> unchanged PP&E capex; no capex at all stays missing
    assert add_derived(pd.DataFrame([{**row, "capex_software": np.nan}]))["capex"].iloc[0] == 3.9
    assert np.isnan(add_derived(pd.DataFrame([{**row, "capex": np.nan, "capex_software": np.nan}]))["capex"].iloc[0])


def test_ttm_owner_earnings_include_software_capex():
    from stocksel import quarterly as Qm
    assert Qm._oe({"net_income": np.nan, "dna": np.nan, "capex": 4, "capex_software": 11, "cfo": 88, "sbc": 34}) == 39


def test_stale_data_and_drawdown_flags():
    from stocksel import quarterly as Qm
    today = dt.date(2026, 12, 12)
    base = {"verdict": "BUY-ZONE", "notes": "", "revenue_cagr_5y": 0.10, "rev_ttm_yoy": 0.10,
            "oe_ttm_yoy": 0.0, "gm_ttm": 0.7, "gm_median": 0.7, "price": 12.0}
    df = pd.DataFrame([
        {**base, "ttm_end": "2025-12-31", "annual_form": "20-F", "year_high": 45.2},  # ODD: stale 20-F
        {**base, "ttm_end": "2026-07-31", "year_high": 45.2},  # 134 days old, -73%: needs fresher data
        {**base, "ttm_end": "2026-09-30", "year_high": 45.2},  # -73% but fresh numbers: keep
        {**base, "ttm_end": "2026-07-31", "year_high": 15.0},  # 134 days old, -20%: fine
    ])
    d = Qm.apply_red_flags(df, {}, today=today)
    assert list(d["verdict"]) == ["WATCH", "WATCH", "BUY-ZONE", "BUY-ZONE"]
    assert "财务数据陈旧(346天，20-F无季报)" in d.loc[0, "red_flags"]
    assert "较52周高点" not in d.loc[0, "red_flags"]           # one reason is enough
    assert "较52周高点-73%" in d.loc[1, "red_flags"]
    assert d.loc[0, "data_age_days"] == 346 and abs(d.loc[2, "drawdown_52w"] + 0.7345) < 1e-3
    # no quarterly data: age falls back to the fiscal year end
    nq = Qm.apply_red_flags(pd.DataFrame([{**base, "ttm_end": None, "fy_end": "2025-12-31"}]), {}, today=today)
    assert nq.loc[0, "red_flags"] == "无季度数据; 财务数据陈旧(346天)" and nq.loc[0, "verdict"] == "WATCH"


def _filing_html(kind="10-K"):
    n, title, end = ("1", "Business", "1A") if kind == "10-K" else ("4", "Information on the Company", "5")
    body = "".join(f"<p>We sell widgets &amp; service plans, paragraph {i}.</p>" for i in range(80))
    return (f"<html><head><title>x</title></head><body><ix:header><p>Item {n}. {title}</p>HIDDEN</ix:header>"
            f"<table><tr><td>Item {n}.</td><td>{title}</td><td>4</td></tr><tr><td>Item {end}.</td><td>Other</td><td>9</td></tr></table>"
            f"<div><span>Item {n}.</span> <span>{title}</span></div>{body}"
            "<p>As described in Item 1A below, results vary.</p><p>LAST BUSINESS LINE</p>"
            f"<p>ITEM {end}. Risk Factors</p>" + "<p>Demand may fall.</p>" * 150 + "<p>Item 2. Properties</p>"
            "<p>Net sales by product category:</p><table><tr><td>Widgets</td><td>70</td><td>%</td></tr></table></body></html>")


def test_profile_extracts_annual_report_sections():
    from stocksel import profile as P
    s = P.extract(_filing_html(), "10-K")
    assert s["business"].startswith("Item 1. Business") and "paragraph 79" in s["business"]
    assert "LAST BUSINESS LINE" in s["business"] and "Demand" not in s["business"]
    assert "widgets & service" in s["business"] and "HIDDEN" not in s["business"]
    assert s["risks"].startswith("ITEM 1A") and "Properties" not in s["risks"]
    assert "Widgets | 70 | %" in s["revenue"]
    f = P.extract(_filing_html("20-F"), "20-F")
    assert "paragraph 79" in f["business"] and "Demand" not in f["business"]
    assert P.extract("<p>Item 1. Business</p><p>short</p><p>Item 1A. Risk</p>", "10-K")["business"] == ""


def test_profile_fetch_and_report_payload(tmp_path, monkeypatch):
    from stocksel import profile as P
    from stocksel.sec_client import SecClient
    client = SecClient("Test t@test.org", tmp_path / "cache")
    calls = []

    def sub(acc):
        return {"filings": {"recent": {"form": ["10-Q", "10-K/A", "10-K"], "accessionNumber": ["1-1", "1-2", acc],
                                       "reportDate": ["", "", "2026-01-31"], "primaryDocument": ["q.htm", "a.htm", "k.htm"]}}}
    monkeypatch.setattr(client, "get_json", lambda url, *a, **k: sub("0001-26-000003"))
    monkeypatch.setattr(client, "_fetch", lambda url, parse=None: calls.append(url) or _filing_html().encode())
    monkeypatch.setattr(P, "yf_summary", lambda t, *a: None if t == "CCC" else f"{t} makes things.")
    cand = pd.DataFrame({"cik": [1, 2, 3], "ticker": ["AAA", "BBB", "CCC"], "name": ["A", "B", "C"],
                         "verdict": ["WATCH", "EXPENSIVE", "EXPENSIVE"]})
    for _ in range(2):   # second run is served from the cache
        P.fetch(client, tmp_path, cand, None, extra_tickers=["ccc"], log=lambda *a: None)
    assert calls == [f"https://www.sec.gov/Archives/edgar/data/{c}/000126000003/k.htm" for c in (1, 3)]

    zh = tmp_path / "zh"
    zh.mkdir()
    (zh / "AAA.json").write_text(json.dumps({"cik": 1, "accession": "old", "one_liner": "做零件"}), encoding="utf-8")
    (zh / "bad.json").write_text("{", encoding="utf-8")
    logs = []
    p = P.for_report(tmp_path, cand["cik"], {"dir": str(zh)}, logs.append)
    assert p["1"]["zh"]["one_liner"] == "做零件" and p["1"]["stale"] and p["1"]["en"] is None
    assert p["2"]["zh"] is None and p["2"]["en"] == "BBB makes things." and not p["2"]["stale"]
    assert p["3"]["en"] is None and p["3"]["filing"]["form"] == "10-K"
    assert len(logs) == 1 and "bad.json" in logs[0]


def _bs(**tags):
    """companyfacts balance sheet: tag -> {end: value}"""
    return {"facts": {"us-gaap": {t: {"units": {"USD": [
        {"end": e, "val": v, "filed": e} for e, v in vals.items()]}} for t, vals in tags.items()}}}


def test_latest_balance():
    from stocksel import quarterly as Qm
    fy, q = pd.Timestamp("2026-04-25"), pd.Timestamp("2026-10-24")
    F0, Q0 = "2026-04-25", "2026-10-24"
    cf = _bs(CashAndCashEquivalentsAtCarryingValue={F0: 303.0, Q0: 247.0},
             AvailableForSaleSecuritiesDebtSecuritiesCurrent={F0: 5.0, Q0: 4.0},
             OperatingLeaseLiabilityCurrent={Q0: 91.0}, OperatingLeaseLiabilityNoncurrent={Q0: 448.0},
             ContractWithCustomerLiabilityCurrent={Q0: 85.0})
    b = Qm.latest_balance(cf, q, fy)
    assert (b["liquid_latest"], b["debt_latest"], b["bs_note"]) == (251.0, 0.0, "")
    assert str(b["bs_end"]) == Q0 and b["lease_liability"] == 539.0 and b["customer_deposits"] == 85.0
    # no 10-Q after the annual report, or no cash in it -> caller keeps the annual numbers
    assert "liquid_latest" not in Qm.latest_balance(cf, fy, fy)
    assert "liquid_latest" not in Qm.latest_balance(_bs(CashAndCashEquivalentsAtCarryingValue={F0: 1.0}), q, fy)
    # current + noncurrent debt; convertible notes via max(); short-term borrowings on top
    cash = {F0: 100.0, Q0: 100.0}
    b = Qm.latest_balance(_bs(CashAndCashEquivalentsAtCarryingValue=cash, LongTermDebtNoncurrent={Q0: 60.0},
                              LongTermDebtCurrent={Q0: 10.0}, ConvertibleNotesPayable={Q0: 90.0},
                              ShortTermBorrowings={Q0: 5.0}), q, fy)
    assert b["debt_latest"] == 95.0
    # gaps: long-term debt missing from the 10-Q keeps the annual figure, investments count as 0
    b = Qm.latest_balance(_bs(CashAndCashEquivalentsAtCarryingValue=cash, LongTermDebt={F0: 80.0},
                              LongTermDebtCurrent={Q0: 10.0}, ShortTermInvestments={F0: 50.0}), q, fy)
    assert b["debt_latest"] == 80.0 and b["liquid_latest"] == 100.0
    assert "沿用年报" in b["bs_note"] and "短期投资" in b["bs_note"]


def test_instants_prefer_first_tag_then_latest_filing():
    from stocksel import quarterly as Qm
    cf = _bs(CashAndCashEquivalentsAtCarryingValue={"2026-06-30": 10.0},
             CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents={"2026-06-30": 12.0})
    cf["facts"]["us-gaap"]["CashAndCashEquivalentsAtCarryingValue"]["units"]["USD"].append(
        {"end": "2026-06-30", "val": 11.0, "filed": "2026-09-30"})
    assert Qm._instants(cf, "cash") == {pd.Timestamp("2026-06-30"): 11.0}


def test_net_cash_prefers_latest_quarter():
    co = {**_co(0.05, 0.10, 0.10), "market_cap": 1e9, "liquid": 3e8, "total_debt": 1e8}
    d = V.value(pd.DataFrame([{**co, "liquid_latest": 2e8, "debt_latest": 0.0},
                              {**co, "liquid_latest": np.nan, "debt_latest": np.nan}]), VCFG, 0.04)
    assert list(d["net_cash"]) == [2e8, 2e8]
    d = V.value(pd.DataFrame([{**co, "liquid_latest": 1e8, "debt_latest": 1.5e8}]), VCFG, 0.04)
    assert d["net_cash"].iloc[0] == -5e7


def test_context_notes_never_change_the_verdict():
    co = {**_co(0.05, 0.10, 0.10), "market_cap": 0.6 * _iv(1e8, 0.05), "liquid": 0.0}
    heavy = {"cfo_ttm": 1.6e8, "capex_ttm": 9e7, "dna_ttm": 5e7, "sbc_ttm": 1e7, "acquisitions_ttm": 1e8,
             "lease_liability": 6e8, "customer_deposits": 1e6, "liquid_latest": 1e6, "debt_latest": 1e6}
    d = V.value(pd.DataFrame([co, {**co, **heavy}, {**co, **heavy, "cfo_ttm": 5e7},
                              {**co, **heavy, "market_cap": 9e9}]), VCFG, 0.04)
    assert list(d["verdict"]) == ["BUY-ZONE"] * 3 + ["EXPENSIVE"]
    assert abs(d["price_to_value_fcf"].iloc[1] - co["market_cap"] / _iv(6e7, 0.05)) < 1e-9
    n = list(d["notes"])
    assert n[0] == "" and all(t in n[1] for t in ("折旧的1.8倍", "P/IV 1.00", "收购支出", "租赁负债", "客户预付款"))
    assert "自由现金流−SBC为负" in n[2]
    assert "折旧" not in n[3]                                     # EXPENSIVE: no clutter
