"""
Business Agent — Customer Scoring
Feature Engineering (plan Sections 7 & 8: Customer Intelligence + Churn Prediction)

Uses a time-based cutoff so the churn label is genuinely predictive (not
leaking future information): features are computed using only data up to
CUTOFF_DATE; the label looks forward LABEL_WINDOW_DAYS to see if the
customer actually went quiet.

Features (per Section 8's suggested feature list):
    - Recency: days since last purchase (as of cutoff)
    - Frequency: order count in trailing window
    - Monetary: net sales in trailing window, plus the ESTIMATED MINIMUM gross
      profit (real cost isn't in the data — see build_from_complete_journey.py)
      and the share of spend that estimate covers
    - AOV and AOV trend (recent half vs. earlier half of trailing window)
    - Order-count trend (recent half vs. earlier half)
    - Number of distinct categories purchased
    - Discount dependency (avg discount %)
    - Customer tenure (days since onboarding)
    - Historical purchasing consistency (std dev of days between orders)
    - Spend tier, calculated from spend INSIDE the trailing window only. A tier
      from full-period spend would include the label window and leak the answer.

Two feature sets are built with the same code:
    customer_features          as of the cutoff (last sale - LABEL_WINDOW_DAYS), with the
                               churned label: what the churn model learns from and is tested on
    customer_features_current  as of the last day of data, no label (the future isn't known):
                               what customers are scored on, so the risk score answers "who may
                               stop buying in the next LABEL_WINDOW_DAYS", not a period that is
                               already over. Segments and CLV use it too.

Output: business_agent_analytics.customer_features, customer_features_current (PostgreSQL)
"""

import pandas as pd
import numpy as np
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OUT_TABLE = "customer_features"
CURRENT_TABLE = "customer_features_current"

TRAILING_WINDOW_DAYS = SETTINGS["customer_scoring"]["history_window_days"]
LABEL_WINDOW_DAYS = SETTINGS["customer_scoring"]["label_window_days"]
# Both windows are set in config/pipeline_settings.toml (with the reasoning behind 60 days).
# The cutoff is calculated from the data, not typed in: the last sale date minus
# LABEL_WINDOW_DAYS, so the label window always ends exactly where the data does.
# (A hard-coded date broke twice before when the dataset changed.)


def load_data():
    sales = read_table("fact_sales", parse_dates=["transaction_date"])
    # only the line columns the features use (the full table is 1.4M rows x 17 columns)
    items = read_sql(f"SELECT transaction_id, product_id, discount_pct FROM {WAREHOUSE_SCHEMA}.fact_sales_items")
    customers = read_table("dim_customer", parse_dates=["onboarding_date"])
    products = read_table("dim_product")
    return sales, items, customers, products


def scoring_date(sales):
    """The last day of data: customers are scored as of this day."""
    return sales.transaction_date.max().normalize()


def cutoff_date(sales):
    """Training cutoff: the label window (cutoff, cutoff + LABEL_WINDOW_DAYS] ends on the last day of data."""
    return scoring_date(sales) - pd.Timedelta(days=LABEL_WINDOW_DAYS)


def spend_tier(values):
    """Quantile tier of net spend (top 10% / next 30% / next 40% / bottom 20%)."""
    q90, q60, q20 = values.quantile([0.90, 0.60, 0.20])
    return np.select([values >= q90, values >= q60, values >= q20],
                     ["High Value", "Upper Mid", "Lower Mid"], default="Low Value")


def tenure_cap(sales):
    """Longest tenure observable at the training cutoff. Tenure counts from a customer's first purchase IN
    THE DATA, so a long-standing customer's tenure is just "time since the data starts": on the scoring
    date (LABEL_WINDOW_DAYS later) nearly everyone would look that much more loyal than anyone the model
    learned from (measured: 2,158 of 2,451 households beyond the training range, lowering every score).
    Capping at this value keeps the training features unchanged and the scoring features comparable."""
    return (cutoff_date(sales) - sales.transaction_date.min().normalize()).days


