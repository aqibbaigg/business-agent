"""
Business Agent — Profit Optimization
Discount Optimization

Turns the elasticity estimates into concrete recommendations, but stays
honest about statistical confidence rather than manufacturing false
precision — per the plan's guidance (Section 24) against overpromising
specific percentages without evidence.

Logic (profit-aware: a cut is judged by PROFIT, not revenue):
    A cut of c points raises the price paid by dp, units change by dv = elasticity x dp, revenue by
    dR = (1 + dp)(1 + dv) - 1, and profit by R_cov x [dR - (1 - margin) x dv]: the units no longer sold
    no longer cost anything. The cut raises profit when the margin is below the BREAK-EVEN margin
    1 - dR / dv (about 1 / |elasticity| for a small cut, the textbook profit-maximising markup).
    - No usable elasticity (not significant, too few products, positive sign): no reliable evidence that
      the discount buys volume. Recommend a small controlled test cut; profit upside shown IF volume holds.
    - Revenue rises with the cut (inelastic): profit rises at any margin -> reduce.
    - Revenue falls (elastic): reduce if the margin is below the break-even, hold if above.
      Without real cost the margin is the MINIMUM estimate (cost = highest plausible cost), so the real
      margin is at least that: above the break-even even at the minimum -> hold for sure; below it ->
      "reduce if your margin is below X%". With real cost the condition is decided.
    Tested before switching (scratchpad item4_experiment.py): the advice for Grocery, Meat, Meat-pckgd
    and Nutrition (70% of revenue) changed from hold (revenue falls) to a conditional reduce (break-even
    34%, 80%, 32%, 78%); the advice of all 9 categories with a usable elasticity was the same with the
    elasticity's 95% interval and with each half of the year estimated on its own. A 0-5 point sweep for
    the "best cut size" was rejected: it always picked the largest cut, an artefact of assuming one
    constant elasticity for any cut size, so the advice stays a TEST_CUT_PP test.

Data: discounts and revenue are REAL (The Complete Journey). Real cost is not in the data, so profit uses
the labeled ESTIMATED MINIMUM gross profit (see scripts/build_from_complete_journey.py); a profit gain from
a cut is then an upper limit (the gain shrinks as the real margin rises). The real gross profit is used
when the dataset has it.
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
        f"""SELECT p.category, i.discount_pct, i.net_sales, i.estimated_min_gross_profit, i.gross_profit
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


def margin_by_category(items):
    """The margin the profit view uses, per category: the REAL one when the dataset has real cost, else the
    minimum estimate. Returns revenue_with_cost (sales the margin covers), margin_pct, margin_is_real."""
    rows = []
    for category, g in items.groupby("category"):
        real = g[g.gross_profit.notna()] if "gross_profit" in g else g.iloc[0:0]
        part, col = ((real, "gross_profit") if len(real) else
                     (g[g.estimated_min_gross_profit.notna()], "estimated_min_gross_profit"))
        covered = part.net_sales.sum()
        rows.append({"category": category, "revenue_with_cost": round(covered, 2),
                     "margin_pct": round(part[col].sum() / covered * 100, 2) if covered > 0 else np.nan,
                     "margin_is_real": bool(len(real))})
    return pd.DataFrame(rows)


def usable_elasticity(row):
    """Only a significant, correctly-signed (<= 0) elasticity is used (NaN-safe). A positive one would
    project that raising the price *grows* volume — not a basis for any plan."""
    return pd.notna(row.elasticity) and row.significant_at_5pct == True and row.elasticity <= 0  # noqa: E712


def profit_scenario(discount, elasticity, margin, cut_pp=TEST_CUT_PP):
    """A cut of cut_pp points from an average discount of `discount` %, with this elasticity and margin
    (a fraction). Returns fractions: (price change, units change, revenue change, profit change as a share
    of revenue_with_cost, break-even margin). The cut raises profit when the margin is below the break-even
    (inf: at any margin, because revenue rises too)."""
    dp = cut_pp / (100 - discount)                       # the price paid rises by this share
    dv = elasticity * dp
    dr = (1 + dp) * (1 + dv) - 1
    dgp = dr - (1 - margin) * dv if pd.notna(margin) else np.nan
    break_even = np.inf if dv >= 0 or dr >= 0 else 1 - dr / dv
    return dp, dv, dr, dgp, break_even


def revenue_only_recommendation(row):
    """The advice before it became profit-aware (kept for comparison)."""
    if row.avg_discount_pct < TEST_CUT_PP:
        return "No action"
    if not usable_elasticity(row):
        return "Test cut"
    return "Reduce discount" if -1 < row.elasticity <= 0 else "Hold discount"


