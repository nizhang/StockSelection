"""Buffett-style screen: good business first (Gate 2), then good price (Gate 5).

Examples (Windows):
    py run_screen.py                         # full US universe, prices via yfinance
    py run_screen.py --analysts              # also fetch analyst counts (slower)
    py run_screen.py --tickers NVDA,KLAC,ASML
    py run_screen.py --no-market             # quality screen only
    py run_screen.py --offline               # reuse cached SEC data only
    py run_screen.py --report-only output/20261207   # rebuild report.html only
"""
import argparse
import sys
import tomllib
from pathlib import Path



def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--tickers", help="comma-separated tickers to restrict the universe")
    ap.add_argument("--no-market", action="store_true", help="skip yfinance prices")
    ap.add_argument("--analysts", action="store_true", help="fetch analyst counts via yfinance")
    ap.add_argument("--prices", help="CSV with ticker,market_cap[,price,analysts] (overrides yfinance)")
    ap.add_argument("--offline", action="store_true",
                    help="use cached SEC data only (prices and Treasury yield are still fetched live)")
    ap.add_argument("--out", default="output")
    ap.add_argument("--report-only", metavar="DIR",
                    help="rebuild report.html from an existing output/YYYYMMDD folder, no screening")
    args = ap.parse_args()

    cfg = tomllib.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.report_only:
        from stocksel.report import build_report
        build_report(Path(args.report_only), cfg)
        return
    from stocksel.screen import run
    run(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