def build_features(sales, items, customers, products, CUTOFF_DATE, max_tenure_days=None):
    window_start = CUTOFF_DATE - pd.Timedelta(days=TRAILING_WINDOW_DAYS)
    mid_point = CUTOFF_DATE - pd.Timedelta(days=TRAILING_WINDOW_DAYS / 2)

    hist = sales[(sales.transaction_date > window_start) & (sales.transaction_date <= CUTOFF_DATE)].copy()
    hist_items = items.merge(hist[["transaction_id", "customer_id", "transaction_date"]],
                              on="transaction_id", how="inner")
    hist_items = hist_items.merge(products[["product_id", "category"]], on="product_id", how="left")
    items_by_customer = dict(tuple(hist_items.groupby("customer_id")))
    onboarding_by_customer = customers.set_index("customer_id").onboarding_date

    rows = []
    for cust_id, cust_hist in hist.groupby("customer_id"):
        cust_hist = cust_hist.sort_values("transaction_date")
        last_purchase = cust_hist.transaction_date.max()
        recency_days = (CUTOFF_DATE - last_purchase).days

        frequency = len(cust_hist)
        monetary_net = cust_hist.total_net_amount.sum()
        est_min_gp = cust_hist.estimated_min_gross_profit.sum()
        est_coverage = cust_hist.estimate_covered_net_sales.sum() / monetary_net * 100 if monetary_net else 0
        aov = monetary_net / frequency if frequency else 0

        recent_half = cust_hist[cust_hist.transaction_date > mid_point]
        earlier_half = cust_hist[cust_hist.transaction_date <= mid_point]
        recent_aov = recent_half.total_net_amount.mean() if len(recent_half) else 0
        earlier_aov = earlier_half.total_net_amount.mean() if len(earlier_half) else 0
        aov_trend = (recent_aov - earlier_aov) / earlier_aov if earlier_aov else 0
        order_count_trend = len(recent_half) - len(earlier_half)

        # consistency: std dev of days between consecutive orders (lower = more consistent)
        if len(cust_hist) > 1:
            gaps = cust_hist.transaction_date.diff().dt.days.dropna()
            purchase_consistency_std = gaps.std() if len(gaps) > 1 else 0
        else:
            purchase_consistency_std = np.nan

        cust_items = items_by_customer.get(cust_id)
        n_categories = cust_items.category.nunique() if cust_items is not None else 0
        avg_discount = cust_items.discount_pct.mean() if cust_items is not None else 0

        tenure_days = (CUTOFF_DATE - onboarding_by_customer[cust_id]).days

        rows.append({
            "customer_id": cust_id,
            "recency_days": recency_days,
            "frequency": frequency,
            "monetary_net": round(monetary_net, 2),
            "est_min_gross_profit": round(est_min_gp, 2),
            "est_cost_coverage_pct": round(est_coverage, 2),
            "avg_order_value": round(aov, 2),
            "aov_trend_pct": round(aov_trend * 100, 2),
            "order_count_trend": order_count_trend,
            "purchase_consistency_std": round(purchase_consistency_std, 2) if pd.notna(purchase_consistency_std) else np.nan,
            "n_categories_purchased": n_categories,
            "avg_discount_pct": round(avg_discount, 2),
            "tenure_days": tenure_days,
        })

    features = pd.DataFrame(rows)

    # Customers with zero activity in the trailing window still need a row
    # (max recency, zero frequency) — they're the clearest churn candidates.
    all_customers = customers.customer_id.unique()
    missing = set(all_customers) - set(features.customer_id)
    if missing:
        pad_rows = []
        for cust_id in missing:
            onboarding = onboarding_by_customer[cust_id]
            if onboarding > CUTOFF_DATE:
                continue  # not onboarded yet as of cutoff — exclude, not a valid case
            pad_rows.append({
                "customer_id": cust_id, "recency_days": TRAILING_WINDOW_DAYS, "frequency": 0,
                "monetary_net": 0, "est_min_gross_profit": 0, "est_cost_coverage_pct": 0,
                "avg_order_value": 0,
                "aov_trend_pct": 0, "order_count_trend": 0, "purchase_consistency_std": np.nan,
                "n_categories_purchased": 0, "avg_discount_pct": 0,
                "tenure_days": (CUTOFF_DATE - onboarding).days,
            })
        features = pd.concat([features, pd.DataFrame(pad_rows)], ignore_index=True)

    if max_tenure_days is not None:
        features["tenure_days"] = features.tenure_days.clip(upper=max_tenure_days)

    features["segment"] = spend_tier(features.monetary_net)
    features = pd.get_dummies(features, columns=["segment"], prefix="seg", dtype=int)

    return features


def build_labels(sales, features, CUTOFF_DATE):
    """Churn label: no purchase in the LABEL_WINDOW_DAYS after CUTOFF_DATE."""
    label_end = CUTOFF_DATE + pd.Timedelta(days=LABEL_WINDOW_DAYS)
    future = sales[(sales.transaction_date > CUTOFF_DATE) & (sales.transaction_date <= label_end)]
    active_customers = set(future.customer_id.unique())
    features["churned"] = (~features.customer_id.isin(active_customers)).astype(int)
    return features


def main():
    sales, items, customers, products = load_data()
    CUTOFF_DATE = cutoff_date(sales)
    print(f"Cutoff date: {CUTOFF_DATE.date()}  |  Trailing window: {TRAILING_WINDOW_DAYS}d  "
          f"|  Label window: {LABEL_WINDOW_DAYS}d")

    MAX_TENURE = tenure_cap(sales)
    features = build_features(sales, items, customers, products, CUTOFF_DATE, MAX_TENURE)
    features = build_labels(sales, features, CUTOFF_DATE)

    write_table(features, OUT_TABLE)
    print(f"\nBuilt features for {len(features)} customers")
    print(f"Churn rate in label window: {features.churned.mean():.1%}")
    print(f"Saved to business_agent_analytics.{OUT_TABLE}")

    # the same features as of the last day of data: what customers are scored on
    SCORING_DATE = scoring_date(sales)
    current = build_features(sales, items, customers, products, SCORING_DATE, MAX_TENURE)
    write_table(current, CURRENT_TABLE)
    print(f"\nScoring date: {SCORING_DATE.date()} (last day of data): features for {len(current)} customers "
          f"(tenure capped at {MAX_TENURE} days, the longest seen at the training cutoff)")
    print(f"Saved to business_agent_analytics.{CURRENT_TABLE}")


if __name__ == "__main__":
    main()
