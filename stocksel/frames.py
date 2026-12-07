"""Download SEC XBRL 'frames' (one concept, one period, ALL filers) and build
an annual company-year panel. ~800 requests on the first run, cached after."""
from __future__ import annotations

import datetime as dt

import pandas as pd

from .concepts import DURATION, INSTANT
from .sec_client import SecClient

FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/{tax}/{tag}/{unit}/{period}.json"


def _frame(client: SecClient, tax, tag, unit, period, max_age):
    url = FRAMES_URL.format(tax=tax, tag=tag, unit=unit, period=period)
    data = client.get_json(url, f"frames/{tax}_{tag}_{unit}_{period}.json", max_age)
    return data["data"] if data else []


def _quarter_end(year: int, q: int) -> dt.date:
    return [dt.date(year, 3, 31), dt.date(year, 6, 30),
            dt.date(year, 9, 30), dt.date(year, 12, 31)][q - 1]


def build_panel(client: SecClient, years: list[int], recent_max_age_days: float = 7,
                log=print) -> pd.DataFrame:
    """Return one row per (cik, year) with raw fundamentals as columns."""
    today = dt.date.today()
    recent = {today.year, today.year - 1}
    n_dur = sum(len(v) for v in DURATION.values()) * len(years)
    log(f"[frames] annual concepts: {n_dur} frames")

    # ---- duration (income statement / cash flow) ----
    rows, done = [], 0
    for key, concepts in DURATION.items():
        for prio, (tax, tag, unit) in enumerate(concepts):
            for y in years:
                if dt.date(y, 1, 1) > today:
                    continue
                max_age = recent_max_age_days if y in recent else None
                for d in _frame(client, tax, tag, unit, f"CY{y}", max_age):
                    rows.append((d["cik"], y, key, prio, d["end"], d["val"], d.get("entityName")))
                done += 1
                if done % 50 == 0:
                    log(f"  {done}/{n_dur}  (downloaded {client.n_fetched})")
    dur = pd.DataFrame(rows, columns=["cik", "year", "key", "prio", "end", "val", "name"])
    if dur.empty:
        raise RuntimeError("No frames data. Check network / user_agent, or run without --offline.")
    dur = dur.sort_values("prio").drop_duplicates(["cik", "year", "key"])

    panel = dur.pivot(index=["cik", "year"], columns="key", values="val")
    for k in DURATION:
        if k not in panel:
            panel[k] = float("nan")
    # fiscal-year end date: prefer net_income's period end
    ends = (dur.assign(rank=(dur["key"] != "net_income").astype(int))
               .sort_values("rank").drop_duplicates(["cik", "year"])
               .set_index(["cik", "year"])["end"])
    names = dur.drop_duplicates(["cik"], keep="last").set_index("cik")["name"]
    panel = panel.join(ends).reset_index()
    panel["end"] = pd.to_datetime(panel["end"])
    panel["name"] = panel["cik"].map(names)

    # ---- instant (balance sheet), matched to fiscal year end within ±15 days ----
    periods = [(y, q) for y in years + [max(years) + 1] for q in (1, 2, 3, 4)
               if _quarter_end(y, q) < today]
    n_inst = sum(len(v) for v in INSTANT.values()) * len(periods)
    log(f"[frames] balance-sheet concepts: {n_inst} frames")
    done = 0
    panel = panel.sort_values("end")
    for key, concepts in INSTANT.items():
        rows = []
        for prio, (tax, tag, unit) in enumerate(concepts):
            for y, q in periods:
                max_age = recent_max_age_days if y in recent else None
                for d in _frame(client, tax, tag, unit, f"CY{y}Q{q}I", max_age):
                    rows.append((d["cik"], prio, d["end"], d["val"]))
                done += 1
                if done % 50 == 0:
                    log(f"  {done}/{n_inst}  (downloaded {client.n_fetched})")
        inst = pd.DataFrame(rows, columns=["cik", "prio", "end", key])
        if inst.empty:
            panel[key] = float("nan")
            continue
        inst["end"] = pd.to_datetime(inst["end"])
        inst = (inst.sort_values("prio").drop_duplicates(["cik", "end"])
                    .drop(columns="prio").sort_values("end"))
        panel = pd.merge_asof(panel, inst, on="end", by="cik", direction="nearest",
                              tolerance=pd.Timedelta(days=15))
    return panel.sort_values(["cik", "year"]).reset_index(drop=True)


def load_ticker_map(client: SecClient) -> pd.DataFrame:
    """cik -> first-listed ticker and title (SEC company_tickers.json)."""
    data = client.get_json("https://www.sec.gov/files/company_tickers.json",
                           "company_tickers.json", max_age_days=7) or {}
    df = pd.DataFrame(list(data.values()))
    if df.empty:
        return pd.DataFrame(columns=["cik", "ticker", "title"])
    df = df.rename(columns={"cik_str": "cik"}).drop_duplicates("cik")
    return df[["cik", "ticker", "title"]]


def load_company_info(client: SecClient, cik: int) -> dict:
    """SIC code and exchanges from the submissions API."""
    url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
    d = client.get_json(url, f"submissions/CIK{cik:010d}.json", max_age_days=30) or {}
    forms = (d.get("filings") or {}).get("recent", {}).get("form", [])
    annual = next((f.replace("/A", "") for f in forms
                   if f.replace("/A", "") in ("10-K", "20-F", "40-F", "10-KT")), None)
    addr = d.get("addresses") or {}
    country = ((addr.get("business") or {}).get("stateOrCountryDescription")
               or (addr.get("mailing") or {}).get("stateOrCountryDescription")
               or d.get("stateOfIncorporationDescription"))
    return {
        "sic": int(d["sic"]) if str(d.get("sic", "")).isdigit() else None,
        "sic_desc": d.get("sicDescription"),
        "exchanges": ",".join(e for e in (d.get("exchanges") or []) if e),
        "annual_form": annual,
        "country": country,
    }
