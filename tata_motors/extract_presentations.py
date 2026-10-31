"""
Tata Motors module — step 2d: revenue and profit by business from the investor presentations (2021+), the
appendix slide "Tata Motors Group Financials", e.g.

    Quarter ended September 30, 2024 | JLR | Tata Commercial Vehicles | Tata Passenger Vehicles | Others* |
    Consolidated | Revenue from operations 71,100 17,288 11,700 1,362 1,01,450 | ... | EBITDA ...

The presentations are digital text (no OCR), so these are the cleanest profit figures. Columns are read
from the slide's own header order; for each kept row (revenue, EBITDA, EBIT, profit before exceptional items
and tax) the business columns are checked against the consolidated column ('adds_up').

After the October 2025 split the commercial vehicle company (TMCV, files TMLCOMMERCIAL_*) has its own decks
without that slide. Their "P&L Details" slides give several quarters side by side, e.g.

    P&L Details Commercial Vehicles Segment | Q2 FY25 Q1 FY26 Q2 FY26 H1 FY25 H1 FY26 Q2 vs Q2 YoY ... |
    Revenue from operations 17,237 17,008 18,370 35,073 ... | EBITDA ... | Depreciation and amortization ...

  'Commercial Vehicles Segment'                     -> business cv (same basis as the old group CV column)
  'Standalone including Joint operations ...'       -> cv_standalone (TMCV's headline basis from 2026)
  'Tata Motors Limited Consolidated'                -> cv_consolidated
The quarter columns are the leading 'Qn FYyy' headers; the H1 / FY / YoY columns after them are not kept.
'adds_up' there = the slide's own arithmetic: EBITDA + depreciation (+ share of associates) = EBIT.

The same slides list the costs between revenue and EBITDA (materials, staff, other expenses, product development,
realised exchange gain / loss, plus grant income). They are read per business and quarter and checked: revenue +
grant + cost lines = the EBITDA printed on the slide (within 0.5% of revenue).

Output: TATA_RAW_DIR/extracted/presentation_financials.csv, presentation_costs.csv and presentation_files.csv
(every deck opened and what was read from it, for the document list). Run with python -I
(downloaded PDFs).
"""

import csv
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from common import RAW_DIR, raw_dir  # noqa: E402

BUSINESSES = [("JLR", "jlr"), ("Tata Commercial Vehicles", "cv"), ("Tata Passenger Vehicles", "pv"),
              ("Others", "others"), ("Consolidated", "consolidated")]
ROWS = [("Revenue from operations", "revenue"), ("EBITDA", "ebitda"), ("EBIT", "ebit"),
        ("Profit before exceptional items and tax", "pbt_bei"), ("PBT (bei)", "pbt_bei")]
NUM = r"\(?-?\d{1,3}(?:,\d{2,3})*(?:\.\d+)?\)?|-"
FIELDS = ["quarter", "business", "measure", "value_crore", "adds_up", "source_file", "page"]


def fy_quarter(date_text):
    d = datetime.strptime(re.sub(r"\s+", " ", date_text.replace(",", "")).strip(), "%B %d %Y")
    fy = d.year + 1 if d.month >= 4 else d.year
    return f"FY{fy % 100:02d}-Q{(d.month - 4) % 12 // 3 + 1}"


def value(tok):
    if tok == "-":
        return 0.0
    neg = tok.startswith("(") and tok.endswith(")")
    v = float(tok.strip("()").replace(",", ""))
    return -v if neg else v


def group_header(t):
    """Group Financials slide -> (quarter, business columns in slide order, text after the header) or None."""
    if "Group Financials" not in t:
        return None
    m = re.search(r"Quarter ended ([A-Z][a-z]+ \d{1,2}, \d{4})", t)
    if not m:
        return None
    head = t[m.end():m.end() + 200]
    cols = [k for _, k in sorted((head.find(name), key) for name, key in BUSINESSES if head.find(name) >= 0)]
    if "consolidated" not in cols or len(cols) < 3:
        return None
    return fy_quarter(m.group(1)), cols, t[m.end():]


