"""
Business Agent — BI Analytics
Power BI Dataset Export

Power BI works best with either (a) a clean star schema, or (b) fewer,
wider flat tables when the dataset is small enough that join performance
isn't a concern (ours is — a few thousand to tens of thousands of rows).
This script does the latter: pre-joins fact tables with their dimension
attributes so Power BI's data model stays simple (a handful of relationships
instead of a dozen), and copies every ML output into one folder so
there's a single place to point "Get Data > Folder" at.

Source: the PostgreSQL warehouse and analytics schemas (see db.py).
Output: bi_analytics/exports/  (CSV snapshots for the existing Power BI file;
Power BI can also connect to PostgreSQL directly and read the same tables).

Data: The Complete Journey — about 1.44M sale lines, so fact_sales_flat.csv
is large (a few hundred MB). It carries only the columns the reports use.
Profit columns are the labeled ESTIMATED MINIMUM (no real cost in the source);
the empty real-cost columns are left out.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import read_table, table_exists  # noqa: E402

OUT_DIR = "exports"


def export_sales_flat():
    """One wide fact table: every sale line item with product + customer
    attributes already attached. This is the main table for the Profit
    Intelligence and Sales pages."""
    sales = read_table("fact_sales", parse_dates=["transaction_date"])
    items = read_table("fact_sales_items")
    products = read_table("dim_product")
    customers = read_table("dim_customer")
    locations = read_table("dim_location")

    items = items[["transaction_id", "product_id", "quantity", "unit_price", "discount_pct", "net_sales",
                   "gross_amount", "retailer_discount_amount", "coupon_disc",
                   "estimated_max_line_cost", "estimated_min_gross_profit"]]
    flat = items.merge(sales[["transaction_id", "transaction_date", "customer_id", "location_id"]],
                       on="transaction_id")
    flat = flat.merge(
        products[["product_id", "sku", "product_name", "category", "sub_category", "brand"]], on="product_id"
    )
    flat = flat.merge(customers[["customer_id", "customer_code", "customer_segment"]], on="customer_id")
    flat = flat.merge(locations[["location_id", "store_code"]], on="location_id", how="left")

    flat.to_csv(f"{OUT_DIR}/fact_sales_flat.csv", index=False)
    print(f"  fact_sales_flat.csv: {len(flat):,} rows")


def export_inventory_flat():
    inv = read_table("fact_inventory")
    products = read_table("dim_product")
    flat = inv.merge(
        products[["product_id", "sku", "product_name", "category", "estimated_max_unit_cost"]],
        on="product_id"
    )
    flat.to_csv(f"{OUT_DIR}/fact_inventory_flat.csv", index=False)
    print(f"  fact_inventory_flat.csv: {len(flat):,} rows")


def export_dim_date():
    dates = read_table("dim_date")
    dates.to_csv(f"{OUT_DIR}/dim_date.csv", index=False)
    print(f"  dim_date.csv: {len(dates):,} rows")


def copy_ml_outputs():
    """These are already clean, single-purpose tables — just centralize them."""
    tables = [
        "profit_by_category", "profit_by_product", "profit_by_segment",
        "high_revenue_high_discount_products", "monthly_margin_waterfall",
        "margin_leakage_report", "discount_optimization_recommendations",
        "price_elasticity_by_category",
        "customer_scorecard", "customer_churn_scores",
        "customer_segments", "customer_clv",
        "demand_forecast_output",
    ]
    for t in tables:
        if table_exists(t):
            df = read_table(t)
            df.to_csv(f"{OUT_DIR}/{t}.csv", index=False)
            print(f"  {t}.csv: {len(df):,} rows")
        else:
            # remove the previous run's file, or Power BI would keep showing another dataset's results
            stale = Path(OUT_DIR) / f"{t}.csv"
            removed = stale.exists()
            if removed:
                stale.unlink()
            print(f"  SKIPPED (no table: module not run for the loaded dataset): {t}"
                  + (" — old CSV removed" if removed else ""))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Exporting flat fact tables...")
    export_sales_flat()
    export_inventory_flat()
    export_dim_date()

    print("\nCopying ML/analytics outputs...")
    copy_ml_outputs()

    print(f"\nAll Power BI datasets ready in {OUT_DIR}/")
    print("In Power BI Desktop: Get Data > Folder > point at this folder,")
    print("or Get Data > Text/CSV for individual files.")


if __name__ == "__main__":
    main()
