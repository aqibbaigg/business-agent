"""
Tata Motors module — step 2e: competitors' monthly wholesale (dispatches to dealers) from their own
monthly sales releases, filed with NSE (collect_nse_filings.py, group 'competitors').

Each company prints its own table; only like-for-like totals are kept:

  MARUTI     Maruti Suzuki   pv_domestic ('Total Domestic Passenger Vehicle Sales'), cv_domestic (LCV,
                             Super Carry), exports, oem_supply (cars made for Toyota: Toyota's sales in
                             VAHAN, so never added to Maruti's market share), pv_uv_domestic ('Utility
                             Vehicles': SUVs and people carriers) and pv_van_domestic ('Vans': Eeco, Omni), so
                             small cars (mini, compact, mid-size) = pv_domestic - UV - vans; the two rows are
                             kept only when that equals the small-car rows Maruti prints itself (however it
                             groups them that year), in both columns ('adds up'): a footnote digit beside a
                             label would otherwise pass as a value
  M&M        Mahindra        pv_domestic ('Passenger Vehicles' = UVs + cars/vans), cv_domestic (LCVs + MHCV,
                             without 3-wheelers; 2020+ the sum of its LCV rows), three_wheelers, exports
  HYUNDAI    Hyundai         pv_domestic, exports, total (from the headline sentences; listed Oct 2024)
  ASHOKLEY   Ashok Leyland   cv_domestic, cv_mhcv_domestic, cv_lcv_domestic, total (domestic + exports);
                             exports = total - domestic
  EICHERMOT  VECV (Eicher Trucks and Buses, the Volvo-Eicher JV)   cv_domestic, exports (Eicher only, as
                             printed), vecv_total (including Volvo trucks and buses)

Table rows give two values, this month and the same month a year earlier (year_role current /
prior_year). Where the row also prints the growth %, it is checked against the two values
('growth_check' ok / swapped / bad / none): the column order is then known, not assumed. VECV's
2015-2019 table (columns: last year first) is read with the PDF table reader.

The month is the one the document names (the filing date only decides between candidates, or is used
when the document names none: 'month_from'). Scanned PDFs without a text layer are listed as gaps.

Output (TATA_RAW_DIR/extracted/): competitor_releases.csv (one row per value) and competitor_files.csv
(one row per file: ok / no sales table / scanned). Every value is kept; choosing is
verify_competitors.py. Run with python -I (downloaded PDFs).
"""

import csv
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pymupdf  # noqa: E402

from collect_nse_filings import data_month  # noqa: E402
from common import RAW_DIR, raw_dir  # noqa: E402

COMPANY = {"MARUTI": "Maruti Suzuki", "M&M": "Mahindra & Mahindra", "HYUNDAI": "Hyundai Motor India",
           "ASHOKLEY": "Ashok Leyland", "EICHERMOT": "VE Commercial Vehicles (Eicher)"}
