"""
Tata Motors module — step 3b: one verified monthly series per competitor and measure.

Every month is printed twice by independent documents:
  release      the company's own release for that month ('current' column; the latest filing wins)
  release_ly   the release a year later ('same month last year' column)
Values within 0.5% (or 2 units) agree (verify_tata.agree). The value kept and its status:
  verified   both readings agree
  conflict   they disagree (the release value is kept, flagged for review)
  single     only one reading (Hyundai always: its sentences print no last-year figure; 'adds up' in the
             note when its domestic + exports = the printed total)
  not reported  the company stopped printing it (M&M all-CV from August 2025: LCV < 3.5T continues)
  missing    no reading (scanned PDF without text, or no release): nothing is filled in
Hyundai is listed from October 2024 only: earlier months are 'not listed'.

Output (TATA_RAW_DIR/extracted/): competitor_monthly.csv (symbol x month x measure: value, source,
status, readings, note); prints the coverage and every conflict.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd  # noqa: E402

from common import RAW_DIR  # noqa: E402
from verify_tata import FIRST, LAST, agree  # noqa: E402

LISTED_FROM = {"HYUNDAI": "2024-10"}
# (symbol, measure) -> first month no longer printed
NOT_REPORTED_FROM = {("M&M", "cv_domestic"): "2025-08"}     # 'LCV > 3.5T + MHCV' row dropped
PREFERENCE = ["release", "release_ly"]


def shift(month, years):
    y, m = month.split("-")
    return f"{int(y) + years}-{m}"


def readings():
    r = pd.read_csv(RAW_DIR / "extracted" / "competitor_releases.csv")
    r["source"] = r.year_role.map({"current": "release", "prior_year": "release_ly"})
    r["month"] = [m if role == "current" else shift(m, -1) for m, role in zip(r.data_month, r.year_role)]
    r["filed"] = pd.to_datetime(r.filed_at, format="%d-%b-%Y %H:%M:%S")
    return r.sort_values("filed")


def main():
    r = readings()
    r = r[(r.month >= FIRST) & (r.month <= LAST)]
    rows = []
    for (symbol, month, measure), g in r.groupby(["symbol", "month", "measure"]):
        by_source = {s: g[g.source == s].iloc[-1] for s in PREFERENCE if (g.source == s).any()}
        main_src = next(iter(by_source))
        value = by_source[main_src].value
        if len(by_source) == 2:
            status = "verified" if agree(by_source["release"].value, by_source["release_ly"].value) else "conflict"
        else:
            status = "single"
        check = by_source[main_src].growth_check
        rows.append({"symbol": symbol, "company": g.company.iloc[0], "month": month, "measure": measure,
                     "value": value, "source": main_src, "status": status,
                     "readings": "; ".join(f"{s}={x.value:g}" for s, x in by_source.items()),
                     "note": "adds up" if check == "adds up" else ("derived" if check == "derived" else ""),
                     "source_file": by_source[main_src].source_file})
    t = pd.DataFrame(rows)
    months = pd.period_range(FIRST, LAST, freq="M").strftime("%Y-%m")
    full = pd.concat([pd.MultiIndex.from_product([[s], months, sorted(g.measure.unique())],
                                                 names=["symbol", "month", "measure"]).to_frame(index=False)
                      for s, g in t.groupby("symbol")], ignore_index=True)
    t = full.merge(t, on=["symbol", "month", "measure"], how="left")
    t["company"] = t.groupby("symbol").company.transform("first")
    listed = t.symbol.map(LISTED_FROM).fillna(FIRST)
    t.loc[t.value.isna() & (t.month < listed), "status"] = "not listed"
    for (symbol, measure), start in NOT_REPORTED_FROM.items():
        t.loc[t.value.isna() & (t.symbol == symbol) & (t.measure == measure) & (t.month >= start),
              "status"] = "not reported"
    t.loc[t.value.isna() & t.status.isna(), "status"] = "missing"
    t.to_csv(RAW_DIR / "extracted" / "competitor_monthly.csv", index=False)

    print("Status by company and measure (months Apr 2015 - Sep 2026):")
    print(pd.crosstab([t.symbol, t.measure], t.status).to_string())
    print("\nConflicts (kept value first):")
    for x in t[t.status == "conflict"].itertuples():
        print(f"  {x.symbol} {x.month} {x.measure}: {x.value:g} | {x.readings}")


if __name__ == "__main__":
    main()
