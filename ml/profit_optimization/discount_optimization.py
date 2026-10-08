"""
Business Agent — Profit Optimization
Discount Optimization

Turns the elasticity estimates into concrete recommendations, but stays
honest about statistical confidence rather than manufacturing false
precision — per the plan's guidance (Section 24) against overpromising
specific percentages without evidence.

Logic:
    - Elasticity NOT statistically significant (most categories here):
      no reliable evidence that current discount levels are buying any
      volume. Recommend a small controlled test cut (e.g. -2pp) rather
      than a full commitment, and show the margin upside IF volume holds.
    - Elasticity significant and inelastic (-1 < e < 0):
      demand is genuinely price-insensitive — recommend reducing discount,
      with an estimated margin gain net of the (small) modeled volume loss.
    - Elasticity significant and elastic (e < -1):
      cutting discount would cost more in volume than it gains in margin —
      recommend holding or only testing a very small change.

Data: discounts and revenue are REAL (The Complete Journey). Real cost is not
in the data, so the profit column is the labeled ESTIMATED MINIMUM gross profit
(see scripts/build_from_complete_journey.py). The scenario itself is revenue-
based, as before, and does not depend on the cost estimate.
"""

import pandas as pd
import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402
TEST_CUT_PP = SETTINGS["profit"]["discount_test_cut_pp"]


def load():
    elasticity = read_table("price_elasticity_by_category")
    items = read_sql(
        f"""SELECT p.category, i.discount_pct, i.net_sales, i.estimated_min_gross_profit
            FROM {WAREHOUSE_SCHEMA}.fact_sales_items i
            JOIN {WAREHOUSE_SCHEMA}.dim_product p USING (product_id)""")
    return elasticity, items


def current_discount_by_category(items):
    # avg_discount_pct is the UNWEIGHTED mean of line discount_pct (AVG(discount_pct)): every line counts
    # once, whatever its value. Not the same as profit_intelligence.py's discount_rate_pct (weighted by gross
    # value); scripts/validate_data_sync.py section 3 reproduces and compares both. Name kept for Power BI.
    return items.groupby("category").agg(
        avg_discount_pct=("discount_pct", "mean"),
        revenue=("net_sales", "sum"),
        est_min_gross_profit=("estimated_min_gross_profit", lambda v: v.sum(min_count=1)),
    ).round(2)


def recommend(row):
    if row.avg_discount_pct < TEST_CUT_PP:
        return f"No action (average discount is below {TEST_CUT_PP:g}pp — nothing to cut)"
    if pd.isna(row.elasticity):
        return "Test cut (no elasticity estimate — too few regularly sold products in this category)"
    if not row.significant_at_5pct:
        return "Test cut (insufficient evidence current discount drives volume)"
    if -1 < row.elasticity <= 0:
        return "Reduce discount (demand shown price-insensitive)"
    if row.elasticity <= -1:
        return "Hold discount (demand is price-sensitive — cutting risks volume)"
    return "Test cut (elasticity has an unusable positive sign — no reliable evidence either way)"


def estimate_margin_upside(row, current_discount, cut_pp=TEST_CUT_PP):
    """Simplified scenario: if discount drops by cut_pp percentage points and
    price elasticity applies, estimate the resulting revenue change, holding
    unit cost fixed. This is a directional planning estimate, not a forecast."""
    # Only a significant, correctly-signed (<= 0) elasticity is used. A positive one would
    # project that raising the price *grows* volume — not a basis for any plan.
    if current_discount < cut_pp:
        return np.nan, np.nan  # a cut larger than the discount itself is not a scenario
    usable = pd.notna(row.elasticity) and row.significant_at_5pct == True and row.elasticity <= 0  # noqa: E712 (NaN-safe)
    elasticity_to_use = row.elasticity if usable else 0

    old_price_factor = 1 - current_discount / 100
    new_price_factor = 1 - (current_discount - cut_pp) / 100
    price_change_pct = (new_price_factor - old_price_factor) / old_price_factor

    volume_change_pct = elasticity_to_use * price_change_pct
    return round(price_change_pct * 100, 2), round(volume_change_pct * 100, 2)


def main():
    elasticity, items = load()
    discounts = current_discount_by_category(items)

    df = discounts.merge(elasticity, on="category", how="left")
    df["recommendation"] = df.apply(recommend, axis=1)

    price_changes, volume_changes = [], []
    for _, row in df.iterrows():
        pc, vc = estimate_margin_upside(row, row.avg_discount_pct)
        price_changes.append(pc)
        volume_changes.append(vc)
    df["scenario_price_change_pct"] = price_changes
    df["scenario_volume_change_pct"] = volume_changes
    df["scenario_net_revenue_change_pct"] = (
        (1 + df.scenario_price_change_pct / 100) * (1 + df.scenario_volume_change_pct / 100) - 1
    ) * 100
    df["scenario_net_revenue_change_pct"] = df.scenario_net_revenue_change_pct.round(2)

    df = df.sort_values("revenue", ascending=False)
    out_cols = ["category", "avg_discount_pct", "revenue", "est_min_gross_profit", "elasticity",
                "significant_at_5pct", "recommendation",
                "scenario_price_change_pct", "scenario_volume_change_pct",
                "scenario_net_revenue_change_pct"]
    write_table(df[out_cols], "discount_optimization_recommendations")

    print(f"Discount optimization scenario: cutting discount by {TEST_CUT_PP}pp\n")
    print(df[out_cols].to_string(index=False))
    print("\nSaved to business_agent_analytics.discount_optimization_recommendations")
    print("\nNote: net revenue change assumes cost stays fixed — this is a margin/revenue")
    print("planning scenario, not a guaranteed outcome. Categories without significant")
    print("elasticity use a 0% volume-response assumption (conservative) — the recommended")
    print("action there is to run a real controlled discount test, not to trust this number.")


if __name__ == "__main__":
    main()
