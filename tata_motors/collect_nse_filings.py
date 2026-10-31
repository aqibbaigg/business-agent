"""
Tata Motors module — step 1: stock-exchange filings on NSE (free, official), for Tata and its competitors.

NSE's robots.txt allows automated access ("Allow: /"). Tata's own websites block scripts (HTTP 403),
and its sales releases, SIAM reports and results are all filed with the exchanges, so NSE is the
official archive. Two groups, each with its own folder in TATA_RAW_DIR:

  tata          (nse_filings/)
    TMPV  Tata Motors Passenger Vehicles Ltd = the old Tata Motors Ltd (all filings since 2015, renamed
          at the October 2025 split; the old symbol TATAMOTORS no longer answers)
    TMCV  Tata Motors Ltd = the commercial-vehicle company listed after the split
  competitors   (competitor_filings/) — monthly sales releases only, for industry context and share
    MARUTI, M&M, HYUNDAI (listed October 2024), ASHOKLEY, EICHERMOT

    python collect_nse_filings.py index [tata|competitors]        every filing since April 2015 ->
                                                                   <folder>/index.csv + a count per year and kind
    python collect_nse_filings.py update [tata|competitors]       only the last UPDATE_DAYS of filings, merged into
                                                                   the saved index (the monthly refresh uses this)
    python collect_nse_filings.py reclassify [tata|competitors]   re-label the saved index (no request to NSE)
    python collect_nse_filings.py download sales|financials [tata|competitors]
                                     attachments of DOWNLOAD_KINDS[...] -> <folder>/files/<kind>/
                                     (ZIPs unpacked next to them; every file in <folder>/download_log.csv)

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

API = "https://www.nseindia.com/api/corporate-announcements"
REFERER = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
GROUPS = {
    "tata": {"folder": "nse_filings",
             "symbols": {"TMPV": date(2015, 4, 1), "TMCV": date(2025, 10, 1)}},
    "competitors": {"folder": "competitor_filings",
                    "symbols": {"MARUTI": date(2015, 4, 1), "M&M": date(2015, 4, 1),
                                "HYUNDAI": date(2024, 10, 1), "ASHOKLEY": date(2015, 4, 1),
                                "EICHERMOT": date(2015, 4, 1)}},
}
WINDOW_DAYS = 91
UPDATE_DAYS = 150          # a refresh re-reads about five months: late filings and revised attachments are caught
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
# competitors only, checked before KINDS: their releases for businesses outside cars and trucks
COMPETITOR_KINDS = [
    # Mahindra often files auto and tractor sales together ('two press releases ... Mahindra Auto Sector
    # Sells 41,...'): monthly sales (the auto part is used)
    ("monthly_sales", r"auto sector sells|two press releases"),
    ("farm_sales", r"farm equipment|tractor|\bfes\b|releasefes"),       # Mahindra tractors
    ("two_wheeler_sales", r"royal enfield|motorcycle|salesvolumeroyal|emlmonthly"),   # Eicher's Royal Enfield
    ("production_only", r"production (figures|volume)"),                # Maruti's separate production filing
    # monthly sales: 'Maruti Suzuki sales in August 2025', 'Mahindra's Auto Sector sells 40,656 units',
    # 'sales volume for May 2016', 'Monthly Business Updates for the month of August 2025', Eicher's
    # 'Release of information to SIAM with respect to sale volume of VE Commercial Vehicles'
    ("monthly_sales", r"monthly business update|\bsales\b|\bsells\b|sale volume|press releases issued by mahindra"),
]
# notices ABOUT results (meeting dates, trading window, calls) are not results
NOT_RESULTS = r"intimation|trading window|conference call|con\. call|will submit|will on the same day|schedule"
DOWNLOAD_KINDS = {"sales": ("sales_release", "siam_report"),                     # steps 1b / 1c
                  "financials": ("financial_results", "investor_presentation")}   # step 1e
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024


def classify(row, group="tata"):
    text = " ".join(str(row.get(k) or "") for k in ("desc", "attchmntText", "attchmntFile")).lower()
    kinds = (COMPETITOR_KINDS if group == "competitors" else []) + KINDS
    kind = next((kind for kind, pattern in kinds if re.search(pattern, text)), "other")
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


def index_path(group):
    return raw_dir(GROUPS[group]["folder"]) / "index.csv"


def save_index(rows, group):
    with index_path(group).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def merge_index(old, new):
    """Saved index rows + newly fetched ones; a filing already saved (same symbol, sequence and file) is kept once."""
    out, seen = [], set()
    for r in list(old) + list(new):
        key = (r["symbol"], str(r.get("seq_id")), r.get("attchmntFile"))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def build_index(group="tata", since=None):
    """Every filing from each symbol's start date (or from `since`, for an update)."""
    s = session(REFERER)
    rows, seen = [], set()
    for symbol, start in GROUPS[group]["symbols"].items():
        for a, b in windows(max(start, since) if since else start, date.today()):
            params = {"index": "equities", "symbol": symbol,                 # requests encodes "M&M"
                      "from_date": a.strftime("%d-%m-%Y"), "to_date": b.strftime("%d-%m-%Y")}
            r = polite_get(s, API, params=params)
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
                row.update(symbol=symbol, kind=classify(x, group))
                rows.append(row)
            print(f"  {symbol} {a}..{b}: {len(data)} filings")
    if since:
        return rows
    save_index(rows, group)
    print(f"\nSaved {len(rows)} filings to {index_path(group)}")
    return rows


