"""
Tata Motors module — step 2a: production, domestic sales and exports by SIAM category / model group,
from Tata's SIAM reports filed with NSE (monthly April 2015 - March 2020, quarterly after).

Each report is one table: Category | Vehicle Model | Production | Domestic Sales | Exports, every measure
for the same period a year earlier and for this period, e.g.

    Micro | NANO | 1368 | 903 | 1374 | 1004 | 50 | 69          (DEC 2015, DEC 2016 for each measure)

Output (in TATA_RAW_DIR/extracted/):
  siam_model_groups.csv   one row per report x category x measure x year: period, category, models,
                          measure, value, which column it came from and the source file
  siam_files.csv          one row per file: ok / no text (scanned) / no table found, rows read

Nothing is filled in or guessed: a file that can't be read is listed as such. Whether a SIAM category
counts as passenger or commercial is kept in SEGMENT (checked against the sales releases in step 3).
Run it with the project's Python in isolated mode (-I): the PDFs are downloaded files.
"""

import csv
import difflib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from common import RAW_DIR, raw_dir  # noqa: E402

MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV",
                                      "DEC"], start=1)}
MEASURES = ("production", "domestic_sales", "exports")
# SIAM category -> segment as Tata reports it (passenger vs commercial). V1 (Venture, later Magic Express)
# and V2 (Magic) are vans / passenger carriers that Tata counts in COMMERCIAL vehicles: checked against the
# prose releases, whose PV is lower and CV higher than SIAM-with-V1-as-PV by exactly the V1 row (e.g. 2016-07
# to 2016-11 by 12-31 units; April 2019 by 523 = V1 domestic sales that month).
SEGMENT = {"Micro": "PV", "Mini": "PV", "Compact": "PV", "Super Compact": "PV", "Mid-Size": "PV",
           "Executive": "PV", "Premium": "PV", "Luxury": "PV", "UV1": "PV", "UV2": "PV", "UV3": "PV",
           "UVC": "PV", "V1": "CV", "V2": "CV"}
PV_CATEGORIES = ["Super Compact", "Mid-Size", "Executive", "Premium", "Luxury", "Compact", "Micro", "Mini",
                 "UVC", "UV1", "UV2", "UV3", "V1", "V2"]
OUT_FIELDS = ["period_type", "period", "period_start", "year_role", "column_label", "category", "category_raw",
              "segment", "models", "measure", "value", "text_quality", "source_file", "page"]
FILE_FIELDS = ["source_file", "status", "period_type", "period", "rows", "text_quality", "rows_skipped", "note"]
SKIP_FIELDS = ["source_file", "page", "period", "category_raw", "models", "values", "reason"]
SKIPPED = []                                                    # rows that could not be read, with the reason
PERIOD_LABEL = r"[A-Z]{3,9}\.?(?:\s*[-–]\s*[A-Z]{3,9}\.?)?\s*\d{4}"      # 'DEC 2016', 'JULY - SEPT 2020'


V1_CV_FROM = "2016-07"   # Tata counted V1 (Venture) as PV up to June 2016 and as CV from July 2016: the
                         # prose releases match SIAM to the unit under this rule (and are off by the V1 row
                         # otherwise: 2015-03 to 2016-06 by 27-80 units the other way)


def segment_of(category, period=None):
    if category == "V1" and period and re.fullmatch(r"\d{4}-\d{2}", period) and period < V1_CV_FROM:
        return "PV"
    if category in SEGMENT:
        return SEGMENT[category]
    if category == "TATA-JLR":                       # Jaguar Land Rover row (2016): not Tata's own PV or CV
        return "JLR"
    if re.match(r"^[NM]\d", category):              # N1/N2/N3 goods, M2/M3 buses
        return "CV"
    return "?"


CV_CODE = r"[NM][123]-[A-G]\d(\([a-e]\))?"              # e.g. N3-B1(a), M2-A1, M3-D1 (newer bus classes)


def canonical_category(raw):
    """(category, was_changed). Some PDFs carry a machine-read (OCR) text layer: 'NJ- B1(a)' is N3-B1(a),
    'MJ-A2' is M3-A2, 'N3- 81(a)' is N3-B1(a), and letters of the model column can stick to the category
    ('Compact Z', 'UV2 SA'). A label that can't be repaired is returned unchanged (fixed later by models)."""
    s = raw.strip()
    if s.upper().replace(" ", "") == "TATA-JLR":
        return "TATA-JLR", False
    code = re.sub(r"[^A-Za-z0-9()]", "", s).upper()
    m = re.search(r"([NM])([123J])([A-G8])(\d)(\([A-E]\))?", code)
    if m:
        cat = (f"{m.group(1)}{'3' if m.group(2) == 'J' else m.group(2)}-"
               f"{'B' if m.group(3) == '8' else m.group(3)}{m.group(4)}{(m.group(5) or '').lower()}")
        plain = re.sub(r"\s+", "", s)
        return cat, plain.lower() != cat.lower()
    for c in PV_CATEGORIES:
        if re.search(rf"(?<![A-Za-z]){re.escape(c)}(?![A-Za-z0-9])", s, flags=re.I):
            return c, s != c
    if re.fullmatch(r"\W*V3|UVJ", s):                 # '~V3' / 'UVJ': UV3 with a letter lost or misread
        return "UV3", True
    return s, False


