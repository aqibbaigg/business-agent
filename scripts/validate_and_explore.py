"""
Business Agent — Data Validation & First-Look EDA

First step of run_full_pipeline.py. Confirms the warehouse is sound and that
the signals the ML modules need are actually present, before any model runs.
Exits with code 1 (stopping the pipeline) if a hard check fails.

Checks
  1. Referential integrity  — every key points at a row that exists
  2. Money in sync          — line and invoice totals agree; the minimum-cost
                              estimate obeys net - cost = profit everywhere
  3. Key columns filled     — no NULLs where the models need a value
  4. Signals                — seasonality, repeat purchases, discount variation

Data: The Complete Journey (see scripts/build_from_complete_journey.py).
Real cost is not in the source; profit figures below are the labeled
ESTIMATED MINIMUM, calculated on the revenue that has a cost estimate.
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import WAREHOUSE_TABLES, read_table  # noqa: E402

TOL = 0.011


def load_all():
    return {t: read_table(t) for t in WAREHOUSE_TABLES}


def check_referential_integrity(d):
    print("=== 1. Referential Integrity ===")
    checks = [
        (d["fact_sales"].customer_id, d["dim_customer"].customer_id, "fact_sales.customer_id"),
        (d["fact_sales"].location_id.dropna(), d["dim_location"].location_id, "fact_sales.location_id"),  # no store = allowed
        (d["fact_sales_items"].product_id, d["dim_product"].product_id, "fact_sales_items.product_id"),
        (d["fact_sales_items"].transaction_id, d["fact_sales"].transaction_id, "fact_sales_items.transaction_id"),
        (d["dim_product"].primary_supplier_id.dropna(), d["dim_supplier"].supplier_id, "dim_product.primary_supplier_id"),
        (d["fact_promotions_weekly"].product_id, d["dim_product"].product_id, "fact_promotions_weekly.product_id"),
    ]
    issues = 0
    for child, parent, label in checks:
        orphans = set(child) - set(parent)
        print(f"  {'FAIL' if orphans else 'OK'}: {label}" + (f" has {len(orphans)} orphaned values" if orphans else ""))
        issues += bool(orphans)
    print()
    return issues


def check_money_in_sync(d):
    print("=== 2. Money in sync ===")
    s, i = d["fact_sales"], d["fact_sales_items"]
    est = i.estimated_max_unit_cost.notna()
    agg = i.groupby("transaction_id").agg(gross=("gross_amount", "sum"), net=("net_sales", "sum"),
                                          disc=("retailer_discount_amount", "sum"),
                                          est_gp=("estimated_min_gross_profit", "sum"))
    m = s.set_index("transaction_id").join(agg)
    rules = {
        "line: gross - discount = net sales":
            (abs(i.gross_amount - i.retailer_discount_amount - i.net_sales) > TOL).sum(),
        "line: gross = quantity x unit price":
            (abs(i.quantity * i.unit_price - i.gross_amount) > 0.005 + 0.00005 * i.quantity).sum(),
        "line: net sales - estimated cost = estimated minimum profit":
            (abs(i.net_sales - i.estimated_max_line_cost - i.estimated_min_gross_profit)[est] > TOL).sum(),
        "invoice: totals = sum of lines (gross, discount, net)":
            ((abs(m.total_gross_amount - m.gross) > 0.02) | (abs(m.total_discount - m.disc) > 0.02)
             | (abs(m.total_net_amount - m.net) > 0.02)).sum(),
        "invoice: estimated minimum profit = sum of lines":
            (abs(m.estimated_min_gross_profit.fillna(0) - m.est_gp) > 0.02).sum(),
        "invoice: covered net - estimated cost = estimated minimum profit":
            (abs(s.estimate_covered_net_sales - s.estimated_max_total_cost.fillna(0)
                 - s.estimated_min_gross_profit.fillna(0)) > 0.02).sum(),
    }
    issues = 0
    for label, bad in rules.items():
        print(f"  {'FAIL' if bad else 'OK'}: {label}" + (f" — {int(bad):,} rows" if bad else ""))
        issues += bool(bad)
    print()
    return issues


def check_nulls(d):
    print("=== 3. Key columns filled ===")
    key_cols = {
        "fact_sales": ["transaction_id", "transaction_date", "customer_id", "total_net_amount"],
        "fact_sales_items": ["transaction_id", "product_id", "quantity", "unit_price", "discount_pct", "net_sales"],
        "dim_product": ["product_id", "sku", "category", "list_price"],
        "dim_customer": ["customer_id", "customer_segment", "onboarding_date"],
    }
    issues = 0
    for table, cols in key_cols.items():
        nulls = int(d[table][cols].isnull().sum().sum())
        print(f"  {table}: {'OK' if nulls == 0 else f'FAIL ({nulls} nulls)'}")
        issues += bool(nulls)
    if d["fact_sales_items"].unit_cost.notna().any():
        print("  (real-cost columns are filled: this dataset has real cost)\n")
    else:
        print("  (real-cost columns standard_cost / unit_cost / gross_profit / total_cost are empty by design:"
              " the source has no cost)\n")
    return issues


def signals(d):
    print("=== 4. Signals the models need ===")
    sales = d["fact_sales"].copy()
    sales["transaction_date"] = pd.to_datetime(sales.transaction_date)
    sales["year_month"] = sales.transaction_date.dt.to_period("M")
    monthly = sales.groupby("year_month").agg(
        revenue=("total_net_amount", "sum"),
        covered_revenue=("estimate_covered_net_sales", "sum"),
        est_min_gross_profit=("estimated_min_gross_profit", "sum"),
        discount=("total_discount", "sum"), gross=("total_gross_amount", "sum"))
    monthly["discount_rate_pct"] = (monthly.discount / monthly.gross * 100).round(2)
    monthly["est_min_margin_pct"] = (monthly.est_min_gross_profit / monthly.covered_revenue * 100).round(2)
    print("Monthly revenue, discount and ESTIMATED MINIMUM margin (on revenue with a cost estimate):")
    print(monthly[["revenue", "discount_rate_pct", "est_min_margin_pct"]].round(2).to_string())
    print()

    per_customer = sales.groupby("customer_id").size()
    last = sales.groupby("customer_id").transaction_date.max()
    quiet = ((sales.transaction_date.max() - last).dt.days > 120).sum()
    print(f"  Households: {len(per_customer):,} | median baskets per household: {per_customer.median():.0f} "
          f"| with 2+ baskets: {(per_customer >= 2).mean():.1%}")
    print(f"  Households with no purchase in the last 120 days of data: {quiet} / {len(per_customer)}")

    items = d["fact_sales_items"]
    print(f"  Lines carrying a retailer discount: {(items.retailer_discount_amount > 0).mean():.1%} "
          f"| overall discount rate: {items.retailer_discount_amount.sum() / items.gross_amount.sum():.2%}")
    covered = items.estimated_max_unit_cost.notna()
    print(f"  Revenue with a cost estimate: {items.net_sales[covered].sum() / items.net_sales.sum():.1%}")
    for t in ["fact_purchases", "fact_inventory", "fact_expenses"]:
        print(f"  {t}: {len(d[t]):,} rows (no source data for this table)")
    print()


def main():
    d = load_all()
    issues = check_referential_integrity(d) + check_money_in_sync(d) + check_nulls(d)
    signals(d)
    if issues:
        print(f"STOPPING: {issues} validation check(s) failed.")
        sys.exit(1)
    print("All validation checks passed.")


if __name__ == "__main__":
    main()
