"""
Tata Motors module — step 2d: revenue and profit by business from the investor presentations (2021+), the
appendix slide "Tata Motors Group Financials", e.g.

    Quarter ended September 30, 2024 | JLR | Tata Commercial Vehicles | Tata Passenger Vehicles | Others* |
    Consolidated | Revenue from operations 71,100 17,288 11,700 1,362 1,01,450 | ... | EBITDA ...

The presentations are digital text (no OCR), so these are the cleanest profit figures. Columns are read
from the slide's own header order; for each kept row (revenue, EBITDA, EBIT, profit before exceptional items
and tax) the business columns are checked against the consolidated column ('adds_up').

Output: TATA_RAW_DIR/extracted/presentation_financials.csv. Run with python -I (downloaded PDFs).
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


def read_page(text):
    t = " ".join(text.split())
    if "Group Financials" not in t:
        return None
    m = re.search(r"Quarter ended ([A-Z][a-z]+ \d{1,2}, \d{4})", t)
    if not m:
        return None
    quarter = fy_quarter(m.group(1))
    head = t[m.end():m.end() + 200]
    cols = sorted(((head.find(name), key) for name, key in BUSINESSES if head.find(name) >= 0))
    cols = [k for _, k in cols]
    if "consolidated" not in cols or len(cols) < 3:
        return None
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


def main():
    rows = []
    for f in sorted((RAW_DIR / "nse_filings" / "files" / "investor_presentation").glob("*")):
        if f.suffix.lower() != ".pdf":
            continue
        try:
            doc = pymupdf.open(f)
        except Exception as e:                                    # a damaged file is reported, not fatal
            print(f"  {f.name}: {type(e).__name__}")
            continue
        for pno, page in enumerate(doc, start=1):
            got = read_page(page.get_text())
            for quarter, business, measure, v, adds in got or []:
                rows.append({"quarter": quarter, "business": business, "measure": measure, "value_crore": v,
                             "adds_up": adds, "source_file": str(f.relative_to(RAW_DIR)), "page": pno})
    out = raw_dir("extracted") / "presentation_financials.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    quarters = sorted({r["quarter"] for r in rows})
    print(f"{len(rows)} values, {len(quarters)} quarters ({quarters[0] if quarters else '-'} .. "
          f"{quarters[-1] if quarters else '-'}) -> {out}")


if __name__ == "__main__":
    main()
