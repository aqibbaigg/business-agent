"""
Tata Motors module — the monthly refresh: one command once a month's filings are out.

    python tata_motors/refresh.py                         (from business_agent)
    python tata_motors/refresh.py --offline               no NSE requests: rebuild from the files already downloaded
    python tata_motors/refresh.py --downloads "D:/where"  the folder holding the VAHAN exports (default ~/Downloads)

 1 back up the tata_market schema (pg_dump; the last 5 kept in TATA_RAW_DIR/backups/)
 2 note what the database holds now: documents, monthly sales values, registrations, financial figures, forecasts
 3 NSE: update the filing index (last 150 days) and download what is new: Tata's sales releases, SIAM reports,
   results and investor presentations, and the competitors' monthly releases (collect_nse_filings.py)
 4 VAHAN: file the exports found in the download folder (intake_vahan.py). VAHAN asks for a CAPTCHA, so these
   exports stay MANUAL: before a refresh, export Maker x Month for the current financial year (Four Wheeler and
   Goods Vehicle) from vahan.parivahan.gov.in into the download folder
 5 run_tata_pipeline.py: extract -> verify -> load -> analysis -> forecast -> validate (a failed check stops it)
 6 if CLOUD_DATABASE_URL is set in .env: copy tata_market to the cloud database the online app reads
   (publish_cloud.py), only after a rebuild whose checks all passed
 7 compare with step 2 and report: TATA_RAW_DIR/refresh_reports/refresh_<time>.md, one line in
   extracted/refresh_log.csv and the changes in extracted/refresh_changes.csv (both outlive database rebuilds;
   load_db.py loads them into tata_market.refresh_history / refresh_changes, shown on the Data Quality page)
"""
import argparse
import csv
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from common import RAW_DIR  # noqa: E402  (also puts business_agent on sys.path and loads .env)
from db import get_engine, read_sql  # noqa: E402

HERE = Path(__file__).resolve().parent
SCHEMA = "tata_market"
EXTRACTED = RAW_DIR / "extracted"
KEEP_BACKUPS = 5
LOG_FIELDS = ["run_at", "finished_at", "status", "new_files", "new_documents", "values_added", "values_changed",
              "registrations_added", "figures_added", "checks_pass", "checks_warn", "checks_fail", "report_file", "note"]
CHANGE_FIELDS = ["run_at", "area", "item", "change", "before", "after"]
VAHAN_NOTE = ("VAHAN asks for a CAPTCHA, so its reports are exported by hand: on vahan.parivahan.gov.in, Reports -> "
              "Maker x Month, the current financial year, Category Group 'Four Wheeler' and then 'Goods Vehicle', "
              "download to Excel into the download folder, then run the refresh.")


# --- before / after -----------------------------------------------------------------------------------------
def built():
    n = read_sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
                 "AND table_name = 'wholesale_monthly'", params={"s": SCHEMA})
    return int(n.n.iloc[0]) == 1


def snapshot():
    """What the pages show now, in the shape compare() needs (None before the first build)."""
    if not built():
        return None
    q = lambda sql: read_sql(sql.format(s=SCHEMA))                                       # noqa: E731
    sales = q("SELECT symbol, month, measure, units, status FROM {s}.wholesale_monthly")
    reg = q("SELECT category_group, company, month, SUM(units) AS units FROM {s}.registrations_monthly "
            "GROUP BY 1, 2, 3")
    for d in (sales, reg):
        d["month"] = pd.to_datetime(d.month).dt.strftime("%Y-%m")
    return {"documents": q("SELECT kind, source_file, status FROM {s}.source_documents"), "sales": sales,
            "registrations": reg,
            "financials": q("SELECT quarter, business, measure, value_crore FROM {s}.financials_presentation"),
            "forecast": q("SELECT measure, forecast FROM {s}.forecast_totals WHERE horizon_months = 12")}


def compare(before, after, keys, value, status=None):
    """Rows of `after` against `before`, matched on keys: added (new, or was empty), changed (a different value),
    removed (now empty or gone), 'now verified' (status became verified, value the same). -> item, change, before,
    after."""
    m = before.merge(after, on=keys, how="outer", suffixes=("_b", "_a"))
    vb, va = m[f"{value}_b"], m[f"{value}_a"]
    if pd.api.types.is_numeric_dtype(vb) and pd.api.types.is_numeric_dtype(va):
        differs = (vb - va).abs() > 1e-9
    else:
        differs = vb.astype("string") != va.astype("string")
    kind = np.select([vb.isna() & va.notna(), vb.notna() & va.isna(), vb.notna() & va.notna() & differs],
                     ["added", "removed", "changed"], default="")
    if status:
        newly = (m[f"{status}_a"] == "verified") & (m[f"{status}_b"] != "verified") & m[f"{status}_b"].notna()
        kind = np.where((kind == "") & newly, "now verified", kind)
    m["change"] = kind
    m = m[m.change != ""]
    if m.empty:
        return pd.DataFrame(columns=["item", "change", "before", "after"])
    show =lambda v: "" if pd.isna(v) else (f"{v:g}" if isinstance(v, (int, float, np.number)) else str(v))  # noqa
    return pd.DataFrame({"item": m[keys].astype(str).agg(" ".join, axis=1).values, "change": m.change.values,
                         "before": m[f"{value}_b"].map(show).values, "after": m[f"{value}_a"].map(show).values})