def update_index(group="tata"):
    """Fetch the last UPDATE_DAYS only and add what is new to the saved index."""
    with index_path(group).open(encoding="utf-8") as f:
        old = list(csv.DictReader(f))
    new = build_index(group, since=date.today() - timedelta(days=UPDATE_DAYS))
    rows = merge_index(old, new)
    save_index(rows, group)
    print(f"\n{len(rows) - len(old)} new filings; {len(rows)} in {index_path(group)}")
    return rows


def coverage(rows, group="tata"):
    """Filings per financial year (April-March) and kind."""
    def fy(an_dt):
        d = re.search(r"(\d{2})-(\w{3})-(\d{4})", an_dt or "")
        if not d:
            return "?"
        month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].index(d[2]) + 1
        year = int(d[3])
        return f"FY{(year + 1 if month >= 4 else year) % 100:02d}"
    counts = Counter((r["symbol"], fy(r["an_dt"]), r["kind"]) for r in rows)
    kinds = [k for k, _ in (COMPETITOR_KINDS if group == "competitors" else []) + KINDS if k != "not_sales"] + ["other"]
    print(f"\n{'symbol':<9} {'year':<5} " + " ".join(f"{k[:12]:>12}" for k in kinds))
    for symbol, year in sorted({(s, y) for s, y, _ in counts}):
        print(f"{symbol:<9} {year:<5} " + " ".join(f"{counts[(symbol, year, k)]:>12}" for k in kinds))


def reclassify(group="tata"):
    """Re-label the saved index with the current KINDS (no request to NSE)."""
    with index_path(group).open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["kind"] = classify(r, group)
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
        # Hyundai titles its monthly sales release just "Press Release" and files it on the 1st; Mahindra's
        # "Press Release issued by Mahindra & Mahindra Limited" on the 1st is its auto sales (the tractor one
        # has 'FES' in its file name). Extraction confirms each one holds a sales table.
        first_days = r["an_dt"][:2] in ("01", "02")
        text = " ".join(str(r.get(k) or "") for k in ("attchmntText", "attchmntFile")).lower()
        if group == "competitors" and r["kind"] == "other" and first_days and (
                (r["symbol"] == "HYUNDAI" and (r.get("desc") or "") == "Press Release")
                or (r["symbol"] == "M&M" and "press release issued by mahindra" in text and "fes" not in text)):
            r["kind"] = "monthly_sales"
    save_index(rows, group)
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


def download(rows, kind_group="sales", group="tata"):
    s = session(REFERER)
    folder_name = GROUPS[group]["folder"]
    kinds = ("monthly_sales", "sales_release") if group == "competitors" else DOWNLOAD_KINDS[kind_group]
    todo = [r for r in rows if r["kind"] in kinds and (r.get("attchmntFile") or "").startswith("http")]
    print(f"{len(todo)} attachments of kinds {', '.join(kinds)}")
    done = failed = 0
    for i, r in enumerate(todo, 1):
        url = r["attchmntFile"]
        folder = raw_dir(folder_name) / "files" / r["kind"]
        if group == "competitors":
            folder = folder / r["symbol"].replace("&", "_")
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
        log_download(folder_name, url, dest, note=f"{r['symbol']} {r['an_dt']} {r['kind']}")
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
    args = sys.argv[1:] or ["index"]
    step = args[0]
    group = next((a for a in args[1:] if a in GROUPS), "tata")
    if step == "index":
        coverage(build_index(group), group)
    elif step == "update":
        update_index(group)
    elif step == "reclassify":
        coverage(reclassify(group), group)
    elif step == "download":
        kind_group = next((a for a in args[1:] if a in DOWNLOAD_KINDS), "sales")
        download(reclassify(group), kind_group, group)
    else:
        sys.exit("usage: python collect_nse_filings.py index|update|reclassify [tata|competitors]\n"
                 "       python collect_nse_filings.py download sales|financials [tata|competitors]")
