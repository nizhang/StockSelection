"""Market caps (yfinance or a manual CSV) and the 10-year Treasury yield (FRED)."""
from __future__ import annotations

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


def market_data(tickers: list[str], use_yf: bool, analysts: bool,
                prices_file: str | None, log=print) -> pd.DataFrame:
    """Columns: ticker, market_cap, price, analysts."""
    df = pd.DataFrame({"ticker": tickers}).drop_duplicates()
    df["market_cap"] = float("nan")
    df["price"] = float("nan")
    df["analysts"] = float("nan")
    df = df.set_index("ticker")

    if prices_file:
        m = pd.read_csv(prices_file).set_index("ticker")
        df.update(m[[c for c in ("market_cap", "price", "analysts") if c in m]])

    if use_yf:
        import yfinance as yf
        todo = [t for t in df.index if pd.isna(df.at[t, "market_cap"])]
        log(f"[market] yfinance: {len(todo)} tickers" + (" (+analyst counts, slower)" if analysts else ""))
        for i, t in enumerate(todo, 1):
            try:
                tk = yf.Ticker(t.replace(".", "-"))
                fi = tk.fast_info
                df.at[t, "market_cap"] = fi["marketCap"]
                df.at[t, "price"] = fi["lastPrice"]
                if analysts:
                    df.at[t, "analysts"] = tk.info.get("numberOfAnalystOpinions")
            except Exception:  # noqa: BLE001
                pass
            if i % 25 == 0:
                log(f"  {i}/{len(todo)}")
    return df.reset_index()
