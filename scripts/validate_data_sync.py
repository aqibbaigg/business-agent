"""
Business Agent — Final Data Synchronization Validation

Last step of run_full_pipeline.py. validate_and_explore.py checks the
warehouse before any model runs; this script runs after every output exists
(forecast, profit tables, Power BI exports) and proves four things
(the checks on the Power BI CSVs are SKIP while the export is switched off):

  1. Invoices/transactions: how many there are, and that every invoice total
     equals the sum of its lines (gross, discount, net, estimated min profit).
  2. fact_sales_flat.csv: what one row is, why it has the row count it has,
     and that the joins added or lost nothing.
  3. The two discount-rate metrics: the exact formula behind each, and why
     they differ for the same category.
  4. The demand-forecast products: 200 unique products, trained and forecast.

Nothing here changes data or results. Money is reconciled inside PostgreSQL
on the NUMERIC(14,2) columns, so warehouse comparisons are exact (tolerance
0); CSV values are summed with math.fsum and compared at the cent.

Data classes (shown in every heading):
  ACTUAL       real source data (revenue, discount, counts, keys)
  ESTIMATE     estimated minimum profit (the source has no real cost)
  AGGREGATE    analytical aggregates built by the pipeline
  FORECAST     forecast outputs

Writes reports/validation_report.json. Exit code 1 if any check FAILs.
"""

import importlib.util
import json
import math
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db import ANALYTICS_SCHEMA, WAREHOUSE_SCHEMA, read_sql, read_table, table_exists  # noqa: E402
from settings import SETTINGS  # noqa: E402

W, A = WAREHOUSE_SCHEMA, ANALYTICS_SCHEMA
FLAT_CSV = ROOT / "bi_analytics" / "exports" / "fact_sales_flat.csv"
FORECAST_CSV = ROOT / "bi_analytics" / "exports" / "demand_forecast_output.csv"
REPORT_JSON = ROOT / "reports" / "validation_report.json"
# Power BI export switched off in config/pipeline_settings.toml [pipeline]: the CSVs are an older snapshot
EXPORT_ON = SETTINGS.get("pipeline", {}).get("power_bi_export", True)
EXPORT_OFF_WHY = "Power BI export switched off (power_bi_export = false in config/pipeline_settings.toml)"
STORED_ROUNDING = 0.005 + 1e-9   # analytics tables store metrics rounded to 2 dp
WEIGHTING_TOL_PP = 0.05          # see section 3: residual from 2-dp rounding of line discount_pct