def is_category(cat):
    return cat in SEGMENT or cat == "TATA-JLR" or bool(re.fullmatch(CV_CODE, cat))


def looks_like_category(line):
    """A short line that starts like a CV code even when the OCR mangled it ('N~· .A1')."""
    return len(line) <= 14 and bool(re.match(r"^\W*[NM]\W*[\w~]{0,2}\W*[A-G8]?\d", line))


def clean(cell):
    return " ".join(str(cell).split()) if cell is not None else ""


def numbers_in(cells):
    """All whole numbers in these cells, in order ('1,374' -> 1374; '33, 894' -> 33894). None if any cell
    holds something that is not a number (e.g. OCR letters)."""
    out = []
    for c in cells:
        s = clean(c).replace(", ", ",")
        for tok in s.split():
            tok = tok.replace(",", "")
            if tok in ("-", "--"):
                out.append(0)
            elif re.fullmatch(r"\d+", tok):
                out.append(int(tok))
            else:
                return None
    return out


def period_of(labels):
    """('month' | 'quarter', 'YYYY-MM' | 'FYyy-Qn', start 'YYYY-MM-01') for the CURRENT period, read from
    the last column label (e.g. 'DEC 2016', 'OCT - DEC 2025', 'JULY - SEPT 2020')."""
    lab = labels[-1].upper()
    q = re.search(r"([A-Z]{3})[A-Z]*\.?\s*[-–]\s*([A-Z]{3})[A-Z]*\.?\s*(\d{4})", lab)
    if q and q.group(1) in MONTHS and q.group(2) in MONTHS:
        m1, year = MONTHS[q.group(1)], int(q.group(3))
        start_year = year if MONTHS[q.group(2)] >= m1 else year - 1
        fy = start_year + 1 if m1 >= 4 else start_year
        return "quarter", f"FY{fy % 100:02d}-Q{ {4: 1, 7: 2, 10: 3, 1: 4}.get(m1) }", f"{start_year}-{m1:02d}-01"
    m = re.search(r"([A-Z]{3})[A-Z]*\.?\W*(\d{4})", lab)
    if m and m.group(1) in MONTHS:
        return "month", f"{m.group(2)}-{MONTHS[m.group(1)]:02d}", f"{m.group(2)}-{MONTHS[m.group(1)]:02d}-01"
    return None, None, None


def records_from_tables(page):
    """(labels, [(category_raw, models, values)]) from the page's ruled table, or None."""
    for table in page.find_tables().tables:
        rows = [[clean(c) for c in r] for r in table.extract()]
        head = next((i for i, r in enumerate(rows) if r and r[0].lower().startswith("category")), None)
        if head is None or head + 1 >= len(rows):
            continue
        labels = re.findall(PERIOD_LABEL, re.sub(r"['’`]", "", " ".join(rows[head + 1]).upper()))
        recs = [(r[0], r[1] if len(r) > 1 else "", numbers_in(r[2:])) for r in rows[head + 2:] if r and r[0]]
        if len(labels) == 6 and recs:
            return labels, recs
    return None


def records_from_text(page):
    """Fallback for a table without ruling lines (e.g. May 2018): one item per text line; a category line
    starts a record, number-only lines are its values, other lines are model names."""
    lines = [clean(x) for x in page.get_text().splitlines() if clean(x)]
    head = next((i for i, x in enumerate(lines) if x.lower() == "vehicle model"), None)
    if head is None:
        return None
    labels, i = [], head + 1
    while i < len(lines) and len(labels) < 6 and re.fullmatch(PERIOD_LABEL, re.sub(r"['’`]", "", lines[i].upper())):
        labels.append(re.sub(r"['’`]", "", lines[i].upper()))
        i += 1
    if len(labels) != 6:
        return None
    recs, cur = [], None
    for x in lines[i:]:
        if x.lower().startswith("note"):
            break
        cat, _ = canonical_category(x)
        if is_category(cat) or looks_like_category(x):
            if cur:
                recs.append(cur)
            cur = [x, "", []]
        elif cur is not None and re.fullmatch(r"[\d,]+", x):
            cur[2].append(int(x.replace(",", "")))
        elif cur is not None:
            cur[1] = (cur[1] + " " + x).strip()
    if cur:
        recs.append(cur)
    return labels, [tuple(r) for r in recs] if recs else None


