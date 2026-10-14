"""
Business Agent — Profit Optimization
Combined Recommendations

Pulls together outputs from profit_intelligence.py, discount_optimization.py,
and margin_leakage.py into one prioritized list — the artifact the AI
Business Advisor and Owner Dashboard will eventually surface.

Data: The Complete Journey (US grocery, amounts in US dollars). Revenue and
discounts are real; margins are the labeled ESTIMATED MINIMUM (no real cost
in the source).
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table, table_exists  # noqa: E402
from settings import SETTINGS  # noqa: E402

TOP_LEAKAGE = SETTINGS["profit"]["recommendations_shown"]


def main():
    # A module the loaded dataset can't support (BLOCKED in reports/loaded_dataset.json) leaves
    # no table; its section then says so instead of failing.
    def optional(t):
        return read_table(t) if table_exists(t) else None
    high_discount = optional("high_revenue_high_discount_products")
    leakage = optional("margin_leakage_report")
    discount_rec = optional("discount_optimization_recommendations")
    na = "  Not available for the loaded dataset (module skipped: see reports/loaded_dataset.json)."

    print("=" * 70)
    print("PROFIT OPTIMIZATION — PRIORITIZED ACTIONS")
    print("=" * 70)

    actions = {
        "Rising supplier cost": "renegotiate with the supplier or find an alternate one; price hasn't caught up with cost.",
        "Deeper discounting": "review the discount approval process for this SKU/category.",
        "Lower selling price": "review the price list for this SKU; its selling price has dropped (real cost isn't "
                               "in the data, so confirm the supplier cost didn't fall with it).",
    }
    print(f"\n[1] MARGIN LEAKAGE — products with a statistically significant margin decline")
    if leakage is None:
        print(na)
    elif len(leakage):
        print("    (estimated minimum margin; change split into price / discount / cost effects, in margin points."
              " Cost is one fixed estimate per product, so a cost driver can't be detected)")
        for _, r in leakage.head(TOP_LEAKAGE).iterrows():
            print(f"  - {r.sku} ({r.product_name}): {r.margin_trend_pts_per_month} pts/month "
                  f"| est. min margin {r.est_min_margin_pct_earlier}% -> {r.est_min_margin_pct_recent}% "
                  f"| price {r.price_effect_pts:+}, discount {r.discount_effect_pts:+}, cost {r.cost_effect_pts:+} "
                  f"| driver: {r.likely_driver}")
            if r.likely_driver in actions:
                print(f"      -> Action: {actions[r.likely_driver]}")
        if len(leakage) > TOP_LEAKAGE:
            print(f"  ... {len(leakage) - TOP_LEAKAGE} more in business_agent_analytics.margin_leakage_report")
    else:
        print("  None. Some products dip from month to month, but no decline is strong enough to rule out")
        print("  normal variation (see margin_leakage.py for the significance test).")

    print(f"\n[2] HIGH-REVENUE, DEEPLY DISCOUNTED PRODUCTS — biggest real discount spend")
    if high_discount is None:
        print(na)
    else:
        for _, r in high_discount.head(5).iterrows():
            print(f"  - {r.sku} ({r.product_name}): ${r.revenue:,.0f} revenue, ${r.discount_amount:,.0f} given away "
                  f"in discounts ({r.discount_rate_pct:.1f}% of shelf value; {r.share_of_lines_discounted_pct:.0f}% of "
                  f"sales discounted). Check the category's elasticity in [3] before cutting.")

    print(f"\n[3] DISCOUNT OPTIMIZATION — where evidence supports action")
    if discount_rec is None:
        print(na)
        actionable = testable = discount_rec = None
    else:
        actionable = discount_rec[discount_rec.recommendation.str.startswith("Reduce")]
        testable = discount_rec[discount_rec.recommendation.str.startswith("Test")]
    if discount_rec is None:
        pass
    elif len(actionable):
        for _, r in actionable.iterrows():
            profit = (f" Estimated profit impact: {'up to ' if not r.get('margin_is_real', False) else ''}"
                      f"{'+' if r.scenario_profit_change >= 0 else '-'}${abs(r.scenario_profit_change):,.0f}."
                      if pd.notna(r.get("scenario_profit_change")) else "")
            print(f"  - {r.category}: {r.recommendation.split(' (')[0].lower()} (now {r.avg_discount_pct}%). "
                  f"Revenue impact of a 2pp cut: {r.scenario_net_revenue_change_pct:+.1f}%.{profit}")
    else:
        print(f"  No category currently has strong enough elasticity evidence to commit to a "
              f"discount cut. {len(testable)} categories are candidates for a small controlled "
              f"test (see business_agent_analytics.discount_optimization_recommendations) rather than a full rollout.")

    print("\n" + "=" * 70)
    print("Full detail in the business_agent_analytics schema: high_revenue_high_discount_products, "
          "margin_leakage_report, discount_optimization_recommendations, price_elasticity_by_category")


if __name__ == "__main__":
    main()
