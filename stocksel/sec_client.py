"""Polite SEC EDGAR client: required User-Agent, <10 req/s, retries, disk cache."""
from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

import requests


class SecClient:
    def __init__(self, user_agent: str, cache_dir: str | Path,
                 min_interval: float = 0.12, offline: bool = False):
        if not offline and ("@" not in (user_agent or "") or "example.com" in user_agent):
            raise ValueError(
                "SEC requires a real User-Agent like 'Ni Zhang you@yourmail.com'. "
                "Set [sec] user_agent in config.toml.")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent,
                                     "Accept-Encoding": "gzip, deflate"})
        self.cache = Path(cache_dir)
        self.min_interval = min_interval
        self.offline = offline
        self._last = 0.0
        self.n_fetched = 0

    def get_json(self, url: str, cache_name: str, max_age_days: float | None = None,
                 transform=None):
        """Return parsed JSON (None for 404). Cached forever unless max_age_days is set.
        `transform` trims a fresh download before it is cached (e.g. large companyfacts)."""
        path = self.cache / cache_name
        if path.exists():
            fresh = max_age_days is None or (time.time() - path.stat().st_mtime) < max_age_days * 86400
            if fresh or self.offline:
                txt = path.read_text(encoding="utf-8")
                return None if txt == "null" else json.loads(txt)
        if self.offline:
            return None
        data = self._fetch(url)
        if data is not None and transform is not None:
            data = transform(data)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("null" if data is None else json.dumps(data), encoding="utf-8")
        return data

    def get_text(self, url: str, cache_name: str) -> str | None:
        """Document text (None for 404), kept gzip-compressed. Filings never change: cached forever."""
        path = self.cache / cache_name
        if path.exists():
            return gzip.decompress(path.read_bytes()).decode("utf-8")
        if self.offline:
            return None
        raw = self._fetch(url, parse=lambda r: r.content)
        if raw is None:
            return None
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(text.encode("utf-8")))
        return text

    def _fetch(self, url: str, parse=lambda r: r.json()):
        for attempt in range(6):
            wait = self.min_interval - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = self.session.get(url, timeout=90)
            except requests.RequestException:
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 404:
                return None
            if r.status_code in (403, 429, 500, 502, 503, 504):
                if r.status_code == 403 and attempt >= 2:
                    raise RuntimeError(f"403 from SEC for {url}: check user_agent in config.toml")
                time.sleep(2 ** attempt * 2)
                continue
            r.raise_for_status()
            self.n_fetched += 1
            return parse(r)
        raise RuntimeError(f"Failed to fetch {url}")