def read_report(path):
    doc = pymupdf.open(path)
    if sum(len(p.get_text().strip()) for p in doc) < 300:
        return [], {"status": "no text (scanned image)"}
    out, info = [], {"status": "no table found"}
    for pno, page in enumerate(doc, start=1):
        # both readers; keep the one that reads more complete rows (the ruled-table reader can mix up
        # cells in some OCR files, e.g. April 2019, where the line-by-line reader is right)
        found = [c for c in (records_from_tables(page), records_from_text(page)) if c and c[1]]
        if not found:
            continue
        labels, recs = max(found, key=lambda c: sum(1 for _, _, v in c[1] if v and len(v) == 6))
        recs = [r for r in recs if not r[0].lower().startswith("note")]
        ptype, period, start = period_of(labels)
        if not period:
            info = {"status": "period not understood", "note": labels[-1]}
            continue
        skipped, ocr = 0, False
        for raw, models, values in recs:
            category, changed = canonical_category(raw)
            ocr |= changed
            if values is None or len(values) != 6:
                skipped += 1
                SKIPPED.append({"source_file": str(Path(path).relative_to(RAW_DIR)), "page": pno, "period": period,
                                "category_raw": raw, "models": models,
                                "values": "unreadable" if values is None else " ".join(map(str, values)),
                                "reason": "not a number" if values is None else f"{len(values)} numbers, expected 6"})
                continue
            for k, (measure, role) in enumerate((m, y) for m in MEASURES for y in ("prior_year", "current")):
                out.append({"period_type": ptype, "period": period, "period_start": start, "year_role": role,
                            "column_label": labels[k], "category": category, "category_raw": raw,
                            "segment": segment_of(category, period), "models": models, "measure": measure,
                            "value": values[k], "source_file": str(Path(path).relative_to(RAW_DIR)), "page": pno})
        quality = "ocr_noise" if ocr or skipped else "clean"
        for r in out:
            if r["page"] == pno and r["source_file"] == str(Path(path).relative_to(RAW_DIR)):
                r["text_quality"] = quality
        info = {"status": "ok", "period_type": ptype, "period": period, "text_quality": quality,
                "rows_skipped": skipped}
    return out, info


def models_key(models):
    return re.sub(r"[^A-Z0-9]", "", models.upper())


def repair_by_models(rows):
    """A category the label rules could not repair takes the category that the same model list has in the
    clean reports (closest match, at least 80% alike). It stays flagged as ocr_noise."""
    known = {}
    for r in rows:
        if r["text_quality"] == "clean" and is_category(r["category"]):
            known.setdefault(models_key(r["models"]), r["category"])
    fixed = {}
    for r in rows:
        if is_category(r["category"]):
            continue
        key = models_key(r["models"])
        if len(key) < 6:                                  # too little to recognise a model list
            continue
        match = difflib.get_close_matches(key, [k for k in known if len(k) >= 6], n=1, cutoff=0.8)
        if match:
            fixed[r["category_raw"]] = known[match[0]]
            r["category"], r["segment"] = known[match[0]], segment_of(known[match[0]], r["period"])
    return fixed


def main():
    files = sorted(p for p in (RAW_DIR / "nse_filings" / "files" / "siam_report").rglob("*")
                   if p.suffix.lower() == ".pdf")
    rows, report = [], []
    for f in files:
        try:
            got, info = read_report(f)
        except Exception as e:                            # a damaged file is reported, not fatal
            got, info = [], {"status": "error", "note": f"{type(e).__name__}: {e}"[:200]}
        rows += got
        report.append({"source_file": str(f.relative_to(RAW_DIR)), "rows": len(got), **info})
    fixed = repair_by_models(rows)
    if fixed:
        print("categories repaired from their model lists:", fixed)
    unknown = sorted({r["category_raw"] for r in rows if not is_category(r["category"])})
    if unknown:
        print("categories still unknown (kept, segment '?'):", unknown)
    out = raw_dir("extracted")
    for name, fields, data in (("siam_model_groups.csv", OUT_FIELDS, rows), ("siam_files.csv", FILE_FIELDS, report),
                               ("siam_skipped_rows.csv", SKIP_FIELDS, SKIPPED)):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)
    statuses = {}
    for r in report:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    print(f"{len(files)} SIAM files: {statuses}; {len(rows)} values -> {out}")


if __name__ == "__main__":
    main()