def recommend(row):
    if row.avg_discount_pct < TEST_CUT_PP:
        return f"No action (average discount is below {TEST_CUT_PP:g}pp — nothing to cut)"
    if pd.isna(row.elasticity):
        return "Test cut (no elasticity estimate — too few regularly sold products in this category)"
    if not row.significant_at_5pct:
        return "Test cut (insufficient evidence current discount drives volume)"
    if row.elasticity > 0:
        return "Test cut (elasticity has an unusable positive sign — no reliable evidence either way)"
    margin = row.margin_pct / 100 if pd.notna(row.margin_pct) else np.nan
    *_, be = profit_scenario(row.avg_discount_pct, row.elasticity, margin)
    if be == np.inf:
        return "Reduce discount (a cut raises revenue and saves cost: profit rises at any margin)"
    if pd.isna(margin):
        return (f"Reduce discount if your margin is below {be:.0%} (a cut loses some revenue but saves more in "
                f"cost below that margin; no cost estimate for this category)")
    if row.margin_is_real:
        if margin >= be:
            return (f"Hold discount (your margin of {margin:.0%} is above the {be:.0%} break-even: a cut loses "
                    f"more revenue than it saves in cost)")
        return (f"Reduce discount (your margin of {margin:.0%} is below the {be:.0%} break-even: the cost saved "
                f"outweighs the revenue lost)")
    if margin >= be:
        return (f"Hold discount (a cut loses profit even at the lowest margin estimate, {margin:.0%}; "
                f"break-even {be:.0%})")
    return (f"Reduce discount if your margin is below {be:.0%} (a cut loses some revenue but saves more in cost "
            f"below that margin; our lowest margin estimate is {margin:.0%})")


def estimate_margin_upside(row, current_discount, cut_pp=TEST_CUT_PP):
    """Simplified scenario: if discount drops by cut_pp percentage points and
    price elasticity applies, estimate the resulting revenue change, holding
    unit cost fixed. This is a directional planning estimate, not a forecast."""
    if current_discount < cut_pp:
        return np.nan, np.nan  # a cut larger than the discount itself is not a scenario
    elasticity_to_use = row.elasticity if usable_elasticity(row) else 0

    old_price_factor = 1 - current_discount / 100
    new_price_factor = 1 - (current_discount - cut_pp) / 100
    price_change_pct = (new_price_factor - old_price_factor) / old_price_factor

    volume_change_pct = elasticity_to_use * price_change_pct
    return round(price_change_pct * 100, 2), round(volume_change_pct * 100, 2)


def main():
    elasticity, items = load()
    discounts = current_discount_by_category(items)

    df = (discounts.merge(elasticity, on="category", how="left")
          .merge(margin_by_category(items), on="category", how="left"))
    df["recommendation"] = df.apply(recommend, axis=1)
    df["revenue_only_recommendation"] = df.apply(revenue_only_recommendation, axis=1)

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

    # profit view of the same cut (units no longer sold no longer cost anything)
    profit, break_even = [], []
    for _, row in df.iterrows():
        if row.avg_discount_pct < TEST_CUT_PP:
            profit.append(np.nan)
            break_even.append(np.nan)
            continue
        e = row.elasticity if usable_elasticity(row) else 0.0
        margin = row.margin_pct / 100 if pd.notna(row.margin_pct) else np.nan
        *_, dgp, be = profit_scenario(row.avg_discount_pct, e, margin)
        profit.append(row.revenue_with_cost * dgp if pd.notna(dgp) else np.nan)
        break_even.append(be * 100 if be != np.inf else np.nan)
    df["scenario_profit_change"] = np.round(profit, 2)
    df["break_even_margin_pct"] = np.round(break_even, 1)       # empty: a cut raises profit at any margin

    df = df.sort_values("revenue", ascending=False)
    out_cols = ["category", "avg_discount_pct", "revenue", "est_min_gross_profit", "elasticity",
                "significant_at_5pct", "recommendation",
                "scenario_price_change_pct", "scenario_volume_change_pct",
                "scenario_net_revenue_change_pct",
                # profit-aware columns, after the original ones (which Power BI reads)
                "revenue_with_cost", "margin_pct", "margin_is_real", "scenario_profit_change",
                "break_even_margin_pct", "revenue_only_recommendation"]
    write_table(df[out_cols], "discount_optimization_recommendations")

    print(f"Discount optimization scenario: cutting discount by {TEST_CUT_PP}pp\n")
    show = df[["category", "avg_discount_pct", "elasticity", "margin_pct", "scenario_net_revenue_change_pct",
               "scenario_profit_change", "break_even_margin_pct"]].copy()
    show["advice"] = df.recommendation.str.split(" [(]").str[0]
    print(show.to_string(index=False))
    first = lambda s: s.str.split(" ").str[0]      # noqa: E731
    changed = df[first(df.recommendation) != first(df.revenue_only_recommendation)]
    if len(changed):
        print(f"\nJudged by profit instead of revenue, the advice changes for {len(changed)} categories "
              f"({changed.revenue.sum() / df.revenue.sum():.0%} of revenue): "
              + ", ".join(f"{r.category} ({r.revenue_only_recommendation} -> {r.recommendation.split(' (')[0]})"
                          for r in changed.itertuples()))
    print("\nSaved to business_agent_analytics.discount_optimization_recommendations")
    print("\nNote: a planning scenario, not a guaranteed outcome. Profit uses the "
          + ("real margin." if df.margin_is_real.any() else
             "minimum margin estimate, so a profit gain is an upper limit and 'reduce if your margin is below "
             "X%' depends on the real cost.")
          + " Categories without a usable elasticity assume units stay the same: test there first.")


if __name__ == "__main__":
    main()
