"""
Tata Motors module — VAHAN registrations (vehicles registered by customers, all makers), from the reports the
user exports by hand from https://analytics.parivahan.gov.in/analytics/vahanpublicreport (a CAPTCHA per
report, so they are not downloaded by script): Y-axis Maker, X-axis Month wise, one financial year and one
Category Group per file, all states.

Every .xlsx in TATA_RAW_DIR/vahan/ is read. What a file holds comes from the title INSIDE it ("Category Group
(Four Wheeler) Wise Maker and Month Wise Data for All State (2025-2026)"), never from its name. Checks:
  * each maker's months add up to its Total column
  * months outside the financial year are empty
  * the month the file was saved in, and later ones, are dropped (a month still running is not a month)
  * two files for the same group and year: the newer one is used, the other listed as a duplicate

Makers are grouped into companies by the rules in COMPANIES (first match wins; e.g. Tata = TATA MOTORS
PASSENGER VEHICLES + TATA PASSENGER ELECTRIC MOBILITY + TATA MOTORS LTD, its name before the 2025 split and
the CV company after it). Makers no rule matches keep their own name. Jaguar Land Rover is shown on its own.

Output (TATA_RAW_DIR/extracted/): vahan_registrations.csv (category group, maker as printed, company, month,
units, file) and vahan_files.csv (one row per file: group, year, status, checks, sha256). Run with python -I.
"""

import csv
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openpyxl  # noqa: E402

from common import RAW_DIR, raw_dir, sha256  # noqa: E402

# (company, rule on the maker name as printed): first match wins
COMPANIES = [
    ("Tata Motors", r"^TATA (MOTORS( PASSENGER VEHICLES)? LTD|PASSENGER ELECTRIC MOBILITY)"),
    ("Maruti Suzuki", r"^MARUTI (SUZUKI|UDYOG)"),
    ("Mahindra", r"^MAHINDRA (& MAHINDRA LIMITED(?! \((TRACTOR|SWARAJ))|ELECTRIC|REVA|LAST MILE)"),   # not tractors
    ("Hyundai", r"^HYUNDAI MOTOR"),
    ("Toyota", r"^TOYOTA"),
    ("Kia", r"^KIA "),
    ("Skoda-Volkswagen", r"^(SKODA|VOLKSWAGEN|AUDI)"),
    ("MG (Morris Garages)", r"MG MOTOR"),
    ("Honda", r"^HONDA CARS"),
    ("Renault", r"^RENAULT INDIA"),
    ("Nissan", r"^NISSAN"),
    ("Renault-Nissan joint plant", r"^RENAULT NISSAN"),
    ("Mercedes-Benz", r"^MERCEDES"),
    ("BMW", r"^BMW"),
    ("Stellantis (Jeep, Citroen)", r"^(STELLANTIS|FCA |FIAT )"),
    ("Jaguar Land Rover", r"^JAGUAR LAND ROVER"),
    ("Force Motors", r"^FORCE MOTORS"),
    ("BYD", r"^BYD"),
    ("Ford", r"^FORD"),
    ("Volvo Cars", r"^VOLVO( AUTO|$)"),
    ("Ashok Leyland", r"^ASHOK LEYLAND"),
    ("VECV (Volvo Eicher)", r"^(VE COMMERCIAL|EICHER MOTORS)"),
    ("Daimler (BharatBenz)", r"^DAIMLER INDIA"),
    ("SML Isuzu", r"^SML "),
    ("Isuzu", r"^ISUZU"),
    ("Piaggio", r"^PIAGGIO"),
    ("Bajaj", r"^BAJAJ AUTO"),
]
TITLE = re.compile(r"Category Group \((?P<group>.+?)\) Wise Maker and Month Wise Data for (?P<scope>.+?) "
                   r"\((?P<y1>\d{4})-(?P<y2>\d{4})\)")
FIELDS = ["category_group", "maker", "company", "month", "units", "source_file"]
FILE_FIELDS = ["source_file", "category_group", "financial_year", "scope", "status", "makers", "months_kept",
               "rows_not_adding_up", "note", "saved_at", "sha256"]


def company_of(maker):
    name = " ".join(maker.upper().split())
    return next((c for c, rule in COMPANIES if re.search(rule, name)), maker.strip())


