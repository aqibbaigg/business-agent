"""
Tata Motors module — shared helpers for collecting raw data.

Raw downloads live in TATA_RAW_DIR (.env), outside OneDrive so hundreds of PDFs are not synced; the
default is data/real_sources/tata_motors. Every download is logged (url, retrieved_at, bytes, sha256)
so each number can be traced back to its file. Requests are slow on purpose (a pause between calls),
and a site that blocks scripts is not worked around: FADA answered with a "badbot-detected" page, so
its reports are not collected automatically.
"""

import csv
import hashlib
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]                 # business_agent/
sys.path.insert(0, str(ROOT))
import db  # noqa: E402,F401  (loads .env)

RAW_DIR = Path(os.getenv("TATA_RAW_DIR") or ROOT / "data" / "real_sources" / "tata_motors")
USER_AGENT = "Mozilla/5.0 (research; Tata Motors sales analysis)"
PAUSE_SECONDS = 2.5
LOG_FIELDS = ["source", "url", "saved_as", "retrieved_at", "bytes", "sha256", "note"]


def raw_dir(source):
    path = RAW_DIR / source
    path.mkdir(parents=True, exist_ok=True)
    return path


def session(referer=None):
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"})
    if referer:
        s.headers["Referer"] = referer
    return s


def polite_get(s, url, tries=3, **kw):
    """GET with a pause before every call and a few retries on network errors or 5xx answers."""
    for attempt in range(1, tries + 1):
        time.sleep(PAUSE_SECONDS)
        try:
            r = s.get(url, timeout=60, **kw)
            if r.status_code < 500:
                return r
        except requests.RequestException:
            if attempt == tries:
                raise
        time.sleep(PAUSE_SECONDS * attempt)
    return r


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def log_download(source, url, saved_as, note=""):
    """Append one line to <source>/download_log.csv."""
    log = raw_dir(source) / "download_log.csv"
    new = not log.exists()
    with log.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"source": source, "url": url, "saved_as": str(Path(saved_as).relative_to(RAW_DIR)),
                    "retrieved_at": datetime.now().isoformat(timespec="seconds"),
                    "bytes": Path(saved_as).stat().st_size, "sha256": sha256(saved_as), "note": note})
