"""
Business Agent — Customer Scoring
Customer Lifetime Value Estimation (plan Section 7)

Deliberately simple and transparent rather than a black-box model — the
plan calls for evidence-based, explainable outputs (Section 24: "no specific
percentage... should be promised" without transparent calculation).

    historical_min_gp   = ESTIMATED MINIMUM gross profit earned in the trailing window
    monthly_min_gp_rate = historical_min_gp / (trailing window in months)
    expected_lifetime_months = 1 / monthly_churn_hazard   (capped at 36 months)
    projected_min_clv   = monthly_min_gp_rate * expected_lifetime_months

Real cost isn't in the data, so gross profit here is the labeled minimum
estimate (see scripts/build_from_complete_journey.py): real CLV is at least
this much, on the share of spend the estimate covers (est_cost_coverage_pct).

monthly_churn_hazard is derived from the churn model's risk score, rescaled
to a monthly probability from the model's LABEL_WINDOW_DAYS window.

Both inputs are as of the last day of data: profit from customer_features_current
and the forward-looking churn score, so CLV is the value still to come.
"""

import pandas as pd
import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OUT_TABLE = "customer_clv"

TRAILING_WINDOW_DAYS = SETTINGS["customer_scoring"]["history_window_days"]
LABEL_WINDOW_DAYS = SETTINGS["customer_scoring"]["label_window_days"]
MAX_LIFETIME_MONTHS = SETTINGS["customer_scoring"]["clv_max_lifetime_months"]
MIN_MONTHLY_HAZARD = 1 / MAX_LIFETIME_MONTHS  # floor so lifetime never exceeds the cap


def main():
    features = read_table("customer_features_current")
    scores = read_table("customer_churn_scores")

    df = features[["customer_id", "est_min_gross_profit", "est_cost_coverage_pct"]].merge(
        scores[["customer_id", "churn_risk_score", "risk_tier"]], on="customer_id"
    )

    trailing_months = TRAILING_WINDOW_DAYS / 30.44
    df["monthly_min_gp_rate"] = (df.est_min_gross_profit / trailing_months).round(2)

    # Convert the label-window churn probability into a monthly hazard rate:
    # P(churn in window) -> monthly hazard via 1 - (1-p)^(1/months_in_window)
    label_months = LABEL_WINDOW_DAYS / 30.44
    p = df.churn_risk_score.clip(0.01, 0.99)
    monthly_hazard = 1 - (1 - p) ** (1 / label_months)
    monthly_hazard = monthly_hazard.clip(lower=MIN_MONTHLY_HAZARD)

    df["expected_lifetime_months"] = (1 / monthly_hazard).clip(upper=MAX_LIFETIME_MONTHS).round(1)
    df["projected_min_clv"] = (df.monthly_min_gp_rate * df.expected_lifetime_months).round(2)
    df["projected_min_clv"] = df.projected_min_clv.clip(lower=0)  # a customer with negative recent GP still has floor 0

    df = df.sort_values("projected_min_clv", ascending=False)
    write_table(df, OUT_TABLE)

    print(f"CLV estimated for {len(df)} customers")
    print(f"Total projected portfolio value (estimated minimum): ${df.projected_min_clv.sum():,.0f}")
    print(f"\nTop 10 customers by projected minimum CLV:")
    print(df.head(10)[["customer_id", "monthly_min_gp_rate", "expected_lifetime_months",
                        "projected_min_clv", "est_cost_coverage_pct", "risk_tier"]].to_string(index=False))
    print(f"\nSaved to business_agent_analytics.{OUT_TABLE}")


if __name__ == "__main__":
    main()