def read_page(text):
    t = " ".join(text.split())
    head = group_header(t)
    if head is None:
        return None
    quarter, cols, _ = head
    out = []
    for label, key in ROWS:
        r = re.search(rf"(?<![A-Za-z]){re.escape(label)}(?![A-Za-z])\s+((?:(?:{NUM})\s+){{{len(cols) - 1}}}(?:{NUM}))", t)
        if not r or any(o[1] == key for o in out):
            continue
        vals = [value(x) for x in re.findall(NUM, r.group(1))][:len(cols)]
        if len(vals) != len(cols):
            continue
        parts = dict(zip(cols, vals))
        total = sum(v for k, v in parts.items() if k != "consolidated")
        adds = abs(total - parts["consolidated"]) <= max(5.0, 0.01 * abs(parts["consolidated"]))
        out += [(quarter, k, key, v, adds) for k, v in parts.items()]
    return out


PL_BASES = [(r"Commercial Vehicles Segment", "cv"), (r"Standalone including Joint operations", "cv_standalone"),
            (r"Tata Motors Limited Consolidated", "cv_consolidated")]
PL_ROWS = [("Revenue from operations", "revenue"), ("EBITDA", "ebitda"), ("EBIT", "ebit"), ("PBT (bei)", "pbt_bei")]
PL_CHECK = [("Depreciation and amortization", "da"),
            ("(?:Share of profit / loss of|Profit / \\(loss\\) from) equity accounted investees", "investees")]


def pl_row(t, label, n):
    """The first n numbers after a row label (None when the row is missing or shorter)."""
    r = re.search(rf"(?<![A-Za-z]){label}(?![A-Za-z])[^0-9(\-]*?((?:(?:{NUM})\s+){{{n - 1}}}(?:{NUM}))(?![\d,.])", t)
    return [value(x) for x in re.findall(NUM, r.group(1))][:n] if r else None


def pl_header(t):
    """TMCV 'P&L Details' slide -> (business, quarter columns, text from the first row) or None."""
    if "P&L Details" not in t:
        return None
    start = t.find("P&L Details")
    business = next((key for pat, key in PL_BASES if re.search(pat, t[start:start + 160])), None)
    head_end = t.find("Revenue from operations", start)
    if business is None or head_end < 0:
        return None                                          # unknown basis, or the table is an image
    quarters = []
    for m in re.finditer(r"(Q[1-4]|H[12]|YTD|9M)?\s*FY\s?(\d{2})(?!\d)", t[start:head_end]):
        if m.group(1) is None or not m.group(1).startswith("Q"):
            break                                            # quarter columns come first, then H1 / FY / YoY
        quarters.append(f"FY{m.group(2)}-Q{m.group(1)[1]}")
    return (business, quarters, t[head_end:]) if quarters else None


def read_pl_page(text):
    """TMCV 'P&L Details' slide -> [(quarter, business, measure, value, adds_up)]; None if it is not one."""
    t = " ".join(text.split())
    head = pl_header(t)
    if head is None:
        return None
    business, quarters, body = head
    n = len(quarters)
    rows = {key: pl_row(body, re.escape(label), n) for label, key in PL_ROWS}
    rows.update({key: pl_row(body, label, n) for label, key in PL_CHECK})
    if rows["ebitda"] is None or rows["ebit"] is None or rows["da"] is None:
        return None
    out = []
    for i, q in enumerate(quarters):
        expected = rows["ebitda"][i] + rows["da"][i] + (rows["investees"][i] if rows["investees"] else 0)
        adds = abs(expected - rows["ebit"][i]) <= max(3.0, 0.005 * abs(rows["ebit"][i]))
        out += [(q, business, key, rows[key][i], adds) for _, key in PL_ROWS if rows[key] is not None]
    return out


# the lines between revenue and EBITDA (costs are printed negative, in brackets)
COST_ROWS = [("revenue", r"Revenue from operations"), ("grant", r"Grant income\s*/\s*incentives"),
             ("materials", r"Cost of materials consumed"), ("employee", r"Employee benefit expenses"),
             ("other", r"Other expenses(?: \(net\))?"), ("product_dev", r"Product development and engineering expenses"),
             ("fx", r"Exchange gain\s*/?\s*\(?loss\)?\s*\(realized\)"), ("ebitda", r"EBITDA")]
COST_FIELDS = ["quarter", "business"] + [k for k, _ in COST_ROWS] + ["adds_up", "source_file", "page"]
FILE_FIELDS = ["source_file", "symbol", "filed_at", "quarter", "status", "note"]


