"""
Tata Motors module — step 4: load the verified data into PostgreSQL, schema "tata_market".

The schema (tata_motors/schema.sql) is dropped and rebuilt in ONE transaction from the files in
TATA_RAW_DIR/extracted/, so a failed load leaves the previous version untouched. Keys and checks are
enforced by the database (one row per company x month x measure, a value exactly when the month was read,
units >= 0, known statuses). The grocery agent's schemas are never touched.

Tables: companies, measures, wholesale_monthly (Tata + competitors), siam_model_groups (Tata's SIAM
reports, latest filing per period), financials_results (triangulated quarterly results),
financials_presentation (as first reported; a later restatement kept beside it), financials_costs (the cost
lines behind EBITDA, only readings that add up), source_documents (every file and what could be read from it),
load_runs (input files with sha256).

    python load_db.py          (after verify_tata.py and verify_competitors.py)
"""

import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd  # noqa: E402
from sqlalchemy import text  # noqa: E402

from common import RAW_DIR, sha256  # noqa: E402
from db import get_engine  # noqa: E402

SCHEMA = "tata_market"
EXTRACTED = RAW_DIR / "extracted"
SCHEMA_SQL = Path(__file__).resolve().parent / "schema.sql"

COMPANIES = [
    ("TATA", "Tata Motors", "passenger vehicles incl. EV; commercial vehicles", "2015-04-01",
     "Split in October 2025 into TMPV (passenger vehicles) and TMCV (commercial vehicles); both shown as TATA"),
    ("MARUTI", "Maruti Suzuki", "passenger vehicles; Super Carry LCV", "2015-04-01", None),
    ("M&M", "Mahindra & Mahindra", "utility vehicles; LCVs and MHCV; 3-wheelers", "2015-04-01", None),
    ("HYUNDAI", "Hyundai Motor India", "passenger vehicles", "2024-10-01", "Listed on NSE in October 2024"),
    ("ASHOKLEY", "Ashok Leyland", "M&HCV trucks and buses; LCVs", "2015-04-01", None),
    ("EICHERMOT", "VE Commercial Vehicles (Eicher)", "Eicher trucks and buses; Volvo trucks and buses", "2015-04-01",
     "Volvo-Eicher joint venture of Eicher Motors; Royal Enfield motorcycles not used"),
]
MEASURES = {
    "TATA": {
        "pv_domestic": "Domestic passenger vehicles incl. EV (releases; SIAM PV categories Apr 2015 - Mar 2020; "
                       "V1 Venture/Magic Express counted as CV from July 2016)",
        "cv_domestic": "Domestic commercial vehicles (trucks, buses, SCV cargo and pickups, passenger carriers)",
        "total_domestic": "Domestic PV + CV (after the October 2025 split: PV + CV of the two companies)",
        "pv_exports": "Passenger vehicle exports ('PV IB'); not printed April 2020 - August 2021",
        "cv_exports": "Commercial vehicle exports ('CV IB')",
        "ev_total": "Electric vehicles, domestic + exports ('EV IB + Domestic'), from October 2021; part of PV",
        "ev_domestic": "Electric vehicles, domestic only ('PV EV'), October 2021 - September 2022; part of PV",
    },
    "MARUTI": {
        "pv_domestic": "'Total Domestic Passenger Vehicle Sales' (cars, utility vehicles, vans)",
        "cv_domestic": "'Light Commercial Vehicles' (Super Carry)",
        "exports": "'Total Export Sales'",
        "oem_supply": "'Sales to other OEM' (cars made for Toyota): Toyota's sales, never Maruti's market share",
        "pv_uv_domestic": "'Utility Vehicles' (SUVs and people carriers: Brezza, Ertiga, Fronx, Grand Vitara, XL6...), "
                          "domestic; part of pv_domestic",
        "pv_van_domestic": "'Vans' (Eeco, earlier Omni), domestic; part of pv_domestic. Small cars (mini, compact, "
                           "mid-size) = pv_domestic - pv_uv_domestic - pv_van_domestic",
    },
    "M&M": {
        "pv_domestic": "'Passenger Vehicles' = utility vehicles + cars/vans, domestic",
        "cv_domestic": "Domestic LCVs + 'LCV > 3.5T + MHCV' (no 3-wheelers); M&M stopped printing the MHCV row "
                       "in August 2025",
        "cv_lcv_domestic": "Domestic LCV < 3.5T ('LCV < 2T' + 'LCV 2T - 3.5T' from 2020): comparable across "
                           "the August 2025 change",
        "three_wheelers": "Domestic 3-wheelers incl. electric",
        "exports": "'Total Exports' (all automotive)",
    },
    "HYUNDAI": {
        "pv_domestic": "Domestic sales, from the release's headline sentences",
        "exports": "Exports, from the headline sentences",
        "total": "Total monthly sales (domestic + exports)",
    },
    "ASHOKLEY": {
        "cv_domestic": "Domestic 'Total Vehicles' (M&HCV trucks, M&HCV buses, LCV)",
        "cv_mhcv_domestic": "Domestic 'Total M&HCV'",
        "cv_lcv_domestic": "Domestic 'LCV'",
        "exports": "Domestic + exports 'Total Vehicles' minus domestic",
        "total": "'DOMESTIC + EXPORTS' 'Total Vehicles'",
    },
    "EICHERMOT": {
        "cv_domestic": "Eicher trucks and buses, 'Total Domestic' (Volvo not included)",
        "exports": "Eicher trucks and buses, 'Total Exports'",
        "vecv_total": "'Total VECV': Eicher domestic + exports + Volvo trucks and buses",
    },
}


