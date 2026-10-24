"""
Tata Motors module — step 2d: quarterly revenue and segment results by business, from the CONSOLIDATED
segment table in Tata's quarterly results ("Segment wise Revenue, Results, Assets and Liabilities").

Why consolidated: in 2022 Tata moved passenger vehicles into a subsidiary, so the standalone table loses
PV; the consolidated one keeps Commercial Vehicles, Passenger Vehicles (incl. the EV subsidiary), Jaguar Land
Rover and Vehicle Financing over all years. Before FY19 the two Indian businesses are one line ('Tata and
other brands vehicles'). After the October 2025 split the CV company files its own results (TMCV).

On the page the table reads as one item per line, e.g.
    I. Commercial Vehicles | 7,015.65 | 7,921.75 | 14,496.06 | 32,932.89 | 54,036.54
columns: this quarter, the previous quarter, the same quarter a year earlier, then year-to-date / full-year
columns. Section A is segment revenue, section B segment results (profit before other income, finance costs,
exceptional items and tax, in Rs crore). The consolidated table is the segment table with the largest
'Revenue from operations' (consolidated >= standalone). Machine-read digits are repaired ('6ll' -> 611,
'{O)' -> (0)); every value keeps its page so it can be checked.

Output (TATA_RAW_DIR/extracted/): financial_segments.csv (one row per quarter x section x segment x column)
and financial_files.csv (status per file). Run with python -I (the PDFs are downloaded files).
"""

import csv
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from common import RAW_DIR, raw_dir  # noqa: E402

SEGMENTS = [   # printed label -> segment (first match wins, lower-cased)
    (r"commercial vehicle", "cv"),
    (r"passenger vehicle", "pv"),
    (r"tata and other brand", "tata_vehicles"),
    (r"jaguar", "jlr"),
    (r"vehicle f[il1]nanc", "vehicle_financing"),
    (r"corporate\s*/?\s*un\s*allocable", "corporate"),
    (r"total segment revenue", "total_segment_revenue"),
    (r"total segment results?", "total_segment_results"),
    (r"^revenue from operations$", "revenue_from_operations"),
]
COLUMNS = ["quarter", "previous_quarter", "same_quarter_last_year"]
NUM = r"\(?-?[\d,lIOo{}\[\]]*\d[\d,lIOo]*(?:\.\d+)?\)?|-"
OUT_FIELDS = ["quarter", "company", "symbol", "section", "segment", "label", "column", "value_crore", "filed_at",
              "source_file", "page"]
FILE_FIELDS = ["source_file", "symbol", "filed_at", "quarter", "status", "page", "revenue_from_operations", "note"]


def quarter_of_filing(filed_at):
    """Results come out 1-2 months after the quarter ends: Jan-Feb -> Q3, Apr-Jun -> Q4, Jul-Sep -> Q1,
    Oct-Dec -> Q2 (financial year April-March)."""
    d = datetime.strptime(filed_at, "%d-%b-%Y %H:%M:%S")
    if d.month <= 3:
        return f"FY{d.year % 100:02d}-Q3"
    if d.month <= 6:
        return f"FY{d.year % 100:02d}-Q4"
    if d.month <= 9:
        return f"FY{(d.year + 1) % 100:02d}-Q1"
    return f"FY{(d.year + 1) % 100:02d}-Q2"


def to_number(tok):
    """'7,015.65' -> 7015.65; '(426.11)' -> -426.11; '-' -> 0; OCR repairs: l/I -> 1, O/o -> 0, { [ -> (."""
    t = tok.strip()
    if t in ("-", "--"):
        return 0.0
    t = t.replace("{", "(").replace("[", "(").replace("}", ")").replace("]", ")")
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").translate(str.maketrans({"l": "1", "I": "1", "O": "0", "o": "0"})).replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None
    v = float(t)
    return -v if neg else v


