"""
Tata Motors module — step 1: index of Tata's stock-exchange filings on NSE (free, official).

NSE's robots.txt allows automated access ("Allow: /"). Tata's own websites block scripts (HTTP 403),
and its sales releases, SIAM reports and results are all filed with the exchanges, so NSE is the
official archive:
  TMPV  Tata Motors Passenger Vehicles Ltd = the old Tata Motors Ltd (all filings since 2015, renamed
        at the October 2025 split; the old symbol TATAMOTORS no longer answers)
  TMCV  Tata Motors Ltd = the commercial-vehicle company listed after the split

    python collect_nse_filings.py index        every filing since April 2015 -> nse_filings/index.csv
                                               (+ a count per year and kind, to check coverage first)
    python collect_nse_filings.py reclassify   re-label the saved index (no request to NSE)
    python collect_nse_filings.py download [sales|financials]
                                               attachments of DOWNLOAD_KINDS[group] -> nse_filings/files/<kind>/
                                               (ZIPs unpacked next to them; every file in download_log.csv)

Each filing is classified from its subject and file name (see KINDS); the full index is kept, so the
classification can be checked and changed without asking NSE again.
"""

import csv
import re
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath

from common import log_download, polite_get, raw_dir, session

API = "https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={symbol}&from_date={a}&to_date={b}"
REFERER = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
SYMBOLS = {"TMPV": date(2015, 4, 1), "TMCV": date(2025, 10, 1)}
WINDOW_DAYS = 91
FIELDS = ["symbol", "an_dt", "desc", "attchmntText", "attchmntFile", "sm_name", "seq_id", "kind"]
# first match wins; text = subject + description + file name, lower case. Checked against the subjects:
# some monthly releases never say "sales" ("M&HCV, Passenger Cars and Exports drive growth", "Records a
# growth of 21% in October 2016"), and "sales" also appears in a sales-tax order and asset sales.
KINDS = [
    ("jlr", r"jaguar|land rover|\bjlr\b"),
    ("not_sales", r"sales tax|sale of (subsidiary|gdc|shares|stake|business)|saleofgdc|sale-of-subsidiary"),
    ("siam_report", r"siam|tata motors report|production,? (domestic )?sales|monthly business update"),
    ("global_sales", r"global (whole)?sales|group global|globalsales|global wholesale"),
    ("investor_presentation", r"investor presentation|investor deck|investordeck|analyst presentation"),
    ("financial_results", r"financial results (?:for the period ended|along with)|financial results for the (?:quarter|period|year)"
                          r"|consider financial statements for the period ended"),
    ("sales_release", r"sales|growth trajectory|records a growth|drive growth|registers? (a )?growth"),
]
# notices ABOUT results (meeting dates, trading window, calls) are not results
NOT_RESULTS = r"intimation|trading window|conference call|con\. call|will submit|will on the same day|schedule"
DOWNLOAD_KINDS = {"sales": ("sales_release", "siam_report"),                     # steps 1b / 1c
                  "financials": ("financial_results", "investor_presentation")}   # step 1e
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024


def classify(row):
    text = " ".join(str(row.get(k) or "") for k in ("desc", "attchmntText", "attchmntFile")).lower()
    kind = next((kind for kind, pattern in KINDS if re.search(pattern, text)), "other")
    if kind == "financial_results" and re.search(NOT_RESULTS, text):
        return "other"
    return "other" if kind == "not_sales" else kind


def data_month(an_dt):
    """Month a monthly filing reports on: filed in the first 10 days of a month -> the month before."""
    d = datetime.strptime(an_dt, "%d-%b-%Y %H:%M:%S")
    first = d.replace(day=1)
    return (first - timedelta(days=1)).strftime("%Y-%m") if d.day <= 10 else d.strftime("%Y-%m")


def windows(start, end):
    a = start
    while a <= end:
        b = min(a + timedelta(days=WINDOW_DAYS - 1), end)
        yield a, b
        a = b + timedelta(days=1)


def build_index():
    s = session(REFERER)
    rows, seen = [], set()
    for symbol, start in SYMBOLS.items():
        for a, b in windows(start, date.today()):
            url = API.format(symbol=symbol, a=a.strftime("%d-%m-%Y"), b=b.strftime("%d-%m-%Y"))
            r = polite_get(s, url)
            if r.status_code != 200:
                print(f"  {symbol} {a}..{b}: HTTP {r.status_code} -- left out, re-run to fill")
                continue
            data = r.json()
            data = data if isinstance(data, list) else data.get("data", [])
            for x in data:
                key = (symbol, x.get("seq_id"), x.get("attchmntFile"))
                if key in seen:
                    continue
                seen.add(key)
                row = {k: x.get(k) for k in FIELDS if k not in ("symbol", "kind")}
                row.update(symbol=symbol, kind=classify(x))
                rows.append(row)
            print(f"  {symbol} {a}..{b}: {len(data)} filings")
    out = raw_dir("nse_filings") / "index.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved {len(rows)} filings to {out}")
    return rows


