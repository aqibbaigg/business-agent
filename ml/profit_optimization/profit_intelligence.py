"""
Business Agent — Profit Optimization
Profit Intelligence base analytics

Every deeper module here (elasticity, discount optimization, margin
leakage) depends on getting the basic revenue / discount / profit views right
first — this script builds those views once so the rest can reuse them.

What is real and what is estimated
  * Revenue, units and discounts are REAL (The Complete Journey).
  * Real cost is not in the data. Profit columns use the labeled minimum-cost
    ESTIMATE from the warehouse (see scripts/build_from_complete_journey.py):
        est_max_cost          cost ceiling x quantity
        est_min_gross_profit  = covered_revenue - est_max_cost  ("at least this much")
        est_min_margin_pct    = est_min_gross_profit / covered_revenue
    covered_revenue is the revenue of products that have an estimate (86.5%
    overall), so margins are never diluted by revenue with no cost at all.
  * A LOW minimum margin is not evidence of a low real margin: a product that
    is never discounted gets a ceiling near its own price. So low-margin
    flagging is not done on the estimate. Instead, the opportunity list ranks
    real discount spend: high-revenue products with deep discounting.

Outputs (business_agent_analytics): profit_by_category, profit_by_segment,
profit_by_product, high_revenue_high_discount_products, monthly_margin_waterfall
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OPPORTUNITY_TOP_N = SETTINGS["profit"]["opportunity_top_n"]
MIN_DAYS_FOR_MONTH = SETTINGS["profit"]["min_days_for_month"]


def load():
    items = read_sql(
        f"""SELECT i.product_id, i.quantity, i.net_sales, i.gross_amount, i.retailer_discount_amount,
                   i.estimated_max_line_cost, i.estimated_min_gross_profit,
                   s.transaction_date, s.customer_id
            FROM {WAREHOUSE_SCHEMA}.fact_sales_items i
            JOIN {WAREHOUSE_SCHEMA}.fact_sales s USING (transaction_id)""",
        parse_dates=["transaction_date"])
    products = read_table("dim_product")
    customers = read_table("dim_customer")
    items = items.merge(products[["product_id", "category", "sku", "product_name"]], on="product_id", how="left")
    items = items.merge(customers[["customer_id", "customer_segment"]], on="customer_id", how="left")
    items["covered_revenue"] = items.net_sales.where(items.estimated_max_line_cost.notna(), 0.0)
    items["discounted_line"] = (items.retailer_discount_amount > 0).astype(int)
    return items


def summarize(items, keys):
    g = items.groupby(keys, dropna=False).agg(
        revenue=("net_sales", "sum"),
        units=("quantity", "sum"),
        gross_amount=("gross_amount", "sum"),
        discount_amount=("retailer_discount_amount", "sum"),
        share_of_lines_discounted=("discounted_line", "mean"),
        covered_revenue=("covered_revenue", "sum"),
        est_max_cost=("estimated_max_line_cost", "sum"),
        est_min_gross_profit=("estimated_min_gross_profit", "sum"),
    )
    # WEIGHTED discount rate: SUM(retailer_discount_amount) / SUM(gross_amount) x 100, so a line counts in
    # proportion to its gross value. Not the same as discount_optimization.py's avg_discount_pct (a simple
    # mean of line discount_pct); scripts/validate_data_sync.py section 3 reproduces and compares both.
    # Column name kept as is because Power BI reads it.
    g["discount_rate_pct"] = g.discount_amount / g.gross_amount * 100
    g["share_of_lines_discounted_pct"] = g.pop("share_of_lines_discounted") * 100
    g["cost_coverage_pct"] = g.covered_revenue / g.revenue * 100
    no_estimate = g.covered_revenue == 0
    g.loc[no_estimate, ["est_max_cost", "est_min_gross_profit"]] = np.nan
    g["est_min_margin_pct"] = (g.est_min_gross_profit / g.covered_revenue * 100).where(~no_estimate)
    g = g.drop(columns=["gross_amount"])
    cols = ["revenue", "units", "discount_amount", "discount_rate_pct", "share_of_lines_discounted_pct",
            "covered_revenue", "cost_coverage_pct", "est_max_cost", "est_min_gross_profit", "est_min_margin_pct"]
    return g[cols].round(2)


def high_revenue_high_discount(by_prod):
    top = by_prod.sort_values("revenue", ascending=False).head(OPPORTUNITY_TOP_N)
    flagged = top[top.discount_rate_pct > top.discount_rate_pct.median()]
    return flagged.sort_values("discount_amount", ascending=False)


def monthly_margin_waterfall(items):
    """Decompose month-over-month change in ESTIMATED MINIMUM gross profit into
    volume, price and cost-mix effects (standard margin bridge), using only
    lines that have a cost estimate so every month is on the same basis:
        GP_change = Volume_effect + Price_effect + Cost_effect + residual
    The cost ceiling is one fixed number per product, so the cost effect here
    reflects the product mix shifting, not supplier price changes."""
    lines = items[items.estimated_max_line_cost.notna()].copy()
    lines["year_month"] = lines.transaction_date.dt.to_period("M")
    days = items.groupby(items.transaction_date.dt.to_period("M")).transaction_date.nunique()
    full_months = days[days >= MIN_DAYS_FOR_MONTH].index
    lines = lines[lines.year_month.isin(full_months)]

    monthly = lines.groupby("year_month").agg(
        units=("quantity", "sum"),
        revenue=("net_sales", "sum"),
        est_max_cost=("estimated_max_line_cost", "sum"),
        est_min_gross_profit=("estimated_min_gross_profit", "sum"),
    ).sort_index()
    monthly["avg_price"] = monthly.revenue / monthly.units
    monthly["avg_est_cost"] = monthly.est_max_cost / monthly.units
    monthly["unit_min_margin"] = monthly.avg_price - monthly.avg_est_cost
    monthly["gp_change"] = monthly.est_min_gross_profit.diff()
    monthly["volume_effect"] = monthly.units.diff() * monthly.unit_min_margin.shift(1)
    monthly["price_effect"] = monthly.avg_price.diff() * monthly.units
    monthly["cost_effect"] = -monthly.avg_est_cost.diff() * monthly.units
    return monthly.round(2)


def main():
    items = load()
    cov = items.covered_revenue.sum() / items.net_sales.sum() * 100
    print(f"Revenue, units and discounts are real. Profit = ESTIMATED MINIMUM on the {cov:.1f}% of revenue "
          f"that has a cost estimate.\n")
    show = ["revenue", "discount_rate_pct", "cost_coverage_pct", "est_min_gross_profit", "est_min_margin_pct"]

    print("=== Revenue, discount and estimated minimum profit by category ===")
    by_cat = summarize(items, "category").sort_values("revenue", ascending=False)
    print(by_cat[show].to_string())
    write_table(by_cat, "profit_by_category", index=True)

    print("\n=== By customer spend tier ===")
    by_seg = summarize(items, "customer_segment").sort_values("revenue", ascending=False)
    print(by_seg[show].to_string())
    write_table(by_seg, "profit_by_segment", index=True)

    print("\n=== Top 10 products by revenue ===")
    by_prod = summarize(items, ["sku", "product_name", "category"]).sort_values("revenue", ascending=False)
    print(by_prod[show].head(10).to_string())
    write_table(by_prod, "profit_by_product", index=True)

    print(f"\n=== High-revenue, deeply discounted products (top {OPPORTUNITY_TOP_N} by revenue, "
          f"discount rate above their median) ===")
    flagged = high_revenue_high_discount(by_prod)
    print(flagged[["revenue", "discount_amount", "discount_rate_pct", "share_of_lines_discounted_pct"]]
          .head(10).to_string())
    write_table(flagged, "high_revenue_high_discount_products", index=True)

    print("\n=== Monthly estimated-minimum-profit bridge (last 6 complete months) ===")
    waterfall = monthly_margin_waterfall(items)
    print(waterfall[["est_min_gross_profit", "gp_change", "volume_effect", "price_effect", "cost_effect"]]
          .tail(6).to_string())
    write_table(waterfall.rename(index=str), "monthly_margin_waterfall", index=True)

    print("\nAll views saved to the business_agent_analytics schema")


if __name__ == "__main__":
    main()