def load_demand_fe():
    """The demand feature-engineering module, so section 4 reuses its constants and week logic."""
    path = ROOT / "ml" / "demand_forecast" / "feature_engineering.py"
    spec = importlib.util.spec_from_file_location("demand_feature_engineering", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Report:
    def __init__(self):
        self.checks = []

    def check(self, section, name, status, detail, data_class):
        assert status in ("PASS", "WARN", "FAIL", "SKIP")
        self.checks.append({"section": section, "check": name, "status": status,
                            "detail": detail, "data_class": data_class})
        print(f"  [{status}] {name}" + (f" — {detail}" if detail else ""))
        return status

    def status_of(self, section):
        s = {c["status"] for c in self.checks if c["section"] == section}
        return "FAIL" if "FAIL" in s else "WARN" if "WARN" in s else "PASS"

    def overall(self):
        s = {c["status"] for c in self.checks}
        return "FAIL" if "FAIL" in s else "PASS WITH WARNINGS" if "WARN" in s else "PASS"


def money(x):
    return f"${Decimal(x):,.2f}"


def one(query):
    return read_sql(query).iloc[0]


# ---------------------------------------------------------------------
# 1. Invoice / transaction validation
# ---------------------------------------------------------------------

def validate_invoices(r):
    sec = 1
    print("=== 1. Invoice / Transaction Validation  [ACTUAL + ESTIMATE] ===")
    print("Invoice key: fact_sales.transaction_id (PRIMARY KEY; source basket_id).")
    print("Line table:  fact_sales_items (PRIMARY KEY sales_item_id; FK transaction_id -> fact_sales)\n")

    k = one(f"""SELECT COUNT(*) AS rows, COUNT(DISTINCT transaction_id) AS uniq,
                       COUNT(*) - COUNT(transaction_id) AS nulls
                FROM {W}.fact_sales""")
    dups = int(k.rows - k.nulls - k.uniq)
    print(f"  Sales (invoice) rows:      {int(k.rows):,}")
    print(f"  Unique transactions:       {int(k.uniq):,}")
    print(f"  Duplicate transaction IDs: {dups:,}")
    print(f"  Null transaction IDs:      {int(k.nulls):,}")
    r.check(sec, "transaction_id unique and non-null", "PASS" if dups == 0 and k.nulls == 0 else "FAIL",
            f"{int(k.uniq):,} unique of {int(k.rows):,} rows", "ACTUAL")

    # 1.2 every invoice total vs the sum of its lines, exact NUMERIC arithmetic (nothing rounded)
    m = one(f"""
        WITH l AS (
            SELECT transaction_id, SUM(gross_amount) AS gross, SUM(retailer_discount_amount) AS disc,
                   SUM(net_sales) AS net, SUM(estimated_min_gross_profit) AS est_gp
            FROM {W}.fact_sales_items GROUP BY transaction_id)
        SELECT COUNT(*) AS invoices,
               SUM(ABS(s.total_gross_amount - l.gross))::text AS gross_diff,
               SUM(ABS(s.total_discount - l.disc))::text AS disc_diff,
               SUM(ABS(s.total_net_amount - l.net))::text AS net_diff,
               SUM(ABS(COALESCE(s.estimated_min_gross_profit, 0) - COALESCE(l.est_gp, 0)))::text AS gp_diff,
               COUNT(*) FILTER (WHERE s.total_gross_amount <> l.gross OR s.total_discount <> l.disc
                                   OR s.total_net_amount <> l.net
                                   OR s.estimated_min_gross_profit IS DISTINCT FROM l.est_gp) AS bad_invoices
        FROM {W}.fact_sales s JOIN l USING (transaction_id)""")
    print("\n  Invoice totals vs SUM(lines), absolute difference summed over all invoices (exact, tolerance 0):")
    diffs = {"Gross": m.gross_diff, "Discount": m.disc_diff, "Net sales": m.net_diff,
             "Estimated minimum profit": m.gp_diff}
    for label, v in diffs.items():
        print(f"    {label + ' difference:':<38}{money(v)}")
    ok = all(Decimal(v) == 0 for v in diffs.values()) and m.bad_invoices == 0
    r.check(sec, "invoice totals = sum of line items (gross, discount, net)",
            "PASS" if all(Decimal(diffs[x]) == 0 for x in ("Gross", "Discount", "Net sales")) else "FAIL",
            f"{int(m.bad_invoices):,} of {int(m.invoices):,} invoices differ", "ACTUAL")
    r.check(sec, "invoice estimated minimum profit = sum of line estimates",
            "PASS" if Decimal(m.gp_diff) == 0 else "FAIL",
            "NULL (no cost estimate) treated as 0 on both sides; NULL pattern compared exactly", "ESTIMATE")

    # 1.3 revenue three ways
    rev = one(f"""SELECT (SELECT SUM(total_net_amount) FROM {W}.fact_sales)::text AS invoice_rev,
                         (SELECT SUM(net_sales) FROM {W}.fact_sales_items)::text AS line_rev,
                         (SELECT SUM(revenue) FROM {A}.profit_by_category)::text AS pipeline_rev""")
    inv_rev, line_rev = Decimal(rev.invoice_rev), Decimal(rev.line_rev)
    # profit_by_category stores revenue rounded to 2 dp; sums of 2-dp amounts are exact at 2 dp
    pipe_rev = Decimal(rev.pipeline_rev).quantize(Decimal("0.01"))
    diff = max(inv_rev, line_rev, pipe_rev) - min(inv_rev, line_rev, pipe_rev)
    print(f"\n  Invoice-level revenue:  {money(inv_rev)}   (SUM fact_sales.total_net_amount)")
    print(f"  Line-level revenue:     {money(line_rev)}   (SUM fact_sales_items.net_sales)")
    print(f"  Pipeline revenue:       {money(pipe_rev)}   (SUM business_agent_analytics.profit_by_category.revenue)")
    print(f"  Difference:             {money(diff)}")
    r.check(sec, "revenue reconciles: invoices = lines = pipeline", "PASS" if diff == 0 else "FAIL",
            f"{money(inv_rev)}", "ACTUAL")

    # 1.4 relationships
    rel = one(f"""SELECT
        (SELECT COUNT(*) FROM {W}.fact_sales_items i
          WHERE NOT EXISTS (SELECT 1 FROM {W}.fact_sales s WHERE s.transaction_id = i.transaction_id)) AS orphan_lines,
        (SELECT COUNT(*) FROM {W}.fact_sales s
          WHERE NOT EXISTS (SELECT 1 FROM {W}.fact_sales_items i WHERE i.transaction_id = s.transaction_id)) AS empty_invoices,
        (SELECT COUNT(*) FROM {W}.fact_sales_items) AS lines""")
    print(f"\n  Sales lines:             {int(rel.lines):,}  "
          f"(avg {rel.lines / k.uniq:.2f} lines per transaction)")
    print(f"  Orphan sales lines:      {int(rel.orphan_lines):,}")
    print(f"  Invoices without lines:  {int(rel.empty_invoices):,}")
    r.check(sec, "no orphan sales lines", "PASS" if rel.orphan_lines == 0 else "FAIL",
            f"{int(rel.orphan_lines):,}", "ACTUAL")
    r.check(sec, "no invoices without lines", "PASS" if rel.empty_invoices == 0 else "FAIL",
            f"{int(rel.empty_invoices):,}", "ACTUAL")
    print()
    return {"unique_transactions": int(k.uniq), "duplicate_transactions": dups, "null_transactions": int(k.nulls),
            "sales_lines": int(rel.lines), "invoice_line_differences": {x: str(v) for x, v in diffs.items()},
            "invoice_revenue": str(inv_rev), "line_revenue": str(line_rev), "pipeline_revenue": str(pipe_rev),
            "orphan_lines": int(rel.orphan_lines), "invoices_without_lines": int(rel.empty_invoices),
            "invoice_line_ok": ok, "revenue_ok": diff == 0}


# ---------------------------------------------------------------------
# 2. fact_sales_flat grain
# ---------------------------------------------------------------------

def validate_sales_flat(r):
    sec = 2
    grain = "one sales line (one product in one transaction) = one fact_sales_items row"
    print("=== 2. fact_sales_flat Grain Validation  [ACTUAL + ESTIMATE] ===")
    print("Built by bi_analytics/export_powerbi_datasets.py: export_sales_flat():")
    print("  fact_sales_items                        (base: one row per sales line, PK sales_item_id)")
    print("    INNER JOIN fact_sales   ON transaction_id  (many lines -> one invoice)")
    print("    INNER JOIN dim_product  ON product_id      (many lines -> one product)")
    print("    INNER JOIN dim_customer ON customer_id     (many lines -> one customer)")
    print("    LEFT  JOIN dim_location ON location_id     (many lines -> one store)")
    print("  No filter, no aggregation, no de-duplication. Every join is many-to-one on a primary key,")
    print("  so it can neither multiply rows nor (with FKs enforced) drop them.\n")

    if not FLAT_CSV.exists():
        r.check(sec, "fact_sales_flat.csv exists", "FAIL", f"missing: {FLAT_CSV} (run the export)", "ACTUAL")
        print()
        return {"rows": None, "grain": grain}

    flat = pd.read_csv(FLAT_CSV, usecols=["transaction_id", "product_id", "customer_id", "location_id",
                                          "net_sales", "gross_amount", "retailer_discount_amount",
                                          "estimated_min_gross_profit"],
                       dtype={"transaction_id": str})
    rows = len(flat)
    src = one(f"""SELECT
        (SELECT COUNT(*) FROM {W}.fact_sales_items) AS item_rows,
        (SELECT COUNT(*) FROM {W}.fact_sales_items i
           JOIN {W}.fact_sales s USING (transaction_id)
           JOIN {W}.dim_product p ON p.product_id = i.product_id
           JOIN {W}.dim_customer c ON c.customer_id = s.customer_id
           LEFT JOIN {W}.dim_location l ON l.location_id = s.location_id) AS join_rows,
        (SELECT COUNT(*) - COUNT(DISTINCT (transaction_id, product_id)) FROM {W}.fact_sales_items) AS src_dup_keys,
        (SELECT SUM(net_sales)::text FROM {W}.fact_sales_items) AS src_net,
        (SELECT SUM(gross_amount)::text FROM {W}.fact_sales_items) AS src_gross,
        (SELECT SUM(retailer_discount_amount)::text FROM {W}.fact_sales_items) AS src_disc,
        (SELECT SUM(estimated_min_gross_profit)::text FROM {W}.fact_sales_items) AS src_gp""")
    print(f"  Rows:                        {rows:,}")
    print(f"  Declared grain:              {grain}")
    print(f"  Source sales-line rows:      {int(src.item_rows):,}  (business_agent.fact_sales_items)")
    print(f"  Same joins re-run in SQL:    {int(src.join_rows):,}")
    print(f"  Difference (CSV - source):   {rows - int(src.item_rows):+,}")
    if rows == src.item_rows == src.join_rows:
        why = "equal: the export keeps every sales line exactly once"
        status = "PASS"
    elif src.join_rows == src.item_rows:
        why = "warehouse joins are 1:1 but the CSV differs: the export is stale or was edited — re-run it"
        status = "FAIL"
    else:
        why = f"joins drop {int(src.item_rows - src.join_rows):,} lines (missing dimension rows)"
        status = "FAIL"
    r.check(sec, "row count = source sales lines", status, why, "ACTUAL")

    # 2.3 grain key. The CSV has no sales_item_id, so the natural key transaction_id + product_id is used.
    # The schema does not force it unique; the check is that the export has exactly as many
    # duplicates as the warehouse (any extra would mean a join fanned out).
    flat_dups = int(flat.duplicated(["transaction_id", "product_id"]).sum())
    print(f"\n  Grain key in the CSV:        transaction_id + product_id  (sales_item_id is not exported)")
    print(f"  Duplicate grain keys in CSV: {flat_dups:,}   (warehouse: {int(src.src_dup_keys):,})")
    if flat_dups != src.src_dup_keys:
        r.check(sec, "no duplicate grain keys", "FAIL",
                f"CSV {flat_dups:,} vs warehouse {int(src.src_dup_keys):,}: rows were multiplied or lost", "ACTUAL")
    elif flat_dups:
        r.check(sec, "no duplicate grain keys", "WARN",
                f"{flat_dups:,} repeat basket+product lines exist in the source itself (allowed by the schema)", "ACTUAL")
    else:
        r.check(sec, "no duplicate grain keys", "PASS",
                "each basket+product appears once (true in this data, not enforced by the schema)", "ACTUAL")

    # money carried through unchanged
    print("\n  Totals carried through the export (CSV summed with fsum, compared at the cent):")
    money_ok = True
    for col, exact in [("net_sales", src.src_net), ("gross_amount", src.src_gross),
                       ("retailer_discount_amount", src.src_disc), ("estimated_min_gross_profit", src.src_gp)]:
        csv_total = Decimal(str(round(math.fsum(flat[col].dropna()), 2)))
        d = csv_total - Decimal(exact)
        money_ok &= d == 0
        print(f"    {col:<28} CSV {money(csv_total):>16}   warehouse {money(exact):>16}   diff {money(d)}")
    r.check(sec, "CSV money totals = warehouse totals", "PASS" if money_ok else "FAIL", "", "ACTUAL")

    # 2.4 key relationships
    dims = read_sql(f"SELECT transaction_id, customer_id, location_id FROM {W}.fact_sales")
    prods = set(read_sql(f"SELECT product_id FROM {W}.dim_product").product_id)
    custs = set(read_sql(f"SELECT customer_id FROM {W}.dim_customer").customer_id)
    locs = set(read_sql(f"SELECT location_id FROM {W}.dim_location").location_id)
    tx = set(dims.transaction_id)
    orphans = {
        "transaction_id": int((~flat.transaction_id.isin(tx)).sum()),
        "product_id": int((~flat.product_id.isin(prods)).sum()),
        "customer_id": int((~flat.customer_id.isin(custs)).sum()),
        "location_id": int((flat.location_id.notna() & ~flat.location_id.isin(locs)).sum()),
    }
    null_loc = int(flat.location_id.isna().sum())
    # a customer/store that exists but is not the one on the invoice is also an invalid reference
    chk = flat[["transaction_id", "customer_id", "location_id"]].merge(
        dims, on="transaction_id", how="left", suffixes=("", "_inv"))
    wrong_cust = int((chk.customer_id != chk.customer_id_inv).sum())
    wrong_loc = int((chk.location_id.fillna(-1) != chk.location_id_inv.fillna(-1)).sum())
    print("\n  Orphan keys in fact_sales_flat:")
    for kname, n in orphans.items():
        print(f"    {kname:<15} {n:,}")
    print(f"    (location_id NULL: {null_loc:,} — allowed, column is nullable)")
    print(f"  Rows whose customer differs from their invoice: {wrong_cust:,}")
    print(f"  Rows whose store differs from their invoice:    {wrong_loc:,}")
    bad = sum(orphans.values()) + wrong_cust + wrong_loc
    r.check(sec, "flat table keys valid and consistent with invoices", "PASS" if bad == 0 else "FAIL",
            f"{bad:,} invalid references", "ACTUAL")
    print()
    return {"rows": rows, "grain": grain, "source_rows": int(src.item_rows), "duplicate_grain_keys": flat_dups,
            "orphans": orphans, "source_ok": status == "PASS"}


# ---------------------------------------------------------------------
# 3. Discount-rate definitions
# ---------------------------------------------------------------------

METRIC_A = {
    "name": "discount_rate_pct (Profit Intelligence) — weighted discount rate",
    "script": "ml/profit_optimization/profit_intelligence.py, summarize()",
    "output": "business_agent_analytics.profit_by_category.discount_rate_pct (Power BI: profit_by_category.csv)",
    "source": "business_agent.fact_sales_items (joined to fact_sales and dim_product)",
    "columns": "retailer_discount_amount, gross_amount",
    "aggregation": "sum of money per category, then one ratio (each line weighted by its gross value)",
    "formula": "SUM(retailer_discount_amount) / SUM(gross_amount) x 100",
}
METRIC_B = {
    "name": "avg_discount_pct (Discount Optimization) — simple average of line discount %",
    "script": "ml/profit_optimization/discount_optimization.py, current_discount_by_category()",
    "output": "business_agent_analytics.discount_optimization_recommendations.avg_discount_pct "
              "(Power BI: discount_optimization_recommendations.csv)",
    "source": "business_agent.fact_sales_items (joined to dim_product)",
    "columns": "discount_pct (per line = retailer_discount_amount / gross_amount x 100, stored at 2 dp)",
    "aggregation": "unweighted mean over lines (a $0.50 line counts as much as a $50 line)",
    "formula": "AVG(discount_pct)",
}


def validate_discount_metrics(r):
    sec = 3
    print("=== 3. Discount Rate Definition Validation  [ACTUAL inputs -> AGGREGATE metrics] ===")
    for label, m in (("Metric A", METRIC_A), ("Metric B", METRIC_B)):
        print(f"  {label}: {m['name']}")
        for key in ("script", "output", "source", "columns", "aggregation", "formula"):
            print(f"    {key.capitalize() + ':':<13}{m[key]}")
    print("  Proof column 'B weighted' = SUM(discount_pct x gross_amount) / SUM(gross_amount): the SAME line")
    print("  discount_pct as Metric B, weighted like Metric A. If it lands on A, the whole A-B gap is weighting.\n")

    calc = read_sql(f"""
        SELECT p.category,
               SUM(i.retailer_discount_amount) / SUM(i.gross_amount) * 100 AS a_calc,
               AVG(i.discount_pct) AS b_calc,
               SUM(i.discount_pct * i.gross_amount) / SUM(i.gross_amount) AS b_weighted,
               COUNT(*) AS lines
        FROM {W}.fact_sales_items i JOIN {W}.dim_product p USING (product_id)
        GROUP BY p.category""")
    a_stored = read_table("profit_by_category")[["category", "discount_rate_pct"]]
    b_stored = read_table("discount_optimization_recommendations")[["category", "avg_discount_pct"]]
    df = (calc.merge(a_stored, on="category", how="outer", indicator="ia")
              .merge(b_stored, on="category", how="outer", indicator="ib")
              .sort_values("lines", ascending=False))
    missing = df[(df.ia != "both") | (df.ib != "both")]
    r.check(sec, "both metrics cover the same categories", "PASS" if missing.empty else "FAIL",
            f"{len(df)} categories" + (f"; mismatched: {sorted(missing.category)}" if len(missing) else ""),
            "AGGREGATE")

    df["a_repro"] = (df.a_calc - df.discount_rate_pct).abs() <= STORED_ROUNDING
    df["b_repro"] = (df.b_calc - df.avg_discount_pct).abs() <= STORED_ROUNDING
    df["diff_pp"] = df.discount_rate_pct - df.avg_discount_pct
    df["weighting_gap"] = (df.b_weighted - df.a_calc).abs()
    df["status"] = ["EXPLAINED" if ar and br and wg <= WEIGHTING_TOL_PP else "INVESTIGATE"
                    for ar, br, wg in zip(df.a_repro, df.b_repro, df.weighting_gap)]

    print(f"  {'Category':<20}{'Lines':>10}{'Metric A':>10}{'Metric B':>10}{'A - B':>9}"
          f"{'B weighted':>12}{'Reproduced':>12}  Status")
    for _, x in df.iterrows():
        rep = "yes" if x.a_repro and x.b_repro else "NO"
        print(f"  {x.category:<20}{int(x.lines):>10,}{x.discount_rate_pct:>9.2f}%{x.avg_discount_pct:>9.2f}%"
              f"{x.diff_pp:>+8.2f}{x.b_weighted:>11.2f}%{rep:>12}  {x.status}")

    g = df[df.category == "GROCERY"]
    if len(g):
        g = g.iloc[0]
        print(f"\n  GROCERY worked example: A = {g.discount_rate_pct:.2f}%, B = {g.avg_discount_pct:.2f}%, "
              f"difference {g.diff_pp:+.2f} percentage points.")
        print(f"  Weighting B's own line discounts by gross value gives {g.b_weighted:.2f}% (A = {g.a_calc:.2f}%), "
              f"so the gap is the weighting:")
        print("  higher-value grocery lines carry deeper discounts than the average line.")

    n_repro = int((df.a_repro & df.b_repro).sum())
    n_expl = int((df.status == "EXPLAINED").sum())
    r.check(sec, "stored metrics reproduce from their documented formulas",
            "PASS" if n_repro == len(df) else "FAIL", f"{n_repro} of {len(df)} categories", "AGGREGATE")
    r.check(sec, "A vs B difference explained by weighting alone",
            "PASS" if n_expl == len(df) else "WARN",
            f"{n_expl} of {len(df)} categories (max residual "
            f"{df.weighting_gap.max():.3f} pp, from 2-dp rounding of line discount_pct)", "AGGREGATE")
    print("  Names kept as is (Power BI reads these columns); definitions documented in both scripts.")
    print("  Clearer names if the Power BI file is ever rebuilt: 'Weighted Discount Rate %' (A), "
          "'Average Line Discount %' (B).\n")
    return {"metric_a": METRIC_A, "metric_b": METRIC_B, "categories": len(df),
            "reproduced": n_repro, "explained": n_expl,
            "by_category": df[["category", "lines", "discount_rate_pct", "avg_discount_pct", "diff_pp",
                               "b_weighted", "status"]].round(4).to_dict("records")}


# ---------------------------------------------------------------------
# 4. Forecast products
# ---------------------------------------------------------------------

def validate_forecast_products(r):
    sec = 4
    fe = load_demand_fe()
    n = fe.TOP_N_PRODUCTS
    print("=== 4. Forecast Product Validation  [ACTUAL selection -> FORECAST outputs] ===")
    print("Product key: dim_product.product_id (PRIMARY KEY). sku is also UNIQUE NOT NULL in the schema,")
    print("so product_id and sku map one-to-one.")
    print(f"Selection: ml/demand_forecast/feature_engineering.py — top {n} product_id by SUM(net_sales) over")
    print("fact_sales_items (GROUP BY product_id ... LIMIT n), re-run here with the same query.\n")

    ranked = read_sql(f"""SELECT i.product_id, SUM(i.net_sales) AS net_sales
                          FROM {W}.fact_sales_items i GROUP BY i.product_id
                          ORDER BY SUM(i.net_sales) DESC LIMIT :n""", params={"n": n + 1})
    n = min(n, len(ranked))   # a dataset with fewer products than TOP_N forecasts all of them
    top, nxt = ranked.head(n), ranked.iloc[n] if len(ranked) > n else None
    uniq, nulls = top.product_id.nunique(), int(top.product_id.isna().sum())
    dup = len(top) - nulls - uniq
    print(f"  Top products selected:  {len(top)}")
    print(f"  Unique product_ids:     {uniq}")
    print(f"  Duplicate product_ids:  {dup}")
    print(f"  Null product_ids:       {nulls}")
    r.check(sec, f"top {n} selection is {n} unique products",
            "PASS" if len(top) == n and uniq == n and dup == 0 and nulls == 0 else "FAIL",
            f"{uniq} unique", "ACTUAL")
    if nxt is not None:
        tie = top.net_sales.iloc[-1] == nxt.net_sales
        print(f"  Cut-off: #{n} sells ${top.net_sales.iloc[-1]:,.2f}, #{n + 1} sells ${nxt.net_sales:,.2f}")
        r.check(sec, "selection is deterministic (no tie at the cut-off)", "WARN" if tie else "PASS",
                "tie: LIMIT may pick either product" if tie else "", "ACTUAL")

    prod = read_sql(f"SELECT product_id, sku FROM {W}.dim_product")
    sel = top.merge(prod, on="product_id", how="left")
    sku_u, sku_null = sel.sku.nunique(), int(sel.sku.isna().sum())
    sku_dup = len(sel) - sku_null - sku_u
    print(f"\n  Unique SKUs:            {sku_u}")
    print(f"  Duplicate SKUs:         {sku_dup}")
    print(f"  Null SKUs:              {sku_null}")
    r.check(sec, "selected products have unique, non-null SKUs",
            "PASS" if sku_u == n and sku_dup == 0 and sku_null == 0 else "FAIL", f"{sku_u} unique", "ACTUAL")

    # 4.4 product-week grid, stage by stage
    dates = read_table("dim_date", parse_dates=["date_key"])
    weeks = fe.complete_weeks(dates)
    drop = max(fe.LAGS)
    feat = read_sql(f"SELECT product_id, week_start, week_index FROM {A}.demand_features",
                    parse_dates=["week_start"])
    f_products, f_weeks = feat.product_id.nunique(), feat.week_start.nunique()
    per_product = feat.groupby("product_id").size()
    f_dup = int(feat.duplicated(["product_id", "week_start"]).sum())
    print("\n  Product x week grid:")
    print(f"    Stage 1, full grid:      {n} products x {len(weeks)} complete Mon-Sun weeks "
          f"({weeks.min().date()} to {weeks.max().date()}) = {n * len(weeks):,} rows")
    print(f"    Stage 2, features added: the first {drop} weeks per product are dropped "
          f"(lag_{drop} needs {drop} weeks of history)")
    print(f"    Expected final rows:     {n} x ({len(weeks)} - {drop}) = {n * (len(weeks) - drop):,}")
    print(f"    demand_features actual:  {len(feat):,} rows, {f_products} products, {f_weeks} weeks "
          f"({feat.week_start.min().date()} to {feat.week_start.max().date()}), "
          f"week_index {feat.week_index.min()}-{feat.week_index.max()}")
    print(f"    Duplicate product-weeks: {f_dup}")
    grid_ok = (len(feat) == n * (len(weeks) - drop) and f_products == n and f_weeks == len(weeks) - drop
               and f_dup == 0 and (per_product == len(weeks) - drop).all())
    r.check(sec, "training grid = products x weeks, no duplicates", "PASS" if grid_ok else "FAIL",
            f"{len(feat):,} = {f_products} x {f_weeks}", "AGGREGATE")
    feat_set, top_set = set(feat.product_id), set(top.product_id)
    r.check(sec, "trained products = top selection", "PASS" if feat_set == top_set else "FAIL",
            f"{len(feat_set - top_set)} extra, {len(top_set - feat_set)} missing", "AGGREGATE")

    # 4.5 forecast output
    fc = read_table("demand_forecast_output")
    fc_u = fc.product_id.nunique()
    fc_dup = len(fc) - fc_u
    fc_set = set(fc.product_id)
    extra, missing = fc_set - top_set, top_set - fc_set
    sku_mismatch = int((fc.merge(prod, on="product_id", how="left", suffixes=("", "_dim"))
                        .pipe(lambda x: x.sku.astype(str) != x.sku_dim.astype(str))).sum())
    print(f"\n  Forecast rows:                          {len(fc)}")
    print(f"  Unique product_ids:                     {fc_u}")
    print(f"  Duplicate product_ids:                  {fc_dup}")
    print(f"  Forecast products missing from Top {n}: {len(extra)}")
    print(f"  Top {n} products missing forecasts:     {len(missing)}")
    print(f"  Forecast SKU differs from dim_product:  {sku_mismatch}")
    fc_ok = len(fc) == n and fc_u == n and fc_dup == 0 and not extra and not missing and sku_mismatch == 0
    r.check(sec, "forecast covers exactly the top products, once each", "PASS" if fc_ok else "FAIL",
            f"{len(fc)} rows", "FORECAST")
    if not EXPORT_ON:
        r.check(sec, "Power BI forecast CSV = forecast table", "SKIP", EXPORT_OFF_WHY, "FORECAST")
    elif FORECAST_CSV.exists():
        csv_rows = len(pd.read_csv(FORECAST_CSV, usecols=["product_id"]))
        r.check(sec, "Power BI forecast CSV = forecast table", "PASS" if csv_rows == len(fc) else "FAIL",
                f"{csv_rows} rows", "FORECAST")
    print()
    return {"top_selected": len(top), "unique_product_ids": uniq, "duplicate_product_ids": dup,
            "unique_skus": sku_u, "grid_full_rows": n * len(weeks), "feature_rows": len(feat),
            "weeks_full": len(weeks), "weeks_after_lags": f_weeks, "forecast_rows": len(fc),
            "forecast_missing_from_top": len(extra), "top_missing_forecast": len(missing), "forecast_ok": fc_ok}


# ---------------------------------------------------------------------

def skipped(r, section, tables, label):
    """A module the loaded dataset can't support leaves no output tables: report SKIP, not FAIL."""
    missing = [t for t in tables if not table_exists(t)]
    if not missing:
        return None
    why = f"no {', '.join(missing)} (module not run for the loaded dataset: see reports/loaded_dataset.json)"
    print(f"=== {section}. {label} ===")
    r.check(section, f"{label} validation", "SKIP", why, "AGGREGATE")   # prints the [SKIP] line
    print()
    return {"skipped": why}


def skipped_export(r):
    """Power BI export switched off: its CSVs are an older snapshot, so section 2 is SKIP, not run on them."""
    print("=== 2. fact_sales_flat Grain Validation ===")
    r.check(2, "Power BI sales file validation", "SKIP", EXPORT_OFF_WHY, "ACTUAL")
    print()
    return {"skipped": EXPORT_OFF_WHY}


def main():
    r = Report()
    s1 = validate_invoices(r)
    s2 = validate_sales_flat(r) if EXPORT_ON else skipped_export(r)
    s3 = (skipped(r, 3, ["profit_by_category", "discount_optimization_recommendations"], "Discount metrics")
          or validate_discount_metrics(r))
    s4 = (skipped(r, 4, ["demand_features", "demand_forecast_output"], "Forecast products")
          or validate_forecast_products(r))
    overall = r.overall()
    pf = lambda ok: "PASS" if ok else "FAIL"  # noqa: E731

    bar = "=" * 60
    print(bar + "\nFINAL DATA SYNCHRONIZATION VALIDATION\n" + bar)
    print("\n1. INVOICE / TRANSACTION VALIDATION")
    print(f"   Unique transactions:          {s1['unique_transactions']:,}")
    print(f"   Duplicate transactions:       {s1['duplicate_transactions']:,}")
    print(f"   Sales lines:                  {s1['sales_lines']:,}")
    print(f"   Invoice-line reconciliation:  {pf(s1['invoice_line_ok'])}")
    print(f"   Revenue reconciliation:       {pf(s1['revenue_ok'])}  ({money(s1['line_revenue'])})")
    print("\n2. FACT_SALES_FLAT VALIDATION")
    if s2.get("skipped"):
        print(f"   SKIPPED: {s2['skipped']}")
    else:
        print(f"   Rows:                         {s2['rows']:,}" if s2.get("rows") is not None else "   Rows: missing")
        print(f"   Grain:                        {s2['grain']}")
    if s2.get("rows") is not None:
        print(f"   Duplicate grain keys:         {s2['duplicate_grain_keys']:,}")
        print(f"   Source reconciliation:        {pf(s2['source_ok'])}  "
              f"({s2['rows']:,} rows = {s2['source_rows']:,} sales lines)")
    print("\n3. DISCOUNT RATE VALIDATION")
    if s3.get("skipped"):
        print(f"   SKIPPED: {s3['skipped']}")
    else:
        print(f"   Metric A:                     {METRIC_A['formula']}  (weighted)")
        print(f"   Metric B:                     {METRIC_B['formula']}  (unweighted)")
        print(f"   Definitions documented:       YES")
        print(f"   Reproduced from formulas:     {s3['reproduced']} of {s3['categories']} categories")
        print(f"   Differences explained:        {'YES' if s3['explained'] == s3['categories'] else 'NO'} "
              f"({s3['explained']} of {s3['categories']})")
    print("\n4. FORECAST PRODUCT VALIDATION")
    if s4.get("skipped"):
        print(f"   SKIPPED: {s4['skipped']}")
    else:
        print(f"   Top products selected:        {s4['top_selected']}")
        print(f"   Unique product IDs:           {s4['unique_product_ids']}")
        print(f"   Duplicate product IDs:        {s4['duplicate_product_ids']}")
        print(f"   Unique SKUs:                  {s4['unique_skus']}")
        print(f"   Grid:                         {s4['grid_full_rows']:,} rows ({s4['weeks_full']} weeks) -> "
              f"{s4['feature_rows']:,} after lag warm-up ({s4['weeks_after_lags']} weeks)")
        print(f"   Forecast rows:                {s4['forecast_rows']}")
        print(f"   Forecast product reconciliation: {pf(s4['forecast_ok'])}")
    n_pass = sum(c["status"] == "PASS" for c in r.checks)
    n_warn = sum(c["status"] == "WARN" for c in r.checks)
    n_fail = sum(c["status"] == "FAIL" for c in r.checks)
    n_skip = sum(c["status"] == "SKIP" for c in r.checks)
    print(f"\nChecks: {len(r.checks)} | passed {n_pass} | warnings {n_warn} | failed {n_fail}"
          + (f" | skipped {n_skip}" if n_skip else ""))
    print("\n" + bar + f"\nOVERALL STATUS: {overall}\n" + bar)

    REPORT_JSON.parent.mkdir(exist_ok=True)
    REPORT_JSON.write_text(json.dumps({
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "overall_status": overall,
        "summary": {"checks": len(r.checks), "passed": n_pass, "warnings": n_warn, "failed": n_fail, "skipped": n_skip},
        "sections": {"1_invoices": s1, "2_fact_sales_flat": s2, "3_discount_metrics": s3, "4_forecast_products": s4},
        "checks": r.checks,
    }, indent=2, default=str), encoding="utf-8")
    print(f"Saved {REPORT_JSON.relative_to(ROOT)}")
    if overall == "FAIL":
        sys.exit(1)


if __name__ == "__main__":
    main()
