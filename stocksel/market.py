"""Market caps (yfinance or a manual CSV) and the 10-year Treasury yield (FRED)."""
from __future__ import annotations

import datetime as dt
import io

import pandas as pd
import requests


def treasury_10y(fallback: float, fetch: bool, log=print) -> float:
    if not fetch:
        return fallback
    try:
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10", timeout=20)
        df = pd.read_csv(io.StringIO(r.text))
        v = pd.to_numeric(df.iloc[:, 1], errors="coerce").dropna()
        y = float(v.iloc[-1]) / 100
        log(f"[market] 10y Treasury (FRED DGS10) = {y:.2%}")
        return y
    except Exception as e:  # noqa: BLE001
        log(f"[market] FRED unavailable ({e}); using config treasury_10y = {fallback:.2%}")
        return fallback


def next_earnings_date(calendar, today: dt.date | None = None):
    """First upcoming date from a yfinance `Ticker.calendar` (dict, or DataFrame in old
    versions). Returns a date or None."""
    today = today or dt.date.today()
    try:
        if isinstance(calendar, dict):
            v = calendar.get("Earnings Date")
        elif calendar is not None and hasattr(calendar, "loc") and "Earnings Date" in calendar.index:
            v = list(calendar.loc["Earnings Date"].values)
        else:
            return None
        vals = v if isinstance(v, (list, tuple)) else [v]
        dates = sorted(pd.Timestamp(x).date() for x in vals if x is not None and not pd.isna(x))
        upcoming = [d for d in dates if d >= today]
        return upcoming[0] if upcoming else None
    except Exception:  # noqa: BLE001
        return None


def market_data(tickers: list[str], use_yf: bool, analysts: bool,
                prices_file: str | None, log=print, earnings: bool = True) -> pd.DataFrame:
    """Columns: ticker, market_cap, price, year_high, analysts, next_earnings."""
    df = pd.DataFrame({"ticker": tickers}).drop_duplicates()
    df["market_cap"] = float("nan")
    df["price"] = float("nan")
    df["year_high"] = float("nan")
    df["analysts"] = float("nan")
    df["next_earnings"] = None
    df = df.set_index("ticker")

    if prices_file:
        m = pd.read_csv(prices_file).set_index("ticker")
        df.update(m[[c for c in ("market_cap", "price", "year_high", "analysts", "next_earnings") if c in m]])

    if use_yf:
        import yfinance as yf
        todo = [t for t in df.index if pd.isna(df.at[t, "market_cap"])]
        log(f"[market] yfinance: {len(todo)} tickers" + (" (+analyst counts, slower)" if analysts else "")
            + (" (+next earnings date)" if earnings else ""))
        for i, t in enumerate(todo, 1):
            try:
                tk = yf.Ticker(t.replace(".", "-"))
                fi = tk.fast_info
                df.at[t, "market_cap"] = fi["marketCap"]
                df.at[t, "price"] = fi["lastPrice"]
                try:
                    df.at[t, "year_high"] = fi["yearHigh"]
                except Exception:  # noqa: BLE001  (52-week high is optional)
                    pass
                if analysts:
                    df.at[t, "analysts"] = tk.info.get("numberOfAnalystOpinions")
                if earnings:
                    d = next_earnings_date(tk.calendar)
                    if d:
                        df.at[t, "next_earnings"] = d.isoformat()
            except Exception:  # noqa: BLE001
                pass
            if i % 25 == 0:
                log(f"  {i}/{len(todo)}")
    return df.reset_index()


def earnings_soon(df: pd.DataFrame, warn_days: int = 7, today: dt.date | None = None) -> pd.DataFrame:
    """days_to_earnings, and a note when results are due within `warn_days`: the numbers
    (and the verdict) are about to be refreshed, so wait before acting."""
    today = today or dt.date.today()
    df = df.copy()
    if "next_earnings" not in df:
        df["next_earnings"] = None
    d = pd.to_datetime(df["next_earnings"], errors="coerce")
    df["days_to_earnings"] = (d - pd.Timestamp(today)).dt.days
    soon = df["days_to_earnings"].between(0, warn_days)
    note = "财报临近(" + d.dt.strftime("%m/%d") + ")"
    df.loc[soon, "notes"] = [("; ".join(x for x in (n, t) if x))
                             for n, t in zip(df.loc[soon, "notes"].fillna(""), note[soon])]
    return df