def coverage(rows):
    """Filings per financial year (April-March) and kind."""
    def fy(an_dt):
        d = re.search(r"(\d{2})-(\w{3})-(\d{4})", an_dt or "")
        if not d:
            return "?"
        month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].index(d[2]) + 1
        year = int(d[3])
        return f"FY{(year + 1 if month >= 4 else year) % 100:02d}"
    counts = Counter((r["symbol"], fy(r["an_dt"]), r["kind"]) for r in rows)
    kinds = [k for k, _ in KINDS] + ["other"]
    print(f"\n{'symbol':<6} {'year':<5} " + " ".join(f"{k[:12]:>12}" for k in kinds))
    for symbol, year in sorted({(s, y) for s, y, _ in counts}):
        print(f"{symbol:<6} {year:<5} " + " ".join(f"{counts[(symbol, year, k)]:>12}" for k in kinds))


def reclassify():
    """Re-label the saved index with the current KINDS (no request to NSE)."""
    path = raw_dir("nse_filings") / "index.csv"
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["kind"] = classify(r)
    # A results day whose results letter only says "Outcome of Board Meeting held on <date>" (e.g. 13 May
    # 2025): a board-meeting outcome filed the same day as an investor presentation, when no other filing
    # that day is already labelled as results.
    day = lambda r: (r["symbol"], r["an_dt"][:11])                                   # noqa: E731
    presentation_days = {day(r) for r in rows if r["kind"] == "investor_presentation"}
    results_days = {day(r) for r in rows if r["kind"] == "financial_results"}
    for r in rows:
        if (r["kind"] == "other" and (r.get("desc") or "").startswith("Outcome of Board Meeting")
                and day(r) in presentation_days and day(r) not in results_days):
            r["kind"] = "financial_results"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    return rows


def unzip_safely(zip_path, target):
    """Extract the files of a downloaded ZIP (untrusted) by base name only, with a size limit."""
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_BYTES:
            raise ValueError(f"{zip_path.name}: too large when unpacked")
        out = []
        for info in z.infolist():
            name = PurePosixPath(info.filename.replace("\\", "/")).name
            if info.is_dir() or not name or name.startswith("."):
                continue
            dest = target / name
            with z.open(info) as src, dest.open("wb") as dst:
                dst.write(src.read())
            out.append(dest)
    return out


def download(rows, group="sales"):
    s = session(REFERER)
    kinds = DOWNLOAD_KINDS[group]
    todo = [r for r in rows if r["kind"] in kinds and (r.get("attchmntFile") or "").startswith("http")]
    print(f"{len(todo)} attachments of kinds {', '.join(kinds)}")
    done = failed = 0
    for i, r in enumerate(todo, 1):
        url = r["attchmntFile"]
        folder = raw_dir("nse_filings") / "files" / r["kind"]
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / url.rsplit("/", 1)[-1]
        if dest.exists():
            continue
        resp = polite_get(s, url)
        if resp.status_code != 200 or not resp.content:
            failed += 1
            print(f"  [{i}/{len(todo)}] HTTP {resp.status_code}: {url}")
            continue
        dest.write_bytes(resp.content)
        log_download("nse_filings", url, dest, note=f"{r['symbol']} {r['an_dt']} {r['kind']}")
        if dest.suffix.lower() == ".zip":
            try:
                unzip_safely(dest, folder / dest.stem)
            except (zipfile.BadZipFile, ValueError) as e:
                print(f"  could not unpack {dest.name}: {e}")
        done += 1
        if done % 25 == 0:
            print(f"  {done} downloaded ({i}/{len(todo)})")
    print(f"Downloaded {done}, failed {failed}, already there {len(todo) - done - failed}")


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "index"
    if step == "index":
        coverage(build_index())
    elif step == "reclassify":
        coverage(reclassify())
    elif step == "download":
        download(reclassify(), sys.argv[2] if len(sys.argv) > 2 else "sales")
    else:
        sys.exit("usage: python collect_nse_filings.py index | reclassify | download [sales|financials]")