def segment_of(label):
    lab = " ".join(label.lower().split())
    lab = re.sub(r"^(?:[ivx]+\.|\([a-z]\)|\{[a-z]\}|-)\s*", "", lab).strip(" -:")
    return next((seg for pattern, seg in SEGMENTS if re.search(pattern, lab)), None)


def read_table(lines):
    """[(section, segment, label, [values])] from the lines of one segment page."""
    out, section, i = [], None, 0
    while i < len(lines):
        line = lines[i]
        low = line.lower()
        if "segment revenue" in low:
            section = "revenue"
        elif re.match(r"^b\.?$", low) or "segment results" in low or "segment result" in low:
            section = "results" if section else None
        elif re.search(r"segment assets|^c\.?$", low) and section == "results":
            break
        seg = segment_of(line) if section else None
        if seg and not re.fullmatch(NUM, line):
            values, j = [], i + 1
            while j < len(lines) and re.fullmatch(NUM, lines[j].replace(" ", "")) and len(values) < 6:
                values.append(to_number(lines[j].replace(" ", "")))
                j += 1
            if values and None not in values:
                out.append((section, seg, line, values))
            i = j
            continue
        i += 1
    return out


def page_rows(page, tolerance=3.0):
    """The page rebuilt as rows from word positions: words whose vertical centres are within `tolerance`
    points form one row, read left to right. Works whether or not the table has ruling lines and whatever
    order the PDF stores its text in (some put all labels first, then all numbers)."""
    words = sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows, current, y = [], [], None
    for w in words:
        cy = (w[1] + w[3]) / 2
        if y is not None and abs(cy - y) > tolerance:
            rows.append(sorted(current, key=lambda v: v[0]))
            current = []
        current.append(w)
        y = cy if y is None or not current[:-1] else (y + cy) / 2
    if current:
        rows.append(sorted(current, key=lambda v: v[0]))
    return [[w[4] for w in r] for r in rows]


def read_rows(rows):
    """[(section, segment, label, [values])] from rebuilt rows: label = words before the first number."""
    out, section = [], None
    for words in rows:
        first_num = next((k for k, w in enumerate(words) if re.fullmatch(NUM, w) and k > 0), None)
        label = " ".join(words[:first_num] if first_num is not None else words)
        low = label.lower()
        if "segment revenue" in low:
            section = "revenue"
        elif re.match(r"^b\.?(\s|$)", low) or "segment result" in low:
            section = "results" if section else None
        elif re.search(r"segment assets", low) or re.match(r"^c\.?(\s|$)", low):
            if section == "results":
                break
        seg = segment_of(label) if section else None
        if seg and first_num is not None:
            values = [to_number(w) for w in words[first_num:] if re.fullmatch(NUM, w)]
            if values and None not in values:
                out.append((section, seg, label, values))
    return out


def read_results(path):
    """The consolidated segment table: the one with a Jaguar Land Rover row (before the split, and the PV
    company after it); otherwise (the CV company) the one with the largest revenue from operations."""
    doc = pymupdf.open(path)
    best = None
    for pno, page in enumerate(doc, start=1):
        text = page.get_text()
        if not re.search(r"segment\s+revenue", text, re.I):
            continue
        rows = read_rows(page_rows(page))
        if not rows:
            rows = read_table([ln.strip() for ln in text.splitlines() if ln.strip()])
        if not rows:
            continue
        rev = next((v[0] for sec, seg, _, v in rows if seg == "revenue_from_operations" and sec == "revenue"), None)
        has_jlr = any(seg == "jlr" for _, seg, _, _ in rows)
        key = (has_jlr, rev or 0)
        if best is None or key > best[3]:
            best = (pno, rows, rev, key)
    return best[:3] if best else None


def shift_quarter(q, n):
    idx = int(q[2:4]) * 4 + int(q[-1]) - 1 + n
    return f"FY{idx // 4:02d}-Q{idx % 4 + 1}"


