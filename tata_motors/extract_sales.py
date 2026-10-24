"""
Tata Motors module — step 2b: wholesale (dispatches to dealers) from the TABLES in Tata's monthly sales
releases (about 2020 onward; the prose releases of 2015-2019 are read separately, as a cross-check).

A release has up to three tables (total domestic, commercial vehicles, passenger vehicles). Each row is
a segment; the numbers come in pairs, this period then the same period a year earlier, for up to three
blocks: the month, the quarter (at quarter ends) and the financial year (in March):

    M&HCV | 11,030 | 1,601 | 589% | 28,217 | 15,254 | 85% | 58,580 | 75,485 | -22%      (Mar 2021)

The month is the filing month minus one (releases come out on the 1st-3rd). Percentages are ignored.
Which blocks a table has is read from its header (month / 'Q4 FY21' / 'FY21' tokens).

Output (in TATA_RAW_DIR/extracted/):
  wholesale_releases.csv   one row per value: data month, period type and period, this year / a year
                           earlier, segment (mapped) and the label as printed, value, company, source
                           file and filing time; 'label_inferred' when a lost label was filled in from
                           the row's position (only where certain)
  sales_files.csv          one row per release: ok / no table / scanned, rows read, unmapped labels

Every published value is kept, including revised releases and restatements; choosing between them is
step 3. Run with the project's Python in isolated mode (-I): the PDFs are downloaded files.
"""

import csv
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from collect_nse_filings import data_month  # noqa: E402
from common import RAW_DIR, raw_dir  # noqa: E402

# printed label -> segment. First match wins; checked on the lower-cased, space-collapsed label.
SEGMENTS = [
    (r"^total domestic sales", "total_domestic"),
    (r"^m\s*&\s*hcv", "cv_mhcv"),
    (r"^(i\s*)?&\s*lcv|^l\s*&\s*lcv", "cv_ilcv"),        # 'I & LCV' ('I' may be read as a table line)
    (r"^hcv trucks", "cv_hcv_trucks"),
    (r"^ilmcv trucks", "cv_ilmcv_trucks"),
    (r"^passenger( carriers)?$", "cv_passenger_carriers"),
    (r"^scv (cargo|\s*&\s*pick)", "cv_scv_cargo_pickup"),
    (r"^(total )?cv domestic$|^total domestic$", "cv_domestic"),
    (r"^cv (exports|ib)$", "cv_exports"),
    (r"^total cv$", "cv_total"),
    (r"^pv ice$", "pv_domestic_ice"),
    (r"^pv ev$", "pv_domestic_ev"),
    (r"^(total )?pv domest", "pv_domestic"),     # also the typo 'PV Domestci' (2025-26)
    (r"^pv ib$|^pv exports?$", "pv_exports"),
    (r"^(total pv|pv total) \(incl(udes|\.)? ev\)$", "pv_total"),
    (r"^pv total$", "pv_total"),                 # 2026: 'PV Total' with '(includes EV)' on the next line
    (r"^total pv$", "pv_total_as_printed"),      # 2020-21: printed under 'Domestic - Passenger Vehicles'
    (r"^ev\s*\(?\s*ib\s*\+\s*dom", "ev_total"),
    # after the split each company's release opens with its own summary: Domestic Sales / International
    # Business / Total (the company's totals, cross-checked against its detailed rows in step 3)
    (r"^domestic sales$", "company_domestic"),
    (r"^international business$", "company_exports"),
    (r"^total$", "company_total"),
]
MONTH_NAMES = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                           "nov", "dec"], start=1)}
OUT_FIELDS = ["data_month", "period_type", "period", "year_role", "segment", "label", "label_inferred", "value",
              "company", "symbol", "filed_at", "source_file", "page"]
FILE_FIELDS = ["source_file", "symbol", "filed_at", "data_month", "status", "rows", "unmapped", "note"]


def clean(cell):
    return " ".join(str(cell).replace("\n", " ").split()) if cell is not None else ""