def changes(before, after):
    parts = {"documents": compare(before["documents"], after["documents"], ["kind", "source_file"], "status"),
             "sales": compare(before["sales"], after["sales"], ["symbol", "measure", "month"], "units", "status"),
             "registrations": compare(before["registrations"], after["registrations"],
                                      ["category_group", "company", "month"], "units"),
             "financials": compare(before["financials"], after["financials"], ["quarter", "business", "measure"],
                                   "value_crore")}
    return pd.concat([d.assign(area=area) for area, d in parts.items()], ignore_index=True)


# --- steps ----------------------------------------------------------------------------------------------------
def pg_tool(name):
    found = shutil.which(name)
    if found:
        return found
    hits = sorted(Path("C:/Program Files/PostgreSQL").glob(f"*/bin/{name}.exe"))
    return str(hits[-1]) if hits else None


def backup(stamp):
    """pg_dump of the tata_market schema; keeps the last KEEP_BACKUPS."""
    tool = pg_tool("pg_dump")
    if tool is None:
        return None, "pg_dump not found: no backup taken"
    folder = RAW_DIR / "backups"
    folder.mkdir(exist_ok=True)
    out = folder / f"tata_market_{stamp}.dump"
    r = subprocess.run([tool, "-n", SCHEMA, "-Fc", "-f", str(out)], capture_output=True, text=True)
    if r.returncode:
        return None, f"backup failed: {r.stderr.strip()[:200]}"
    for old in sorted(folder.glob("tata_market_*.dump"))[:-KEEP_BACKUPS]:
        old.unlink()
    return out, ""


def downloads_logged():
    n = 0
    for folder in ("nse_filings", "competitor_filings"):
        log = RAW_DIR / folder / "download_log.csv"
        if log.exists():
            with log.open(encoding="utf-8") as f:
                n += sum(1 for _ in csv.DictReader(f))
    return n


def run(label, args):
    print(f"\n=== {label} ===", flush=True)
    return subprocess.run([sys.executable] + args, cwd=HERE).returncode == 0


def append_csv(path, rows, fields):
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerows(rows)


