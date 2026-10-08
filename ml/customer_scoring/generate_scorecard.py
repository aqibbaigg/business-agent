"""
Business Agent — Customer Scoring
Combined Customer Scorecard

Merges the outputs of segmentation.py, churn_model.py, and clv_estimation.py
into one table per customer. This is the artifact that Module 8 (Sales
Opportunity Engine) and the eventual AI Business Advisor query against.
"""

import pandas as pd
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table, write_table  # noqa: E402

OUT_TABLE = "customer_scorecard"


def main():
    segments = read_table("customer_segments")
    churn = read_table("customer_churn_scores")
    clv = read_table("customer_clv")
    customers = read_table("dim_customer")

    scorecard = (
        customers[["customer_id", "customer_code", "customer_name", "customer_segment", "sales_rep"]]
        .merge(segments[["customer_id", "rfm_segment", "cluster", "recency_days",
                          "frequency", "monetary_net"]], on="customer_id", how="inner")
        .merge(churn[["customer_id", "churn_risk_score", "risk_tier"]], on="customer_id", how="left")
        .merge(clv[["customer_id", "projected_min_clv"]], on="customer_id", how="left")
    )

    # Priority flag for the sales team: a historically valuable household
    # (above-median spend) that is in the top 30% of churn risk (High or
    # Medium tier). Judged against HISTORICAL value (monetary_net), not
    # projected_min_clv, which is already discounted for churn risk.
    # High tier alone is almost all low-spend occasional shoppers — churn risk
    # and spend run in opposite directions in grocery data — so it would leave
    # the sales team with a near-empty list.
    # value_at_risk = spend in the feature window x churn probability: the
    # expected spend lost if nothing is done. The list is sorted by it.
    scorecard["value_at_risk"] = (scorecard.monetary_net * scorecard.churn_risk_score).round(2)
    scorecard["priority_flag"] = (
        scorecard.risk_tier.isin(["High", "Medium"]) & (scorecard.monetary_net > scorecard.monetary_net.median())
    )

    scorecard = scorecard.sort_values(
        ["priority_flag", "value_at_risk"], ascending=[False, False]
    )
    write_table(scorecard, OUT_TABLE)

    print(f"Scorecard built for {len(scorecard)} customers")
    print(f"\nPriority follow-up list (above-median spend + High/Medium churn risk): "
          f"{scorecard.priority_flag.sum()} customers\n")
    priority = scorecard[scorecard.priority_flag]
    print(priority[["customer_id", "customer_code", "monetary_net", "churn_risk_score",
                    "value_at_risk", "rfm_segment"]].head(10).to_string(index=False))
    print(f"\nSaved to business_agent_analytics.{OUT_TABLE}")


if __name__ == "__main__":
    main()