def segment_of(label):
    lab = clean(label).lower().replace("’", "'")
    return next((seg for pattern, seg in SEGMENTS if re.search(pattern, lab)), None)


def blocks_in(header_text):
    """Which column blocks the header announces, in printed order: 'month', 'quarter', 'fy'."""
    t = header_text.lower().replace("’", "'").replace("‘", "'")
    found = []
    for m in re.finditer(r"q[1-4]\s*fy\s*'?\d{2}|\bfy\s*'?\d{2}\b|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t):
        tok = m.group(0)
        kind = "quarter" if tok.startswith("q") else "fy" if tok.startswith("fy") else "month"
        if kind not in found:
            found.append(kind)
    if re.search(r"\bq[1-4]\b", t) and "quarter" not in found:          # a cut header: 'Q4' without 'FY20'
        found.append("quarter")
    order = {"month": 0, "quarter": 1, "fy": 2}
    return sorted(found, key=order.get)


def header_periods(header_text):
    """Every period named in the header, in printed order: 'Oct'20' -> 2020-10, 'Q3 FY26' -> FY26-Q3,
    'FY21' -> FY21. Used when their number matches the number of values in each row."""
    t = header_text.lower().replace("’", "'").replace("‘", "'").replace("`", "'")
    t = re.sub(r"[a-z]+\.?\s*'?\s*\d{0,4}\s+vs\.?\s+[a-z]+\.?\s*'?\s*\d{0,4}", " ", t)   # '% change Oct'20 vs Sept'20'
    out = []
    pattern = (r"q([1-4])\s*fy\s*'?(\d{2})|(?<![a-z])fy\s*'?(\d{2})(?!\d)"
               r"|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*['-]?\s*(\d{4}|\d{2})(?!\d)")
    for m in re.finditer(pattern, t):
        if m.group(1):
            out.append(("quarter", f"FY{m.group(2)}-Q{m.group(1)}"))
        elif m.group(3):
            out.append(("fy", f"FY{m.group(3)}"))
        else:
            year = int(m.group(5)) + (2000 if len(m.group(5)) == 2 else 0)
            out.append(("month", f"{year}-{MONTH_NAMES[m.group(4)]:02d}"))
    return out


GROUPED = r"\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})*,\d{3}"     # 1,234,567 (western) or 12,34,567 (Indian)


def numbers_of(cells):
    """Whole numbers in the row, skipping percentages ('1,31,879' -> 131879; '33, 894' -> 33894).
    A number split by the PDF ('1,13,95 6') is joined when the join is a valid grouped number; a grouped
    number that is still invalid ('3,70,37': its last digit fell into the next row) makes the whole row
    unreadable (None) rather than a wrong value."""
    out = []
    for c in cells:
        toks = [t for t in clean(c).replace(", ", ",").split() if "%" not in t]
        merged = []
        for t in toks:
            if (merged and "," in merged[-1] and re.fullmatch(r"[\d,]+", t)
                    and not re.fullmatch(GROUPED, merged[-1]) and re.fullmatch(GROUPED, merged[-1] + t)):
                merged[-1] += t
            else:
                merged.append(t)
        for t in merged:
            if "," in t and not re.fullmatch(GROUPED, t.lstrip("-")):
                return None
            t = t.replace(",", "")
            if re.fullmatch(r"-?\d+", t):
                out.append(int(t))
    return out


def values_with_gaps(cells):
    """Like numbers_of, but a cell printed 'NA' / 'N.A.' / '-' keeps its column (None): April 2021 printed
    'April 2021 | March 2021 | April 2020' with 'NA' under April 2020 (lockdown, nothing sold)."""
    out = []
    for c in cells:
        if clean(c).upper().strip(".") in ("NA", "N.A", "N/A", "-"):
            out.append(None)
            continue
        nums = numbers_of([c])
        if nums is None:
            return None
        out.extend(nums)
    return out


def is_header_row(cells):
    """A second header line ('February 2023 | February 2022'): month names with years only."""
    text = " ".join(clean(c) for c in cells).lower()
    return (bool(re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text))
            and all(1990 <= v <= 2040 for v in (numbers_of(cells) or [])))