def month_date(month):
    return pd.to_datetime(month + "-01").date()


def wholesale():
    tata = pd.read_csv(EXTRACTED / "tata_monthly.csv").assign(symbol="TATA", note=None)
    comp = pd.read_csv(EXTRACTED / "competitor_monthly.csv")
    w = pd.concat([tata, comp], ignore_index=True)
    w = w[["symbol", "month", "measure", "value", "status", "source", "readings", "note"]]
    unknown = set(zip(w.symbol, w.measure)) - {(s, m) for s, ms in MEASURES.items() for m in ms}
    if unknown:
        raise ValueError(f"measures without a definition in load_db.MEASURES: {sorted(unknown)}")
    w["month"] = w.month.map(month_date)
    w["units"] = w.pop("value").round().astype("Int64")
    return w


def siam():
    s = pd.read_csv(EXTRACTED / "siam_model_groups.csv")
    # latest filing per period AND segment: after the October 2025 split the PV and CV companies file separate
    # reports for the same quarter (keeping one per period dropped every post-split PV quarter); 'latest' by the
    # filing time in the file name, not by name order
    s["filed"] = s.source_file.map(filed)
    s = s[s.filed == s.groupby(["period_type", "period", "segment"]).filed.transform("max")]
    s = s.assign(models=s.models.fillna(""), units=s.value.round().astype(int),
                 period_start=pd.to_datetime(s.period_start).dt.date)
    return s[["period_type", "period", "period_start", "year_role", "segment", "category", "models", "measure",
              "units", "text_quality", "source_file"]]


def filed(source_file):
    """Filing time from an NSE attachment name (..._DDMMYYYYHHMMSS_...)."""
    m = re.search(r"_(\d{14})", source_file)
    return datetime.strptime(m.group(1), "%d%m%Y%H%M%S") if m else datetime.max


def presentation():
    p = pd.read_csv(EXTRACTED / "presentation_financials.csv")
    p["filed"] = p.source_file.map(filed)
    p = p.sort_values("filed")
    key = ["quarter", "business", "measure"]
    first, last = p.groupby(key).head(1), p.groupby(key).tail(1)
    out = first.merge(last[key + ["value_crore"]].rename(columns={"value_crore": "latest"}), on=key)
    out["restated_crore"] = out.latest.where((out.latest - out.value_crore).abs() > 1)
    return out[key + ["value_crore", "restated_crore", "adds_up", "source_file"]]


def costs():
    """Cost lines per business and quarter: the first deck that printed the quarter, among the readings that add
    up to the printed EBITDA (a reading that does not is left out, never corrected)."""
    c = pd.read_csv(EXTRACTED / "presentation_costs.csv")
    c = c[c.adds_up == True].copy()                                                     # noqa: E712
    c["filed"] = c.source_file.map(filed)
    c = c.sort_values("filed").drop_duplicates(["quarter", "business"], keep="first")
    lines = ["revenue", "grant", "materials", "employee", "other", "product_dev", "fx", "ebitda"]
    c = c.rename(columns={k: f"{k}_crore" for k in lines})
    return c[["quarter", "business"] + [f"{k}_crore" for k in lines] + ["source_file"]].sort_values(["business", "quarter"])


def documents():
    def timestamp(s):
        return pd.to_datetime(s, format="%d-%b-%Y %H:%M:%S", errors="coerce")
    parts = []
    for kind, name, period in (("tata_sales_release", "sales_files.csv", "data_month"),
                               ("competitor_release", "competitor_files.csv", "data_month"),
                               ("tata_results", "financial_files.csv", "quarter")):
        d = pd.read_csv(EXTRACTED / name)
        parts.append(pd.DataFrame({"kind": kind, "source_file": d.source_file, "symbol": d.symbol,
                                   "filed_at": timestamp(d.filed_at), "period": d[period].astype("string"),
                                   "status": d.status, "note": d.note}))
    p = pd.read_csv(EXTRACTED / "presentation_files.csv")       # investor presentations (the Financials page)
    parts.append(pd.DataFrame({"kind": "tata_presentation", "source_file": p.source_file, "symbol": p.symbol,
                               "filed_at": timestamp(p.filed_at), "period": p.quarter.astype("string"),
                               "status": p.status, "note": p.note}))
    s = pd.read_csv(EXTRACTED / "siam_files.csv")
    parts.append(pd.DataFrame({"kind": "tata_siam_report", "source_file": s.source_file, "symbol": None,
                               "filed_at": pd.NaT, "period": s.period.astype("string"), "status": s.status,
                               "note": s.note}))
    return pd.concat(parts, ignore_index=True)