KINDS = ("monthly_sales", "sales_release")
STARS = r"\s*\**\s*"
# a segment row's model names, swallowed whole: each starts with a letter ('XL6', 'S-Cross') and stands after a
# space or a separator, so there is one way to split them (no runaway backtracking)
MODELS = r"(?:\s+[A-Za-z][\w.\-]*|\s*[,/&+:()])*"
# (measure, label regex): the row's numbers must follow the label directly
ROWS = {
    "MARUTI": [("pv_domestic", r"(?:Total )?Domestic Passenger(?: Vehicles?(?: Sales)?)?(?: \(PV\))?"),  # 2018 variants
               ("cv_domestic", r"Light Commercial(?: Vehicles?)?(?: \(LCV\))? Super Carry"),
               ("exports", r"Total Export(?:s| Sales)|Export Sales|Exports"),
               ("oem_supply", r"Sales to other OEMs?:?"),
               ("pv_uv_domestic", rf"Utility [Vv]ehicles?{MODELS}"),             # 'B: Utility vehicles Gypsy, ...'
               ("pv_van_domestic", rf"Vans?{MODELS}")],                          # 'C: Vans Omni, Eeco'
    "M&M": [("pv_domestic", r"Passenger Vehicles"),
            ("cv_domestic", r"Commercial Vehicles"),
            ("cv_lcv_domestic", r"LCV\s*<\s*3\.5\s*T"),
            ("cv_part", r"LCV\s*<\s*2\s*T"),
            ("cv_part", r"LCV\s*2\s*T\s*[–-]\s*3\.5\s*T"),
            ("cv_mhcv_part", r"LCV\s*>\s*3\.5\s*T\s*\+\s*MHCV"),
            ("three_wheelers", r"3W|3 Wheelers(?: \(including electric 3Ws\))?"),
            ("exports", r"Total Exports")],
    "ASHOKLEY": [("cv_domestic", r"Total Vehicles"), ("cv_mhcv_domestic", r"Total M&HCV"),
                 ("cv_lcv_domestic", r"LCV")],
    "EICHERMOT": [("cv_domestic", r"Total Domestic"), ("exports", r"Total Exports"),
                  ("vecv_total", r"Total VECV(?: \(Inclusive of EVs\))?")],
}
# Hyundai prints its month only in sentences, which also quote models ('VENUE achieved its highest-ever
# monthly domestic sales of 12,420 units') and quarters: every candidate is collected, see read_hyundai
NUMBER = r"((?:\d{1,3}(?:,\d{2,3})+|\d+)) units"
HYUNDAI = [("pv_domestic", rf"domestic (?:monthly )?sales (?:of|accounted for|at|stood at) {NUMBER}"),
           ("pv_domestic", rf"(?:domestic|monthly domestic) sales (?:of|at) {NUMBER}"),
           ("pv_domestic", rf"domestic: {NUMBER}"),
           ("pv_domestic", rf"domestic sales for any \w+ clocking {NUMBER}"),
           ("exports", rf"export(?:s| sales) (?:of|at|stood at|contributed) {NUMBER}"),
           ("exports", rf"monthly exports of {NUMBER}"),
           ("exports", rf"exports: {NUMBER}"),
           ("exports", rf"exports (?:rose|grew|increased)[^▪•]{{0,40}}? to {NUMBER}"),
           ("total", rf"total (?:monthly )?sales of {NUMBER}"),
           ("total", rf"total (?:monthly )?sales \(domestic \+ exports\) (?:grew|rose)[^▪•]{{0,30}}? to {NUMBER}")]