def read_file(path):
    """(rows, info) for one exported report."""
    saved = datetime.fromtimestamp(path.stat().st_mtime)
    shown = path.relative_to(RAW_DIR) if path.is_relative_to(RAW_DIR) else path.name   # also a file not filed yet
    info = {"source_file": str(shown), "saved_at": saved.strftime("%Y-%m-%d %H:%M"),
            "sha256": sha256(path), "rows_not_adding_up": 0}
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        cells = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()                                   # read-only mode keeps the file open (Windows: can't be moved)
    title = next((str(c[0]) for c in cells[:5] if c and c[0] and TITLE.search(str(c[0]))), None)
    if not title:
        return [], {**info, "status": "not a maker x month report", "note": "title not recognised"}
    t = TITLE.search(title)
    y1, y2 = int(t["y1"]), int(t["y2"])
    info.update(category_group=t["group"], financial_year=f"FY{y1}-{str(y2)[2:]}", scope=t["scope"])
    head = next((i for i, c in enumerate(cells) if c and str(c[0]).strip() == "Maker"), None)
    if head is None:
        return [], {**info, "status": "no Maker column", "note": ""}
    header = [str(h).strip() if h is not None else "" for h in cells[head]]
    total_col = header.index("Total") if "Total" in header else None
    months = {}
    for j, h in enumerate(header):
        try:
            months[j] = datetime.strptime(h, "%Y-%b")
        except ValueError:
            continue
    in_year = {j: m for j, m in months.items() if datetime(y1, 4, 1) <= m < datetime(y2, 4, 1)}
    running = datetime(saved.year, saved.month, 1)             # the month the file was saved in is not over yet
    kept = {j: m for j, m in in_year.items() if m < running}
    rows, outside, bad = [], 0, 0
    for c in cells[head + 1:]:
        if not c or c[0] is None or not str(c[0]).strip():
            continue
        maker = str(c[0]).strip()
        values = {j: int(c[j] or 0) for j in months}
        if total_col is not None and sum(values.values()) != int(c[total_col] or 0):
            bad += 1
        outside += sum(v for j, v in values.items() if j not in in_year)
        for j, m in kept.items():
            if values[j]:
                rows.append({"category_group": t["group"], "maker": maker, "company": company_of(maker),
                             "month": m.strftime("%Y-%m"), "units": values[j], "source_file": info["source_file"]})
    dropped = sorted(m.strftime("%b %Y") for j, m in in_year.items() if j not in kept)
    notes = []
    if dropped:
        notes.append("not over when saved: " + ", ".join(dropped))
    if outside:
        notes.append(f"{outside} units outside the year ignored")
    status = "ok" if not bad and t["scope"] == "All State" else ("check: rows don't add up" if bad else "not all states")
    return rows, {**info, "status": status, "makers": len({r["maker"] for r in rows}), "months_kept": len(kept),
                  "rows_not_adding_up": bad, "note": "; ".join(notes)}


def main():
    folder = RAW_DIR / "vahan"
    files = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".xlsx", ".xls") or p.name.lower().endswith(".xlsx.xlsx"))
    results = []
    for path in files:
        try:
            results.append(read_file(path))
        except Exception as e:                                   # a damaged file is reported, not fatal
            results.append(([], {"source_file": str(path.relative_to(RAW_DIR)), "status": "error",
                                 "note": f"{type(e).__name__}: {e}"[:200], "sha256": sha256(path)}))
    # one file per group and year: the newest wins
    newest = {}
    for rows, info in results:
        key = (info.get("category_group"), info.get("financial_year"))
        if info["status"] in ("ok", "check: rows don't add up") and rows:
            if key not in newest or info["saved_at"] > newest[key][1]["saved_at"]:
                newest[key] = (rows, info)
    out_rows = []
    for rows, info in results:
        key = (info.get("category_group"), info.get("financial_year"))
        if key in newest and newest[key][1] is not info and rows:
            info["status"], info["note"] = "duplicate (a newer file is used)", info.get("note", "")
        elif rows and info["status"] in ("ok", "check: rows don't add up"):
            out_rows += rows
    out = raw_dir("extracted")
    for name, fields, data in (("vahan_registrations.csv", FIELDS, out_rows),
                               ("vahan_files.csv", FILE_FIELDS, [i for _, i in results])):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)
    print(f"{len(files)} files, {len(out_rows):,} values -> {out}")
    for _, i in results:
        print(f"  {i.get('financial_year', '?'):9} {i.get('category_group', '?'):15} {i['status']:30} "
              f"{i.get('makers', 0):>4} makers  {i.get('note', '')}  [{Path(i['source_file']).name}]")


if __name__ == "__main__":
    main()
