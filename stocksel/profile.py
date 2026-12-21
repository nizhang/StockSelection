"""Company profiles: what the business does, what it sells and how it makes money.

Two layers, merged when report.html is built:
  * profiles/*.json          hand-reviewed Chinese profiles written from the annual report (in git)
  * <out>/profiles_en.json   English business summary from yfinance: the fallback for the rest
For companies worth a closer look the annual report is also downloaded and its business,
risk and revenue-breakdown text is saved to cache/profile_sources/, the input for the
Chinese profiles.

    py run_screen.py --profiles output/20261221                  # fetch + rebuild the report
    py run_screen.py --profiles output/20261221 --tickers NVDA   # also fetch NVDA's annual report
"""
from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

from .sec_client import SecClient

PROFILE_DIR = Path(__file__).resolve().parents[1] / "profiles"
ANNUAL_FORMS = ("10-K", "20-F", "40-F", "10-KT")
DEFAULTS = {"enabled": True, "dir": str(PROFILE_DIR), "summary_max_age_days": 90,
            # annual reports are only downloaded for these verdicts (5-10 MB each)
            "filing_verdicts": ["BUY-ZONE", "VALUE-TRAP?", "CYCLICAL-PEAK?", "WATCH"]}
EXTRACT_VERSION = 1   # bump when the extraction rules change: sources are rebuilt from cache
MIN_SECTION = 2000    # shorter "sections" are table-of-contents or cross-reference hits
MAX_BUSINESS, MAX_RISKS, MAX_REVENUE = 60_000, 20_000, 20_000


# ---------- annual report: location and text ----------
def latest_annual(sub: dict, cik: int) -> dict | None:
    """Latest original annual report in a submissions JSON (amendments are often partial)."""
    f = (sub.get("filings") or {}).get("recent") or {}
    for i, form in enumerate(f.get("form", [])):
        if form in ANNUAL_FORMS and f["primaryDocument"][i]:
            acc = f["accessionNumber"][i]
            return {"form": form, "accession": acc, "period": f["reportDate"][i],
                    "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                           f"{acc.replace('-', '')}/{f['primaryDocument'][i]}"}
    return None


class _Text(HTMLParser):
    """HTML -> text. One line per block or table row; cells are joined with ' | '."""
    SKIP = {"script", "style", "ix:header", "title"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.cell = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "tr":
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.cell += 1
            self.out.append(" | ")
        elif tag in self.BLOCK:
            self.out.append(" " if self.cell else "\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self.BLOCK:
            self.out.append(" " if self.cell else "\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th"):
            self.cell = max(0, self.cell - 1)
        elif tag == "tr":
            self.out.append("\n")
        elif tag in self.BLOCK:
            self.out.append(" " if self.cell else "\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    p.close()
    lines = []
    for ln in "".join(p.out).split("\n"):
        ln = re.sub(r"(?:\s*\|\s*)+", " | ", re.sub(r"\s+", " ", ln)).strip(" |")
        if ln:
            lines.append(ln)
    return "\n".join(lines)


_G = r"[^\w\n]*"   # punctuation/space within one line
_FLAGS = re.I | re.M


def _item(num: str, title: str = "") -> re.Pattern:
    """A heading line such as 'Item 1. Business' (short, starts the line)."""
    tail = rf"(?:{title}\b[^\n]{{0,80}})?" if title else r"[^\n]{0,110}"
    return re.compile(rf"^{_G}(?:part\s+i{_G})?items?\s*{num}{_G}{tail}$", _FLAGS)


_SECTIONS = {
    "10-K": {"business": (_item(r"1(?:\s*(?:and|&|,)\s*2)?\b(?!\s*[abc]\b)", "business"),
                          _item(r"(?:1\s*[abc]|2|3)\b")),
             "risks": (_item(r"1\s*a\b", r"risk\s+factors"), _item(r"(?:1\s*[bc]|2|3)\b"))},
    "20-F": {"business": (_item(r"4\b(?!\s*[ab]\b)", "information"), _item(r"(?:4\s*a|5)\b")),
             "risks": (_item(r"3\b", "key"), _item(r"4\b"))},
}


def _section(text: str, start: re.Pattern, end: re.Pattern, cap: int) -> str:
    """Longest start..end span: skips the table of contents and running page headers."""
    ends = [m.start() for m in end.finditer(text)]
    best = ""
    for m in start.finditer(text):
        e = next((x for x in ends if x > m.end()), None)
        if e is not None and e - m.start() > len(best):
            best = text[m.start():e]
    return best[:cap].strip() if len(best) >= MIN_SECTION else ""


_REV = re.compile(
    r"disaggregat\w+\s+(?:of\s+)?(?:\w+\s+)?(?:revenue|sales)"
    r"|(?:net sales|sales|revenues?)\s+by\s+(?:\w+\s+)?(?:product|segment|categor|geograph|region|service|channel|brand|type|countr)"
    r"|(?:percentage|percent|%)\s+of\s+(?:our\s+)?(?:total\s+|consolidated\s+)?(?:net sales|net revenues?|revenues?)"
    r"|10%\s+or\s+more\s+of", re.I)


def _windows(text: str, pat: re.Pattern, before: int, after: int, cap: int) -> str:
    spans = []
    for m in pat.finditer(text):
        a, b = max(0, m.start() - before), min(len(text), m.end() + after)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    # table-heavy passages first: that is where the breakdown is
    spans.sort(key=lambda s: -text.count(" | ", *s) / (s[1] - s[0]))
    return "\n[...]\n".join(text[a:b] for a, b in spans)[:cap]


def extract(html: str, form: str) -> dict:
    text = html_to_text(html)
    rules = _SECTIONS["20-F" if form == "20-F" else "10-K"]
    return {"business": _section(text, *rules["business"], MAX_BUSINESS),
            "risks": _section(text, *rules["risks"], MAX_RISKS),
            "revenue": _windows(text, _REV, 300, 1500, MAX_REVENUE)}


def save_source(client: SecClient, cik: int, ticker: str, name: str, filing: dict) -> dict:
    """Download the annual report (kept compressed) and save its extracted text."""
    path = client.cache / "profile_sources" / f"CIK{cik:010d}.json"
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("accession") == filing["accession"] and old.get("version") == EXTRACT_VERSION:
            return old
    html = client.get_text(filing["url"], f"filings/CIK{cik:010d}_{filing['accession']}.htm.gz")
    if not html:
        raise RuntimeError("annual report not available")
    src = {"version": EXTRACT_VERSION, "cik": cik, "ticker": ticker, "name": name, **filing,
           **extract(html, filing["form"])}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(src, ensure_ascii=False, indent=1), encoding="utf-8")
    return src


# ---------- English summary (yfinance) ----------
def yf_summary(ticker: str, cache: Path, max_age_days: float) -> str | None:
    """Cached yfinance business summary. A failed download is not cached; an old copy is
    better than nothing."""
    path = Path(cache) / "yf_profile" / f"{ticker}_.json"   # "_": CON.json etc. are reserved on Windows
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if old and time.time() - path.stat().st_mtime < max_age_days * 86400:
        return old["summary"]
    try:
        import yfinance as yf
        s = (yf.Ticker(ticker.replace(".", "-")).info or {}).get("longBusinessSummary")
    except Exception:  # noqa: BLE001
        s = None
    if not s:
        return old["summary"] if old else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"summary": s}, ensure_ascii=False), encoding="utf-8")
    return s