def is_data_row(cells):
    """A named row with at least one real-sized number. The rows between 'Category' and the first data row
    are header ('June | June | May' over '22 | 21 | 22' is a header, not a row of values)."""
    nums = numbers_of(cells)
    return bool(label_of(cells)) and (nums is None or any(abs(v) >= 100 for v in nums)) and not is_header_row(cells)


def label_of(cells):
    """The row's name: the text before its first number ('Total Domestic Sales I 49,669 I ...' -> 'Total
    Domestic Sales'); 'I' and '|' are table lines read as text."""
    text = " ".join(clean(c) for c in cells if clean(c))
    text = re.split(r"(?<![A-Za-z])-?\d[\d,]*", text, maxsplit=1)[0]
    return " ".join(w for w in text.split() if w not in ("I", "|", "l")).strip(" :-")


def quarter_of(month):
    """'2023-06' -> ('FY24-Q1'); financial year April-March."""
    y, m = map(int, month.split("-"))
    fy = y + 1 if m >= 4 else y
    return f"FY{fy % 100:02d}-Q{(m - 4) % 12 // 3 + 1}", f"FY{fy % 100:02d}"


def shift_year(period, years):
    if re.fullmatch(r"\d{4}-\d{2}", period):
        return f"{int(period[:4]) + years}{period[4:]}"
    m = re.fullmatch(r"FY(\d{2})(-Q\d)?", period)
    return f"FY{(int(m.group(1)) + years) % 100:02d}{m.group(2) or ''}"


def company_of(symbol, month):
    if month < "2025-10":
        return "Tata Motors (before the split)"
    return {"TMPV": "Tata Motors Passenger Vehicles", "TMCV": "Tata Motors (commercial vehicles)"}.get(symbol, symbol)


