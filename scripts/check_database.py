"""
Business Agent — Database Health Check

Checks the data stored in PostgreSQL and prints PASS / WARN / FAIL per check:
  1. Connection    — can we reach the database, which server/version
  2. Warehouse     — all 10 business_agent tables exist, have rows, primary keys, foreign keys
  3. Missing data  — NULL counts per column
  4. Business rules— money math adds up, no negative quantities/prices, etc.
  5. Analytics     — the business_agent_analytics result tables exist and agree with the warehouse

Adapts to the loaded dataset (reports/loaded_dataset.json, written by
scripts/load_dataset.py): result tables of modules that are BLOCKED for this
dataset are expected to be absent, and the real-cost rules switch on when the
dataset has real cost. Which tables belong to which module comes from the
pipeline runner's own step list (run_full_pipeline.STEPS).

Usage:
    python check_database.py                          # run every check
    python check_database.py --table fact_sales       # also preview a table
    python check_database.py --table customer_clv --limit 20

Exit code is 1 if any check FAILs, so it can be used before running the pipeline.
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import (ANALYTICS_SCHEMA, WAREHOUSE_SCHEMA, WAREHOUSE_TABLES,  # noqa: E402
                get_engine, read_sql, schema_for, table_exists)

W = WAREHOUSE_SCHEMA
_spec = importlib.util.spec_from_file_location("pipeline", Path(__file__).resolve().parents[1] / "run_full_pipeline.py")
pipeline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pipeline)
ANALYTICS_TABLES = [
    "demand_features", "demand_forecast_output", "demand_forecast_weekly",
    "customer_features", "customer_features_current", "customer_churn_scores", "customer_churn_reasons",
    "customer_segments", "customer_clv", "customer_scorecard",
    "profit_by_category", "profit_by_segment", "profit_by_product", "high_revenue_high_discount_products",
    "monthly_margin_waterfall", "price_elasticity_by_category",
    "discount_optimization_recommendations", "margin_leakage_report",
    "model_health_checks", "model_input_drift",
]
# Findings tables where "nothing found" is a legitimate outcome, not a broken step
MAY_BE_EMPTY = {"margin_leakage_report": "none met the significance test",
                "model_health_checks": "no learned model ran for this dataset",
                "model_input_drift": "no learned model ran for this dataset"}
# Warehouse tables no supported dataset has data for (purchases, stock counts, expenses)
NO_SOURCE_DATA = {"fact_purchases", "fact_inventory", "fact_expenses"}

# (description, SQL returning the number of rows that BREAK the rule)
BUSINESS_RULES = [
    ("Sale lines have positive quantity, price and net sales",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE quantity <= 0 OR unit_price <= 0 OR net_sales <= 0"),
    ("Discounts are between 0% and 100%",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE discount_pct < 0 OR discount_pct > 100"),
    ("Line gross = quantity x shelf price",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items "
     f"WHERE ABS(gross_amount - quantity * unit_price) > 0.005 + 0.00005 * quantity"),
    ("Line net sales = gross - retailer discount",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE ABS(net_sales - (gross_amount - retailer_discount_amount)) > 0.011"),
    ("Line discount % = retailer discount / gross",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items "
     f"WHERE ABS(discount_pct - ROUND(retailer_discount_amount / gross_amount * 100, 2)) > 0.011"),
    ("Line estimated cost = quantity x estimated unit cost",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE estimated_max_unit_cost IS NOT NULL "
     f"AND ABS(estimated_max_line_cost - quantity * estimated_max_unit_cost) > 0.006"),
    ("Line estimated minimum profit = net sales - estimated cost",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE estimated_max_unit_cost IS NOT NULL "
     f"AND ABS(estimated_min_gross_profit - (net_sales - estimated_max_line_cost)) > 0.011"),
    ("Estimate columns are filled together or not at all",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE (estimated_max_unit_cost IS NULL) <> "
     f"(estimated_min_gross_profit IS NULL) OR (estimated_max_unit_cost IS NULL) <> (estimated_max_line_cost IS NULL)"),
    ("Every invoice has at least one line item",
     f"SELECT COUNT(*) FROM {W}.fact_sales s "
     f"WHERE NOT EXISTS (SELECT 1 FROM {W}.fact_sales_items i WHERE i.transaction_id = s.transaction_id)"),
    ("Invoice totals equal the sum of their line items",
     f"""SELECT COUNT(*) FROM {W}.fact_sales s JOIN (
            SELECT transaction_id, SUM(net_sales) AS net, SUM(gross_amount) AS gross,
                   SUM(retailer_discount_amount) AS disc,
                   COALESCE(SUM(estimated_max_line_cost), 0) AS est_cost,
                   COALESCE(SUM(estimated_min_gross_profit), 0) AS est_gp,
                   SUM(CASE WHEN estimated_max_unit_cost IS NOT NULL THEN net_sales ELSE 0 END) AS covered
            FROM {W}.fact_sales_items GROUP BY transaction_id) i USING (transaction_id)
         WHERE ABS(s.total_net_amount - i.net) > 0.05 OR ABS(s.total_gross_amount - i.gross) > 0.05
            OR ABS(s.total_discount - i.disc) > 0.05
            OR ABS(s.total_discount - (s.total_gross_amount - s.total_net_amount)) > 0.05
            OR ABS(s.estimate_covered_net_sales - i.covered) > 0.05
            OR ABS(COALESCE(s.estimated_max_total_cost, 0) - i.est_cost) > 0.05
            OR ABS(COALESCE(s.estimated_min_gross_profit, 0) - i.est_gp) > 0.05"""),
    ("Invoice covered net sales - estimated cost = estimated minimum profit",
     f"SELECT COUNT(*) FROM {W}.fact_sales WHERE estimated_min_gross_profit IS NOT NULL AND "
     f"ABS(estimate_covered_net_sales - estimated_max_total_cost - estimated_min_gross_profit) > 0.02"),
    ("Products have a positive list price and cost estimate",
     f"SELECT COUNT(*) FROM {W}.dim_product WHERE list_price <= 0 OR estimated_max_unit_cost <= 0"),
    ("Customers are not onboarded after their first purchase",
     f"SELECT COUNT(*) FROM {W}.dim_customer c JOIN (SELECT customer_id, MIN(transaction_date) AS first_buy "
     f"FROM {W}.fact_sales GROUP BY customer_id) f USING (customer_id) WHERE c.onboarding_date > f.first_buy"),
]

NO_COST_RULES = [
    ("Real-cost columns stay empty (this dataset has no real cost)",
     f"SELECT (SELECT COUNT(*) FROM {W}.fact_sales_items WHERE unit_cost IS NOT NULL OR gross_profit IS NOT NULL) + "
     f"(SELECT COUNT(*) FROM {W}.fact_sales WHERE total_cost IS NOT NULL OR total_gross_profit IS NOT NULL) + "
     f"(SELECT COUNT(*) FROM {W}.dim_product WHERE standard_cost IS NOT NULL)"),
]
REAL_COST_RULES = [
    ("Every line has a real unit cost (this dataset has real cost)",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE unit_cost IS NULL OR gross_profit IS NULL"),
    ("Line real profit = net sales - quantity x unit cost",
     f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE ABS(gross_profit - (net_sales - quantity * unit_cost)) > 0.011"),
    ("Invoice real cost and profit equal the sum of their lines",
     f"""SELECT COUNT(*) FROM {W}.fact_sales s JOIN (
            SELECT transaction_id, SUM(gross_profit) AS gp, SUM(net_sales - gross_profit) AS cost
            FROM {W}.fact_sales_items GROUP BY transaction_id) i USING (transaction_id)
         WHERE ABS(s.total_gross_profit - i.gp) > 0.05 OR ABS(s.total_cost - i.cost) > 0.05"""),
]


def loaded_dataset():
    """(dataset name, {module: (status, reasons)}, real cost?, {dimension table: why empty is fine})."""
    name, mods = pipeline.load_readiness()
    real, empty_ok = None, {}
    if name is not None:
        rep = json.loads(Path(pipeline.REPORT).read_text(encoding="utf-8"))
        real = rep.get("real_cost")
        fields = rep.get("fields", {})
        for field, table in (("store_id", "dim_location"), ("supplier_id", "dim_supplier")):
            if fields.get(field) == "not mapped":
                empty_ok[table] = f"EMPTY (this dataset has no {field})"
        if not (rep.get("promotions") or {}).get("provided"):
            empty_ok["fact_promotions_weekly"] = "EMPTY (this dataset has no promotions)"
    else:
        empty_ok["fact_promotions_weekly"] = "EMPTY (loaded by the original build, which has no promotions)"
    return name, mods or {}, real, empty_ok


def skipped_tables(mods):
    """{table: reason} for result tables the pipeline does not build for this dataset."""
    blocked = {m for m, (status, _) in mods.items() if status == "BLOCKED"}
    out = {}
    for _, _, needs, writes in pipeline.STEPS:
        hit = [m for m in needs if m in blocked]
        for t in (writes if hit else []):
            out[t] = f"{hit[0]} is BLOCKED" + (f": {mods[hit[0]][1][0]}" if mods[hit[0]][1] else "")
    return out


class Report:
    def __init__(self):
        self.counts = {"PASS": 0, "WARN": 0, "FAIL": 0}

    def line(self, status, text):
        self.counts[status] += 1
        print(f"  [{status}] {text}")


def section(title):
    print(f"\n=== {title} ===")


def scalar(sql, **params):
    return read_sql(sql, params=params).iloc[0, 0]


def check_connection(r):
    section("1. Connection")
    info = read_sql("SELECT current_database() AS db, current_user AS usr, "
                    "split_part(version(), ',', 1) AS version")
    r.line("PASS", f"Connected to database '{info.db[0]}' as '{info.usr[0]}' — {info.version[0]}")


def check_warehouse(r, empty_ok_tables):
    section(f"2. Warehouse tables ({W})")
    keys = read_sql(
        "SELECT tc.table_name, "
        "SUM((tc.constraint_type = 'PRIMARY KEY')::int) AS pk, "
        "SUM((tc.constraint_type = 'FOREIGN KEY')::int) AS fk "
        "FROM information_schema.table_constraints tc WHERE tc.table_schema = :s GROUP BY tc.table_name",
        params={"s": W},
    ).set_index("table_name")
    present = []
    for t in WAREHOUSE_TABLES:
        if not table_exists(t):
            r.line("FAIL", f"{t:18} missing — load a dataset: scripts/load_dataset.py <mapping> --reset")
            continue
        present.append(t)
        rows = scalar(f"SELECT COUNT(*) FROM {W}.{t}")
        pk = int(keys.pk.get(t, 0))
        fk = int(keys.fk.get(t, 0))
        empty_ok = rows == 0 and (t in NO_SOURCE_DATA or t in empty_ok_tables)
        status = "FAIL" if (rows == 0 and not empty_ok) or pk == 0 else "PASS"
        note = (empty_ok_tables.get(t, "EMPTY (no source data for this table)") if empty_ok
                else "EMPTY" if rows == 0 else f"{rows:>9,} rows")
        r.line(status, f"{t:18} {note}   primary key: {'yes' if pk else 'NO'}   foreign keys: {fk}")
    if present and "fact_sales" in present:
        rng = read_sql(f"SELECT MIN(transaction_date) AS lo, MAX(transaction_date) AS hi FROM {W}.fact_sales")
        print(f"  Sales date range: {rng.lo[0]} to {rng.hi[0]}")
    return present


def check_nulls(r, tables):
    section("3. Missing values (NULLs)")
    for t in tables:
        cols = read_sql(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = :s AND table_name = :t ORDER BY ordinal_position",
            params={"s": W, "t": t},
        ).column_name.tolist()
        expr = ", ".join(f'COUNT(*) - COUNT("{c}") AS "{c}"' for c in cols)
        nulls = read_sql(f"SELECT {expr} FROM {W}.{t}").iloc[0]
        nulls = nulls[nulls > 0]
        if nulls.empty:
            r.line("PASS", f"{t:18} no missing values")
        else:
            detail = ", ".join(f"{c} ({int(n):,})" for c, n in nulls.items())
            r.line("WARN", f"{t:18} missing values in: {detail}")


def check_business_rules(r, tables, real_cost):
    section("4. Business rules")
    if "fact_sales_items" not in tables:
        r.line("FAIL", "Skipped — warehouse tables are missing")
        return
    if real_cost is None:  # no load report: decide from the data
        real_cost = bool(scalar(f"SELECT COUNT(*) FROM {W}.fact_sales_items WHERE unit_cost IS NOT NULL"))
    for desc, sql in BUSINESS_RULES + (REAL_COST_RULES if real_cost else NO_COST_RULES):
        bad = int(scalar(sql))
        r.line("PASS" if bad == 0 else "FAIL", desc + ("" if bad == 0 else f" — {bad:,} rows break this rule"))


def check_analytics(r, mods):
    section(f"5. Analytics results ({ANALYTICS_SCHEMA})")
    skip = skipped_tables(mods)
    present = {t for t in ANALYTICS_TABLES if table_exists(t)}
    missing = [t for t in ANALYTICS_TABLES if t not in present and t not in skip]
    for t in ANALYTICS_TABLES:
        if t in skip:
            if t in present:
                r.line("FAIL", f"{t:38} exists, but its module is BLOCKED for this dataset — a stale result from "
                               f"an earlier dataset; re-run run_full_pipeline.py (it drops these)")
            else:
                r.line("PASS", f"{t:38} not built for this dataset ({skip[t]})")
            continue
        if t not in present:
            continue
        rows = scalar(f'SELECT COUNT(*) FROM {ANALYTICS_SCHEMA}."{t}"')
        if rows == 0 and t in MAY_BE_EMPTY:
            r.line("PASS", f"{t:38} {rows:>6,} rows ({MAY_BE_EMPTY[t]} — a valid result)")
        else:
            r.line("PASS" if rows else "FAIL", f"{t:38} {rows:>6,} rows")
    if missing:
        r.line("WARN", f"{len(missing)} result table(s) missing: {', '.join(missing)} — run run_full_pipeline.py")

    A = ANALYTICS_SCHEMA
    customer_tables = ["customer_features", "customer_features_current", "customer_churn_scores", "customer_clv",
                       "customer_segments", "customer_scorecard"]
    consistency = [
        ("Every scored customer has churn, CLV and scorecard rows",
         f"SELECT COUNT(DISTINCT n) FROM (SELECT COUNT(*) n FROM {A}.customer_features UNION ALL "
         f"SELECT COUNT(*) FROM {A}.customer_features_current UNION ALL "
         f"SELECT COUNT(*) FROM {A}.customer_churn_scores UNION ALL SELECT COUNT(*) FROM {A}.customer_clv UNION ALL "
         f"SELECT COUNT(*) FROM {A}.customer_segments UNION ALL SELECT COUNT(*) FROM {A}.customer_scorecard) x", 1,
         customer_tables),
        ("Every churn score comes with its reasons",
         f"SELECT (SELECT COUNT(*) FROM {A}.customer_churn_scores) - "
         f"(SELECT COUNT(DISTINCT customer_id) FROM {A}.customer_churn_reasons)", 0,
         ["customer_churn_scores", "customer_churn_reasons"]),
        ("Weekly forecast has every forecast week of every product",
         f"SELECT (SELECT COUNT(*) FROM {A}.demand_forecast_output) * "
         f"(SELECT MAX(step_week) FROM {A}.demand_forecast_weekly) - (SELECT COUNT(*) FROM {A}.demand_forecast_weekly)",
         0, ["demand_forecast_output", "demand_forecast_weekly"]),
        ("Forecast ranges contain the forecast (low <= forecast <= high)",
         f"SELECT COUNT(*) FROM {A}.demand_forecast_weekly "
         f"WHERE forecast_low > forecast_qty OR forecast_high < forecast_qty OR forecast_low < 0", 0,
         ["demand_forecast_weekly"]),
        ("Scored customers all exist in the warehouse",
         f"SELECT COUNT(*) FROM {A}.customer_scorecard s LEFT JOIN {W}.dim_customer c USING (customer_id) "
         f"WHERE c.customer_id IS NULL", 0, ["customer_scorecard"]),
        ("Demand forecast covers every product in the demand feature set",
         f"SELECT (SELECT COUNT(DISTINCT product_id) FROM {A}.demand_features) - "
         f"(SELECT COUNT(*) FROM {A}.demand_forecast_output)", 0, ["demand_features", "demand_forecast_output"]),
        ("Churn risk scores are between 0 and 1",
         f"SELECT COUNT(*) FROM {A}.customer_churn_scores WHERE churn_risk_score < 0 OR churn_risk_score > 1", 0,
         ["customer_churn_scores"]),
        ("Projected CLV is never negative",
         f"SELECT COUNT(*) FROM {A}.customer_clv WHERE projected_min_clv < 0", 0, ["customer_clv"]),
        ("Category report matches warehouse revenue",
         f"SELECT CASE WHEN ABS((SELECT SUM(revenue) FROM {A}.profit_by_category) - "
         f"(SELECT SUM(net_sales) FROM {W}.fact_sales_items)) < 1 THEN 0 ELSE 1 END", 0, ["profit_by_category"]),
        ("Category report matches warehouse estimated minimum profit",
         f"SELECT CASE WHEN ABS((SELECT SUM(est_min_gross_profit) FROM {A}.profit_by_category) - "
         f"(SELECT SUM(estimated_min_gross_profit) FROM {W}.fact_sales_items)) < 1 THEN 0 ELSE 1 END", 0,
         ["profit_by_category"]),
    ]
    for desc, sql, expected, needs in consistency:
        if not all(t in present for t in needs):
            continue  # its tables are skipped for this dataset or not built yet (reported above)
        ok = int(scalar(sql)) == expected
        r.line("PASS" if ok else "FAIL",
               desc + ("" if ok else " — results are out of date; re-run run_full_pipeline.py"))


def preview(table, limit):
    schema = schema_for(table)
    section(f"Preview: {schema}.{table} (first {limit} rows)")
    if not table_exists(table):
        print(f"  Table {schema}.{table} does not exist.")
        return
    total = scalar(f'SELECT COUNT(*) FROM {schema}."{table}"')
    df = read_sql(f'SELECT * FROM {schema}."{table}" LIMIT :n', params={"n": limit})
    with pd.option_context("display.max_columns", None, "display.width", 200):
        print(df.to_string(index=False))
    print(f"  ({total:,} rows in total)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", help="also print the first rows of this table")
    parser.add_argument("--limit", type=int, default=10, help="rows to preview (default 10)")
    args = parser.parse_args()

    r = Report()
    try:
        check_connection(r)
    except Exception as e:  # connection problems are the most common failure; explain them plainly
        print(f"  [FAIL] Could not connect to PostgreSQL: {str(e).splitlines()[0]}")
        print("         Check that the PostgreSQL service is running and PGPASSWORD in .env is correct.")
        sys.exit(1)

    name, mods, real_cost, empty_ok_tables = loaded_dataset()
    print(f"\nLoaded dataset: {name}" if name else
          "\nNo reports/loaded_dataset.json (old build script): every result table is expected.")
    tables = check_warehouse(r, empty_ok_tables)
    check_nulls(r, tables)
    check_business_rules(r, tables, real_cost)
    check_analytics(r, mods)
    if args.table:
        preview(args.table, args.limit)

    c = r.counts
    print(f"\n=== Summary: {c['PASS']} passed, {c['WARN']} warnings, {c['FAIL']} failed ===")
    get_engine().dispose()
    sys.exit(1 if c["FAIL"] else 0)


if __name__ == "__main__":
    main()