# ---------- pipeline step ----------
def fetch(client: SecClient, out, cand: pd.DataFrame, pcfg: dict | None = None,
          extra_tickers=(), log=print) -> None:
    """Write <out>/profiles_en.json and save annual-report text for the interesting companies."""
    pc = {**DEFAULTS, **(pcfg or {})}
    if not pc["enabled"]:
        return
    rows = cand.dropna(subset=["cik", "ticker"]).drop_duplicates("cik").to_dict("records")
    extra = {t.strip().upper() for t in extra_tickers if t.strip()}
    log(f"[profile] business summaries for {len(rows)} companies (cached {pc['summary_max_age_days']} days)")
    en, targets = {}, []
    for i, r in enumerate(rows, 1):
        cik, ticker = int(r["cik"]), str(r["ticker"])
        sub = client.get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
                              f"submissions/CIK{cik:010d}.json", max_age_days=30) or {}
        filing = latest_annual(sub, cik)
        en[str(cik)] = {"summary": yf_summary(ticker, client.cache, pc["summary_max_age_days"]),
                        "filing": filing}
        if filing and (ticker.upper() in extra or r.get("verdict") in pc["filing_verdicts"]):
            targets.append((cik, ticker, str(r.get("name") or ""), filing))
        if i % 25 == 0:
            log(f"  {i}/{len(rows)}")
    (Path(out) / "profiles_en.json").write_text(json.dumps(en, ensure_ascii=False), encoding="utf-8")
    log(f"[profile] English summary: {sum(bool(v['summary']) for v in en.values())}/{len(rows)}")

    log(f"[profile] annual report text for {len(targets)} companies")
    ok, failed_in_a_row = 0, 0
    for cik, ticker, name, filing in targets:
        try:
            src = save_source(client, cik, ticker, name, filing)
            ok, failed_in_a_row = ok + 1, 0
            if not src["business"]:
                log(f"  {ticker}: {filing['form']} downloaded, business section not found")
        except Exception as e:  # noqa: BLE001  (one bad filing must not stop the run)
            log(f"  {ticker}: {e}")
            failed_in_a_row += 1
            if failed_in_a_row >= 3:
                log("  three failures in a row: stopping, run --profiles again later")
                break
    log(f"[profile] annual report text ready: {ok}/{len(targets)}")


# ---------- report side ----------
def load_zh(folder, log=print) -> dict[int, dict]:
    """Chinese profiles by CIK. A broken file is reported and skipped."""
    out = {}
    for p in sorted(Path(folder).glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not d.get("one_liner"):
                raise ValueError("one_liner is missing")
            out[int(d["cik"])] = d
        except Exception as e:  # noqa: BLE001
            log(f"[profile] skipped {p.name}: {e}")
    return out


def for_report(out, ciks, pcfg: dict | None = None, log=print) -> dict[str, dict]:
    """{cik: {"zh":…, "en":…, "filing":…, "stale": bool}} for the page."""
    pc = {**DEFAULTS, **(pcfg or {})}
    zh = load_zh(pc["dir"], log)
    p = Path(out) / "profiles_en.json"
    en = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    res = {}
    for cik in ciks:
        e, z = en.get(str(int(cik))) or {}, zh.get(int(cik))
        filing = e.get("filing")
        if z or e.get("summary") or filing:
            res[str(int(cik))] = {
                "zh": z, "en": None if z else e.get("summary"), "filing": filing,
                "stale": bool(z and filing and z.get("accession") != filing["accession"])}
    return res