def read_release(path, symbol, filed_at):
    month = data_month(filed_at)
    quarter, fy = quarter_of(month)
    doc = pymupdf.open(path)
    if sum(len(p.get_text().strip()) for p in doc) < 300:
        return [], {"status": "no text (scanned image)"}
    out, unmapped, tables_seen = [], set(), 0
    for pno, page in enumerate(doc, start=1):
        for table in page.find_tables().tables:
            rows = [[clean(c) for c in r] for r in table.extract()]
            head = next((i for i, r in enumerate(rows)
                         if any(c.lower() in ("category", "business units/segments", "business units", "segment",
                                              "segments") for c in r)), None)
            if head is None:
                continue
            first_data = next((i for i, r in enumerate(rows[head + 1:], start=head + 1) if is_data_row(r)), len(rows))
            body = rows[first_data:]
            head_rows = rows[head:first_data]
            header = " ".join(" ".join(r) for r in head_rows)
            # the same header in column order (a header spread over rows: 'Oct. 2019' above 'Oct. 2020')
            by_column = " ".join(c for _, c in sorted(((j, c) for r in head_rows for j, c in enumerate(r) if c),
                                                      key=lambda x: x[0]))
            blocks = blocks_in(header)
            periods = header_periods(by_column)
            if not blocks:
                continue
            tables_seen += 1
            data = [r for r in body if (numbers_of(r) is None or numbers_of(r)) and not is_header_row(r)]
            labels = [label_of(r) for r in data]
            segments = [segment_of(lab) for lab in labels]
            cv_detail = any(s in ("cv_mhcv", "cv_ilcv", "cv_hcv_trucks", "cv_ilmcv_trucks", "cv_passenger_carriers",
                                  "cv_scv_cargo_pickup", "cv_exports", "cv_total") for s in segments)
            for i, (r, label) in enumerate(zip(data, labels)):
                values = numbers_of(r)
                segment, inferred = segments[i], False
                if not label and i + 1 < len(labels) and segments[i + 1] == "pv_exports":
                    segment, label, inferred = "pv_domestic", "(lost) -> PV domestic", True   # Jul 2023
                if segment == "cv_domestic" and not cv_detail:
                    segment = "total_domestic"         # 'Total Domestic (Sales)' alone in its table: the company total
                if segment is None:
                    unmapped.add(label or "(no label)")
                    continue
                if values is None:
                    unmapped.add(f"{label}: a number is broken in the PDF (row left out)")
                    continue
                common = {"data_month": month, "segment": segment, "label": label, "label_inferred": inferred,
                          "company": company_of(symbol, month), "symbol": symbol, "filed_at": filed_at,
                          "source_file": str(Path(path).relative_to(RAW_DIR)), "page": pno}
                gapped = values_with_gaps(r)
                if len(periods) != len(values) and gapped is not None and len(periods) == len(gapped):
                    values = gapped                    # an 'NA' column: keep every value in its own column
                if len(periods) == len(values):
                    # the header names each column exactly (e.g. Oct'20 | Sep'20 | Oct'19, or June 22 | June 21 |
                    # May 22 | Q1 FY23 | Q1 FY22 | Q4 FY22): always preferred over the this-year / last-year pairs
                    for (ptype, period), v in zip(periods, values):
                        if v is None:
                            continue
                        role = ("current" if period in (month, quarter, fy) else
                                "prior_year" if period in (shift_year(month, -1), shift_year(quarter, -1),
                                                           shift_year(fy, -1)) else "other")
                        out.append({**common, "period_type": ptype, "period": period, "year_role": role, "value": v})
                    continue
                if len(values) != 2 * len(blocks) or re.search(r"m-[o0]-m|q-[o0]-q|previous", header.lower()):
                    # pairs are only safe when the header has no previous-month / previous-quarter columns
                    unmapped.add(f"{label}: {len(values)} numbers for {'/'.join(blocks)}")
                    continue
                for b, block in enumerate(blocks):
                    period = {"month": month, "quarter": quarter, "fy": fy}[block]
                    for k, role in enumerate(("current", "prior_year")):
                        out.append({"data_month": month, "period_type": block,
                                    "period": period if role == "current" else shift_year(period, -1),
                                    "year_role": role, "segment": segment, "label": label,
                                    "label_inferred": inferred, "value": values[2 * b + k],
                                    "company": company_of(symbol, month), "symbol": symbol, "filed_at": filed_at,
                                    "source_file": str(Path(path).relative_to(RAW_DIR)), "page": pno})
    status = "ok" if out else ("no table" if not tables_seen else "tables not understood")
    return out, {"status": status, "unmapped": "; ".join(sorted(unmapped))}


def releases():
    """(pdf path, symbol, filed_at) for every downloaded sales release (ZIPs were unpacked next to them)."""
    log = RAW_DIR / "nse_filings" / "download_log.csv"
    with log.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            symbol, day, time, kind = r["note"].split()
            if kind != "sales_release":
                continue
            path = RAW_DIR / r["saved_as"]
            if path.suffix.lower() == ".zip":
                folder = path.with_suffix("")
                pdfs = sorted(p for p in folder.glob("*") if p.suffix.lower() == ".pdf") if folder.exists() else []
                if not pdfs:
                    continue
                path = pdfs[0]
            yield path, symbol, f"{day} {time}"


def main():
    rows, report = [], []
    for path, symbol, filed_at in releases():
        try:
            got, info = read_release(path, symbol, filed_at)
        except Exception as e:                                   # a damaged file is reported, not fatal
            got, info = [], {"status": "error", "note": f"{type(e).__name__}: {e}"[:200]}
        rows += got
        report.append({"source_file": str(path.relative_to(RAW_DIR)), "symbol": symbol, "filed_at": filed_at,
                       "data_month": data_month(filed_at), "rows": len(got), **info})
    out = raw_dir("extracted")
    for name, fields, data in (("wholesale_releases.csv", OUT_FIELDS, rows), ("sales_files.csv", FILE_FIELDS, report)):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)
    statuses = {}
    for r in report:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    print(f"{len(report)} releases: {statuses}; {len(rows)} values -> {out}")


if __name__ == "__main__":
    main()