def read_costs(text, tmcv=False):
    """Cost lines of a Group Financials slide (one quarter, every business) or a TMCV 'P&L Details' slide (one
    business, several quarters) -> [{quarter, business, revenue, ..., ebitda, adds_up}]. adds_up: revenue + grant
    + costs + realised exchange = the EBITDA printed, within 0.5% of revenue; None when a main line is missing."""
    t = " ".join(text.split())
    if tmcv:
        head = pl_header(t)
        if head is None:
            return []
        business, quarters, body = head
        cells = [(q, business) for q in quarters]
    else:
        head = group_header(t)
        if head is None:
            return []
        quarter, cols, body = head
        cells = [(quarter, b) for b in cols]
    lines = {key: pl_row(body, label, len(cells)) for key, label in COST_ROWS}
    out = []
    for i, (q, b) in enumerate(cells):
        v = {key: (lines[key][i] if lines[key] else None) for key, _ in COST_ROWS}
        needed = ("revenue", "materials", "employee", "other", "ebitda")
        adds = None
        if all(v[k] is not None for k in needed):
            total = sum(v[k] or 0 for k in ("revenue", "grant", "materials", "employee", "other", "product_dev", "fx"))
            adds = abs(total - v["ebitda"]) <= max(3.0, 0.005 * abs(v["revenue"]))
        out.append({"quarter": q, "business": b, **v, "adds_up": adds})
    return out


def write(rows, name, fields):
    out = raw_dir("extracted") / name
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return out


def main():
    rows, costs, files = [], [], []
    for f in sorted((RAW_DIR / "nse_filings" / "files" / "investor_presentation").glob("*")):
        if f.suffix.lower() != ".pdf":
            continue
        tmcv = f.name.startswith("TMLCOMMERCIAL_")              # the commercial vehicle company after the split
        stamp = re.search(r"_(\d{14})_", f.name)              # NSE file names carry the filing time, ddmmyyyyHHMMSS
        filed = (datetime.strptime(stamp.group(1), "%d%m%Y%H%M%S").strftime("%d-%b-%Y %H:%M:%S") if stamp else "")
        entry = {"source_file": str(f.relative_to(RAW_DIR)), "symbol": "TMCV" if tmcv else "TMPV", "filed_at": filed,
                 "quarter": "", "status": "damaged", "note": ""}
        files.append(entry)
        try:
            doc = pymupdf.open(f)
        except Exception as e:                                    # a damaged file is reported, not fatal
            print(f"  {f.name}: {type(e).__name__}")
            entry["note"] = type(e).__name__
            continue
        before, before_costs = len(rows), len(costs)
        for pno, page in enumerate(doc, start=1):
            text = page.get_text()
            got = read_pl_page(text) if tmcv else read_page(text)
            for quarter, business, measure, v, adds in got or []:
                rows.append({"quarter": quarter, "business": business, "measure": measure, "value_crore": v,
                             "adds_up": adds, "source_file": str(f.relative_to(RAW_DIR)), "page": pno})
            costs += [{**c, "source_file": str(f.relative_to(RAW_DIR)), "page": pno} for c in read_costs(text, tmcv)]
        got = rows[before:]
        own = sorted({r["quarter"] for r in got}, key=lambda q: q[2:4] + q[-1])
        entry.update(quarter=own[-1] if own else "", status="ok" if got else "no financial table",
                     note=f"{len(got)} values, {len(costs) - before_costs} cost rows" if got else "")
    write(files, "presentation_files.csv", FILE_FIELDS)
    out = write(rows, "presentation_financials.csv", FIELDS)
    quarters = sorted({r["quarter"] for r in rows})
    print(f"{len(rows)} values, {len(quarters)} quarters ({quarters[0] if quarters else '-'} .. "
          f"{quarters[-1] if quarters else '-'}) -> {out}")
    out = write(costs, "presentation_costs.csv", COST_FIELDS)
    print(f"{len(costs)} cost rows ({sum(c['adds_up'] is True for c in costs)} add up to the printed EBITDA, "
          f"{sum(c['adds_up'] is False for c in costs)} do not) -> {out}")


if __name__ == "__main__":
    main()
