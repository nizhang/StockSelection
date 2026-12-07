"""Offline end-to-end test with synthetic SEC frames.  Run:  py -m pytest tests -q"""
import datetime as dt
import json
import types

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


def test_end_to_end(tmp_path):
    cache = tmp_path / "cache"
    make_cache(cache)
    prices = tmp_path / "prices.csv"
    pd.DataFrame({"ticker": ["GOOD", "PRICY", "LOWQ", "BANK", "NEGEQ", "ADR"],
                  "market_cap": [2.0e9, 40e9, 1e9, 2e9, 2e9, 2e9]}).to_csv(prices, index=False)

    import tomllib
    from pathlib import Path
    cfg = tomllib.loads((Path(__file__).parents[1] / "config.toml").read_text(encoding="utf-8"))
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
    assert c.loc["PRICY", "verdict"] == "EXPENSIVE"
    assert "外国公司(20-F, China)" in c.loc["ADR", "notes"]
    assert "股数已按拆股调整" in c.loc["GOOD", "notes"]
    assert (out / "summary.md").read_text(encoding="utf-8").count("GOOD") >= 1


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