# --- report ---------------------------------------------------------------------------------------------------
def report(row, ch, before, after, notes, path):
    lines = [f"# Tata Motors refresh, {row['run_at']:%d %b %Y %H:%M}", "",
             f"**Result: {row['status']}** · checks {row['checks_pass']} passed, {row['checks_warn']} explained "
             f"exceptions, {row['checks_fail']} failed", "",
             "| | |", "|---|---|",
             f"| New files downloaded from NSE | {row['new_files']} |",
             f"| New documents listed | {row['new_documents']} |",
             f"| Monthly sales values added / changed | {row['values_added']} / {row['values_changed']} |",
             f"| VAHAN company-months added | {row['registrations_added']} |",
             f"| Financial figures added | {row['figures_added']} |", ""]
    if notes:
        lines += ["## Notes", ""] + [f"- {n}" for n in notes] + [""]
    if after is not None:
        reg = after["registrations"]
        sales = after["sales"][after["sales"].units.notna()]
        lines += ["## Latest data", "",
                  f"- Tata sales: up to {sales[sales.symbol == 'TATA'].month.max()}",
                  *[f"- VAHAN {g}: up to {d.month.max()}" for g, d in reg.groupby("category_group")],
                  f"- {VAHAN_NOTE}", ""]
    if before is not None and after is not None:
        fb, fa = before["forecast"].set_index("measure").forecast, after["forecast"].set_index("measure").forecast
        lines += ["## Next-12-month forecast", "", "| Series | Before | After |", "|---|---|---|"]
        lines += [f"| {m} | {fb.get(m, np.nan):,.0f} | {fa.get(m, np.nan):,.0f} |" for m in fa.index] + [""]
    if len(ch):
        lines += ["## What changed", ""]
        for area, d in ch.groupby("area"):
            lines += [f"### {area} ({len(d)})", "", "| Item | Change | Before | After |", "|---|---|---|---|"]
            lines += [f"| {x.item} | {x.change} | {x.before} | {x.after} |" for x in d.head(60).itertuples()]
            lines += ([f"| … {len(d) - 60} more | | | |"] if len(d) > 60 else []) + [""]
    elif before is not None:
        lines += ["Nothing changed since the last build.", ""]
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Monthly refresh of the Tata Motors data")
    ap.add_argument("--offline", action="store_true", help="no NSE requests")
    ap.add_argument("--downloads", default=str(Path.home() / "Downloads"), help="folder with the VAHAN exports")
    a = ap.parse_args()
    started = datetime.now().replace(microsecond=0)
    stamp = f"{started:%Y%m%d_%H%M%S}"
    notes = []

    dump, problem = backup(stamp)
    notes.append(f"Backup: {dump}" if dump else problem)
    before = snapshot()
    files_before = downloads_logged()

    if a.offline:
        notes.append("Offline: no NSE requests; rebuilt from the files already downloaded.")
    else:
        for label, args in (("NSE: Tata filing index", ["collect_nse_filings.py", "update", "tata"]),
                            ("NSE: competitors' filing index", ["collect_nse_filings.py", "update", "competitors"]),
                            ("NSE: Tata sales releases and SIAM reports", ["collect_nse_filings.py", "download",
                                                                            "sales", "tata"]),
                            ("NSE: Tata results and presentations", ["collect_nse_filings.py", "download",
                                                                      "financials", "tata"]),
                            ("NSE: competitors' monthly releases", ["collect_nse_filings.py", "download", "sales",
                                                                     "competitors"])):
            if not run(label, [str(HERE / args[0])] + args[1:]):
                notes.append(f"{label}: failed (network?); the rebuild used the files already downloaded")
    if not run("VAHAN exports in " + a.downloads, ["-I", str(HERE / "intake_vahan.py"), a.downloads]):
        notes.append("VAHAN intake failed")
    print(f"\n{VAHAN_NOTE}")
    ok = run("Rebuild: extract, verify, load, analyse, forecast, validate", [str(HERE / "run_tata_pipeline.py")])
    if ok and os.getenv("CLOUD_DATABASE_URL"):
        if run("Publish to the cloud database (the online app)", [str(HERE / "publish_cloud.py")]):
            notes.append("Published to the cloud database: the online app shows this refresh.")
        else:
            notes.append("Publishing to the cloud database failed: the online app still shows the previous data.")

    after = snapshot()
    v = read_sql(f"SELECT status, COUNT(*) AS n FROM {SCHEMA}.validation_checks GROUP BY status") if after else None
    counts = dict(zip(v.status, v.n)) if v is not None else {}
    status = "ok" if ok else ("validation failed" if counts.get("FAIL") else "failed during the rebuild")
    if not ok:
        notes.append("The database may hold the new data that failed: compare with the backup, or restore it with "
                     f"pg_restore --clean --if-exists -d <database> \"{dump}\"" if dump else "No backup to restore.")
    ch = changes(before, after) if before is not None and after is not None else pd.DataFrame(
        columns=["item", "change", "before", "after", "area"])
    if before is None:
        notes.append("First build: no earlier data to compare with.")
    count = lambda area, kind: int(((ch.area == area) & (ch.change == kind)).sum())                # noqa: E731
    row = {"run_at": started, "finished_at": datetime.now().replace(microsecond=0), "status": status,
           "new_files": downloads_logged() - files_before, "new_documents": count("documents", "added"),
           "values_added": count("sales", "added"), "values_changed": count("sales", "changed"),
           "registrations_added": count("registrations", "added"), "figures_added": count("financials", "added"),
           "checks_pass": int(counts.get("PASS", 0)), "checks_warn": int(counts.get("WARN", 0)),
           "checks_fail": int(counts.get("FAIL", 0)),
           "report_file": str((RAW_DIR / "refresh_reports" / f"refresh_{stamp}.md").relative_to(RAW_DIR)),
           "note": " | ".join(notes)}
    report(row, ch, before, after, notes, RAW_DIR / row["report_file"])

    changed = ch.assign(run_at=started)[CHANGE_FIELDS]
    append_csv(EXTRACTED / "refresh_log.csv", [row], LOG_FIELDS)
    append_csv(EXTRACTED / "refresh_changes.csv", changed.to_dict("records"), CHANGE_FIELDS)
    if after is not None:                       # the rebuild loaded the earlier runs; add this one
        with get_engine().begin() as conn:
            pd.DataFrame([row]).to_sql("refresh_history", conn, schema=SCHEMA, if_exists="append", index=False)
            changed.to_sql("refresh_changes", conn, schema=SCHEMA, if_exists="append", index=False,
                           method="multi", chunksize=2000)
    print(f"\nRefresh {status}: {row['new_files']} new files, {row['new_documents']} new documents, "
          f"{row['values_added']} sales values added, {row['values_changed']} changed, "
          f"{row['registrations_added']} VAHAN company-months added, {row['figures_added']} financial figures added; "
          f"checks {row['checks_pass']} passed / {row['checks_warn']} explained / {row['checks_fail']} failed")
    print(f"Report: {RAW_DIR / row['report_file']}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