def verified(rows):
    """Each quarter is printed up to three times: in its own report ('quarter'), in the next one ('previous
    quarter') and a year later ('same quarter last year'). A value is kept only when at least two readings
    agree (within 0.5%), and only if plausible: revenue positive, |segment result| below that revenue."""
    groups = {}
    for r in rows:
        offset = {"quarter": 0, "previous_quarter": -1, "same_quarter_last_year": -4}[r["column"]]
        key = (r["symbol"], shift_quarter(r["quarter"], offset), r["section"], r["segment"])
        groups.setdefault(key, []).append(r["value_crore"])
    out = {}
    for key, vals in groups.items():
        best = None
        for v in vals:
            agree = sum(1 for w in vals if abs(w - v) <= 0.005 * abs(v) + 0.6)
            if agree >= 2 and (best is None or agree > best[1]):
                best = (v, agree)
        if best:
            out[key] = best
    keep = []
    for (symbol, quarter, section, segment), (v, agree) in out.items():
        revenue = out.get((symbol, quarter, "revenue", segment), (None,))[0]
        if section == "revenue" and v <= 0:
            continue
        if section == "results" and (revenue is None or abs(v) >= revenue):
            continue
        keep.append({"symbol": symbol, "quarter": quarter, "section": section, "segment": segment,
                     "value_crore": v, "readings_agreeing": agree})
    return keep


def results_files():
    log = RAW_DIR / "nse_filings" / "download_log.csv"
    with log.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            symbol, day, time, kind = r["note"].split()
            if kind != "financial_results":
                continue
            path = RAW_DIR / r["saved_as"]
            if path.suffix.lower() == ".zip":
                folder = path.with_suffix("")
                pdfs = [p for p in folder.glob("*") if p.suffix.lower() == ".pdf"] if folder.exists() else []
                if not pdfs:
                    continue
                path = max(pdfs, key=lambda p: p.stat().st_size)
            yield path, symbol, f"{day} {time}"


def main():
    rows, report = [], []
    for path, symbol, filed_at in results_files():
        quarter = quarter_of_filing(filed_at)
        company = ("Tata Motors (commercial vehicles)" if symbol == "TMCV" else
                   "Tata Motors Passenger Vehicles" if quarter >= "FY26-Q3" else "Tata Motors (before the split)")
        try:
            best = read_results(path)
        except Exception as e:                                   # a damaged file is reported, not fatal
            best, note = None, f"{type(e).__name__}: {e}"[:200]
        else:
            note = ""
        if not best:
            report.append({"source_file": str(path.relative_to(RAW_DIR)), "symbol": symbol, "filed_at": filed_at,
                           "quarter": quarter, "status": "no readable segment table", "note": note})
            continue
        pno, table, rev = best
        for section, seg, label, values in table:
            for col, v in zip(COLUMNS, values):
                rows.append({"quarter": quarter, "company": company, "symbol": symbol, "section": section,
                             "segment": seg, "label": label, "column": col, "value_crore": v, "filed_at": filed_at,
                             "source_file": str(path.relative_to(RAW_DIR)), "page": pno})
        report.append({"source_file": str(path.relative_to(RAW_DIR)), "symbol": symbol, "filed_at": filed_at,
                       "quarter": quarter, "status": "ok", "page": pno, "revenue_from_operations": rev})
    out = raw_dir("extracted")
    for name, fields, data in (("financial_segments.csv", OUT_FIELDS, rows), ("financial_files.csv", FILE_FIELDS, report)):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)
    good = verified(rows)
    with (out / "financial_verified.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["symbol", "quarter", "section", "segment", "value_crore",
                                          "readings_agreeing"])
        w.writeheader()
        w.writerows(sorted(good, key=lambda r: (r["symbol"], r["quarter"], r["section"], r["segment"])))
    print(f"verified values (two readings agree, plausible): {len(good)}")
    ok = sum(1 for r in report if r["status"] == "ok")
    print(f"{len(report)} results files: {ok} with a segment table; {len(rows)} values -> {out}")


if __name__ == "__main__":
    main()