MONTH = (r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
         r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*['’-]?\s*(20\d\d|\d\d)\b")
INT = re.compile(r"^(?:\d{1,3}(?:,\d{2,3})+|\d+|-)$")          # '-' = none sold (e.g. April 2020)
GROWTH = re.compile(r"^\(?[-+]?\d+(?:\.\d+)?%?\)?$")
# rows read after a list of model names: kept only when confirmed ('ok' growth %, or 'adds up' to Maruti's own
# small-car rows), because a footnote digit beside a label would pass as a value
CONFIRMED_ONLY = {"pv_uv_domestic", "pv_van_domestic"}
# Maruti's small-car rows, grouped differently over the years: 'Total A: Passenger Cars' (2018-2021), 'Mini' +
# 'Compact' + 'Mid-Size', 'Mini + Compact' + 'Mid-Size' (2019), 'Mini' + 'Compact + Mid-Size' (2026), 'Compact and
# Mid-Size' with the mini models in it (from September 2026)
SMALL_CAR_ROWS = {
    "total_a": r"Total A:?\s*Passenger Cars",
    "mini": rf"Mini(?!\s*\+){MODELS}",
    "compact": rf"(?<!\+ )Compact(?!\s*(?:\+|and\b)){MODELS}",
    "midsize": rf"(?<!\+ )(?<!and )Mid-?\s?Size{MODELS}",
    "compact_mid": rf"Compact\s*(?:\+|and)\s*Mid-?\s?Size{MODELS}",
    "mini_compact": rf"Mini\s*\+\s*Compact{MODELS}",
}
SMALL_CAR_SETS = [("total_a",), ("mini", "compact", "midsize"), ("mini_compact", "midsize"), ("mini", "compact_mid"),
                  ("compact_mid",)]
FIELDS = ["symbol", "company", "data_month", "month_from", "measure", "year_role", "value", "label",
          "growth_check", "method", "source_file", "filed_at"]
FILE_FIELDS = ["source_file", "symbol", "filed_at", "data_month", "status", "values", "note"]


def month_key(name, year):
    m = datetime.strptime(name[:3], "%b").month
    y = int(year) if len(year) == 4 else 2000 + int(year)
    return f"{y}-{m:02d}"


def months_ago(month, n):
    y, m = map(int, month.split("-"))
    k = y * 12 + m - 1 - n
    return f"{k // 12}-{k % 12 + 1:02d}"


def report_month(text, filed_at):
    """The month the document reports on: the filing-rule month if the text names it, else the month it
    names most often within the three months before the filing."""
    by_rule = data_month(filed_at)
    filed = datetime.strptime(filed_at, "%d-%b-%Y %H:%M:%S").strftime("%Y-%m")
    window = {months_ago(filed, n) for n in range(4)}
    named = Counter(k for k in (month_key(*m) for m in re.findall(MONTH, text, re.I)) if k in window)
    if not named or named[by_rule]:
        return by_rule, "text" if named[by_rule] else "filing date"
    return max(named, key=lambda k: (named[k], k)), "text"


def to_int(tok):
    return 0 if tok == "-" else int(tok.replace(",", ""))


def growth_of(tok):
    neg = tok.startswith("(") or tok.startswith("-")
    v = float(tok.strip("()%+-"))
    return -v if neg else v


def check_growth(cur, ly, tok):
    """'ok' when the printed growth fits cur vs ly, 'swapped' when it fits the other order."""
    if tok is None or not GROWTH.match(tok) or ("%" not in tok and "." not in tok):
        return "none"
    g = growth_of(tok)
    if cur == 0 or ly == 0:
        return "none"                                            # growth not defined / not printed
    fits = lambda a, b: b > 0 and abs((a / b - 1) * 100 - g) <= max(1.5, 0.02 * abs(g))  # noqa: E731
    if fits(cur, ly):
        return "ok"
    if fits(ly, cur):
        return "swapped"
    return "bad"


def rows_in(text, label):
    """(current, prior_year, growth_check, label as printed) for every place the label is followed by
    two numbers."""
    out = []
    for m in re.finditer(rf"(?<![A-Za-z&]){label}(?![A-Za-z]){STARS}", text):
        toks = text[m.end():m.end() + 80].split()
        if len(toks) < 2 or not (INT.match(toks[0]) and INT.match(toks[1])):
            continue
        cur, ly = to_int(toks[0]), to_int(toks[1])
        check = check_growth(cur, ly, toks[2] if len(toks) > 2 else None)
        if check == "swapped":
            cur, ly = ly, cur
        out.append((cur, ly, check, m.group(0).strip()))
    return out


def read_tables_text(symbol, text):
    """{measure: (current, prior_year, check, label)} from the text of a release."""
    found = {}
    if symbol == "ASHOKLEY":
        cut = re.search(r"DOMESTIC\s*\+\s*EXPORTS", text)
        if not cut:
            return found
        dom, tot = text[:cut.start()], text[cut.end():]
        for measure, label in ROWS[symbol]:
            got = rows_in(dom, label)
            if got:
                found[measure] = got[-1]               # the domestic table ends right before the cut
        got = rows_in(tot, r"Total Vehicles")
        if got:
            found["total"] = got[0]
        if "cv_domestic" in found and "total" in found:
            d, t = found["cv_domestic"], found["total"]
            found["exports"] = (t[0] - d[0], t[1] - d[1], "derived", "total - domestic")
        return found
    parts, heavy = [], None
    for measure, label in ROWS[symbol]:
        got = rows_in(text, label)
        if not got:
            continue
        if measure == "cv_part":
            parts.append(got[0])
        elif measure == "cv_mhcv_part":
            heavy = got[0]
        elif measure not in found:
            found[measure] = got[0]
    # M&M 2020+: LCV < 3.5T = 'LCV < 2T' + 'LCV 2 T - 3.5 T'; all CV adds 'LCV > 3.5T + MHCV', a row M&M
    # stopped printing in August 2025 (so all-CV ends there; LCV < 3.5T stays comparable)
    def add(*rows):
        return (sum(p[0] for p in rows), sum(p[1] for p in rows), "derived", " + ".join(p[3] for p in rows))
    if symbol == "M&M" and len(parts) == 2:
        found.setdefault("cv_lcv_domestic", add(*parts))
        if heavy and "cv_domestic" not in found:
            found["cv_domestic"] = add(*parts, heavy)
    if symbol == "MARUTI" and {"pv_domestic", "pv_uv_domestic", "pv_van_domestic"} <= set(found):
        if maruti_small_cars_add_up(text, found):
            for m in ("pv_uv_domestic", "pv_van_domestic"):
                if found[m][2] != "ok":
                    found[m] = found[m][:2] + ("adds up",) + found[m][3:]
    return found


def maruti_small_cars_add_up(text, found):
    """True when all cars - utility vehicles - vans equals the small-car rows Maruti prints (any of its groupings),
    for this month and the same month last year."""
    pv, uv, van = (found[m] for m in ("pv_domestic", "pv_uv_domestic", "pv_van_domestic"))
    small = (pv[0] - uv[0] - van[0], pv[1] - uv[1] - van[1])
    rows = {k: rows_in(text, label) for k, label in SMALL_CAR_ROWS.items()}
    for keys in SMALL_CAR_SETS:
        if all(rows[k] for k in keys):
            printed = (sum(rows[k][0][0] for k in keys), sum(rows[k][0][1] for k in keys))
            if all(abs(a - b) <= 2 for a, b in zip(small, printed)):
                return True
    return False


def read_hyundai(text):
    """Domestic, exports, total of the month: the first (domestic, exports, total) that adds up; without a
    total, the first domestic and exports figures ('none': unchecked). Total = domestic + exports when the
    total is not printed."""
    cands = {"pv_domestic": [], "exports": [], "total": []}
    for measure, pattern in HYUNDAI:
        for m in re.finditer(pattern, text, re.I):
            # the sentence (between bullets / full stops) must not be about a year, quarter or cumulative
            start = max(text.rfind(c, 0, m.start()) for c in "▪•●") + 1
            ends = [i for i in (text.find(c, m.end()) for c in ("▪", "•", "●", ". ", " – ", ", ")) if i >= 0]
            sentence = text[start:min(ends) if ends else len(text)]
            if re.search(r"\bFY\s*'?\d|\bCY\s*'?\d|quarter|\bQ[1-4]\b|calendar year|cumulativ", sentence, re.I):
                continue
            cands[measure].append((m.start(), to_int(m.group(1)), m.group(0)))
    for k in cands:
        cands[k] = sorted(set(cands[k]))
    # several sets can add up (month and year-to-date): the month's is the smallest
    sums = [(t[1], d, e, t) for d in cands["pv_domestic"] for e in cands["exports"]
            for t in cands["total"] if d[1] + e[1] == t[1]]
    if sums:
        _, d, e, t = min(sums)
        return {"pv_domestic": (d[1], None, "adds up", d[2]), "exports": (e[1], None, "adds up", e[2]),
                "total": (t[1], None, "adds up", t[2])}
    found = {k: (v[0][1], None, "none", v[0][2]) for k, v in cands.items() if v}
    if cands["total"] and "pv_domestic" in found and "exports" in found:
        found = {k: (v[0], None, "bad", v[3]) for k, v in found.items()}  # printed figures do not add up
    elif "pv_domestic" in found and "exports" in found:
        found["total"] = (found["pv_domestic"][0] + found["exports"][0], None, "derived", "domestic + exports")
    elif "pv_domestic" in found and "total" in found:
        found["exports"] = (found["total"][0] - found["pv_domestic"][0], None, "derived", "total - domestic")
    return found


def read_vecv_table(path, month):
    """VECV 2015-2019: the GRAND TOTAL row of the category table; columns from its three header rows
    (group, period, ETB = Eicher / VTI = Volvo)."""
    for page in pymupdf.open(path):
        for table in page.find_tables().tables:
            rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in table.extract()]
            total = next((r for r in rows if any(c.upper() == "GRAND TOTAL" for c in r[:3])), None)
            if not total or len(rows) < 3:
                continue
            width = len(total)
            group, period, sub = [""] * width, [""] * width, [""] * width
            g = p = ""
            for i in range(width):
                g = rows[0][i] or g
                p = rows[1][i] or p
                group[i], period[i] = g, p
                sub[i] = rows[2][i] if i < len(rows[2]) else ""
            prior = months_ago(month, 12)
            found = {}
            for measure, name in (("cv_domestic", "Domestic Sale"), ("exports", "Export Sale"),
                                  ("vecv_total", "Total Sales VECV")):
                vals = {}
                for i in range(width):
                    if group[i] != name or sub[i] == "VTI" or not INT.match(total[i]):
                        continue
                    m = re.fullmatch(MONTH, period[i], re.I)
                    if m and month_key(*m.groups()) in (month, prior) and month_key(*m.groups()) not in vals:
                        vals[month_key(*m.groups())] = to_int(total[i])
                if month in vals:
                    found[measure] = (vals[month], vals.get(prior), "none", f"GRAND TOTAL / {name}")
            if found:
                return found
    return {}


def rebuilt_text(path, tolerance=3.0):
    """The document as rows rebuilt from word positions, for PDFs that store a table as narrow text boxes
    (VECV Sep 2022: 'Total Do' + 'mestic' in two boxes): words on one line are joined left to right, with
    no space where they touch."""
    lines = []
    for page in pymupdf.open(path):
        words = sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
        rows, current, y = [], [], None
        for w in words:
            cy = (w[1] + w[3]) / 2
            if y is not None and abs(cy - y) > tolerance:
                rows.append(current)
                current = []
            current.append(w)
            y = cy if len(current) == 1 else (y + cy) / 2
        if current:
            rows.append(current)
        for r in rows:
            r = sorted(r, key=lambda w: w[0])
            line = r[0][4]
            for prev, w in zip(r, r[1:]):
                line += ("" if w[0] - prev[2] < 0.5 else " ") + w[4]
            lines.append(line)
    return " ".join(" ".join(lines).split())


def documents():
    """(pdf path, symbol, filed_at) for every downloaded competitor sales file (ZIPs unpacked next to them)."""
    log = RAW_DIR / "competitor_filings" / "download_log.csv"
    with log.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            symbol, day, time, kind = r["note"].split()
            if kind not in KINDS:
                continue
            path = RAW_DIR / r["saved_as"]
            paths = [path]
            if path.suffix.lower() == ".zip":
                folder = path.with_suffix("")
                paths = sorted(p for p in folder.glob("*") if p.suffix.lower() == ".pdf") if folder.exists() else []
            for p in paths:
                if p.suffix.lower() == ".pdf":
                    yield p, symbol, f"{day} {time}"


def read_document(path, symbol, filed_at):
    text = " ".join(" ".join(page.get_text() for page in pymupdf.open(path)).split())
    month, month_from = report_month(text, filed_at)
    if len(text) < 200:
        return [], {"status": "scanned", "data_month": month, "note": "no text layer"}
    if re.search(r"Production,? Sales,? (?:and|&) Exports?|Total Production Sales Export", text, re.I):
        # M&M's monthly production report (from 2022): model rows, last year's column FIRST; not a release
        return [], {"status": "production report", "data_month": month, "note": "not read"}
    if symbol == "HYUNDAI":
        found, method = read_hyundai(text), "sentence"
    else:
        found, method = read_tables_text(symbol, text), "text"
        if not found:
            found, method = read_tables_text(symbol, rebuilt_text(path)), "word rows"
        if symbol == "EICHERMOT" and not found and "GRAND TOTAL" in text.upper():
            found, method = read_vecv_table(path, month), "table"
    unconfirmed = sorted(m for m, x in found.items() if m in CONFIRMED_ONLY and x[2] not in ("ok", "adds up"))
    found = {m: x for m, x in found.items() if m not in unconfirmed}
    rows = []
    for measure, (cur, ly, check, label) in found.items():
        for role, v in (("current", cur), ("prior_year", ly)):
            if v is None:
                continue
            rows.append({"symbol": symbol, "company": COMPANY[symbol], "data_month": month,
                         "month_from": month_from, "measure": measure, "year_role": role, "value": v,
                         "label": label, "growth_check": check, "method": method,
                         "source_file": str(path.relative_to(RAW_DIR)), "filed_at": filed_at})
    bad = sorted(m for m, x in found.items() if x[2] == "bad")
    note = "; ".join(([f"growth % does not fit: {', '.join(bad)}"] if bad else [])
                     + ([f"not confirmed, left out: {', '.join(unconfirmed)}"] if unconfirmed else []))
    return rows, {"status": "ok" if rows else "no sales table", "data_month": month, "note": note}


def main():
    rows, report = [], []
    for path, symbol, filed_at in documents():
        try:
            got, info = read_document(path, symbol, filed_at)
        except Exception as e:                                   # a damaged file is reported, not fatal
            got, info = [], {"status": "error", "data_month": data_month(filed_at),
                             "note": f"{type(e).__name__}: {e}"[:200]}
        rows += got
        report.append({"source_file": str(path.relative_to(RAW_DIR)), "symbol": symbol, "filed_at": filed_at,
                       "values": len(got), **info})
    out = raw_dir("extracted")
    for name, fields, data in (("competitor_releases.csv", FIELDS, rows), ("competitor_files.csv", FILE_FIELDS, report)):
        with (out / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
    print(f"{len(report)} files: {dict(Counter(r['status'] for r in report))}; {len(rows)} values -> {out}")
    checks = Counter(r["growth_check"] for r in rows if r["year_role"] == "current")
    print(f"growth % check on the values read: {dict(checks)}")


if __name__ == "__main__":
    main()