def registrations():
    """VAHAN registrations and the list of exported files (empty until the user has exported any)."""
    reg_cols = ["category_group", "maker", "company", "month", "units", "source_file"]
    file_cols = ["source_file", "category_group", "financial_year", "scope", "status", "makers", "months_kept",
                 "rows_not_adding_up", "note", "saved_at", "sha256"]
    path, files = EXTRACTED / "vahan_registrations.csv", EXTRACTED / "vahan_files.csv"
    reg = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=reg_cols)
    reg["month"] = pd.to_datetime(reg.month + "-01").dt.date if len(reg) else reg.month
    f = pd.read_csv(files) if files.exists() else pd.DataFrame(columns=file_cols)
    f["saved_at"] = pd.to_datetime(f.saved_at)
    return reg[reg_cols], f[file_cols]


REFRESH_COLS = {
    "refresh_log.csv": ["run_at", "finished_at", "status", "new_files", "new_documents", "values_added",
                        "values_changed", "registrations_added", "figures_added", "checks_pass", "checks_warn",
                        "checks_fail", "report_file", "note"],
    "refresh_changes.csv": ["run_at", "area", "item", "change", "before", "after"]}


def refresh_log(name):
    """The monthly refreshes so far (refresh.py writes these files; they outlive every database rebuild)."""
    path = EXTRACTED / name
    d = pd.read_csv(path, dtype={"before": "string", "after": "string"}) if path.exists()         else pd.DataFrame(columns=REFRESH_COLS[name])
    for col in ("run_at", "finished_at"):
        if col in d:
            d[col] = pd.to_datetime(d[col])
    return d[REFRESH_COLS[name]]


def tables():
    companies = pd.DataFrame(COMPANIES, columns=["symbol", "company", "vehicles", "listed_from", "note"])
    companies["listed_from"] = pd.to_datetime(companies.listed_from).dt.date
    measures = pd.DataFrame([(s, m, d) for s, ms in MEASURES.items() for m, d in ms.items()],
                            columns=["symbol", "measure", "definition"])
    results = pd.read_csv(EXTRACTED / "financial_verified.csv")
    reg, vahan_files = registrations()
    def present(name):                                   # VAHAN files exist only once the user has exported reports
        return [name] if (EXTRACTED / name).exists() else []
    return [  # (table, frame, input files): FK-safe order
        ("companies", companies, []),
        ("measures", measures, []),
        ("wholesale_monthly", wholesale(), ["tata_monthly.csv", "competitor_monthly.csv"]),
        ("siam_model_groups", siam(), ["siam_model_groups.csv"]),
        ("financials_results", results, ["financial_verified.csv"]),
        ("financials_presentation", presentation(), ["presentation_financials.csv"]),
        ("financials_costs", costs(), ["presentation_costs.csv"]),
        ("source_documents", documents(), ["sales_files.csv", "competitor_files.csv", "financial_files.csv",
                                           "presentation_files.csv", "siam_files.csv"]),
        ("registrations_monthly", reg, present("vahan_registrations.csv")),
        ("vahan_files", vahan_files, present("vahan_files.csv")),
        ("refresh_history", refresh_log("refresh_log.csv"), present("refresh_log.csv")),
        ("refresh_changes", refresh_log("refresh_changes.csv"), present("refresh_changes.csv")),
    ]


def main():
    loads = tables()                                    # read and shape everything before touching the database
    now = datetime.now().replace(microsecond=0)
    runs = [{"loaded_at": now, "table_name": t, "rows": len(df), "input_file": f,
             "input_sha256": sha256(EXTRACTED / f)} for t, df, files in loads for f in files]
    with get_engine().begin() as conn:                  # one transaction: all or nothing
        conn.exec_driver_sql(SCHEMA_SQL.read_text(encoding="utf-8"))
        for table, df, _ in loads:
            df.to_sql(table, conn, schema=SCHEMA, if_exists="append", index=False, method="multi", chunksize=2000)
        pd.DataFrame(runs).to_sql("load_runs", conn, schema=SCHEMA, if_exists="append", index=False)
        counts = {t: conn.execute(text(f'SELECT COUNT(*) FROM {SCHEMA}."{t}"')).scalar() for t, _, _ in loads}
    for table, df, _ in loads:
        assert counts[table] == len(df), f"{table}: {counts[table]} rows in the database, {len(df)} prepared"
        print(f"  {SCHEMA}.{table}: {counts[table]:,} rows")


if __name__ == "__main__":
    main()
