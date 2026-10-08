"""
Business Agent — Customer Scoring
Segmentation (plan Section 7): RFM analysis + K-Means clustering

Segments describe customers as they are on the last day of data
(customer_features_current), the same date the churn scores are for.
"""

import pandas as pd
import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OUT_TABLE = "customer_segments"
N_CLUSTERS = SETTINGS["customer_scoring"]["segmentation_clusters"]


def rfm_scores(df):
    # Recency: lower is better -> reverse quintiles (5 = most recent)
    try:
        df["R_score"] = pd.qcut(df.recency_days, 5, labels=[5, 4, 3, 2, 1], duplicates="drop").astype(int)
    except ValueError:
        # Too many customers share a recency value (e.g. order-level data with few visits) for 5
        # distinct quantile edges. Break ties by rank instead, as F and M below already do.
        df["R_score"] = pd.qcut(df.recency_days.rank(method="first"), 5, labels=[5, 4, 3, 2, 1]).astype(int)
    # Frequency & Monetary: higher is better
    df["F_score"] = pd.qcut(df.frequency.rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
    df["M_score"] = pd.qcut(df.monetary_net.rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
    df["RFM_score"] = df.R_score.astype(str) + df.F_score.astype(str) + df.M_score.astype(str)
    df["RFM_total"] = df.R_score + df.F_score + df.M_score
    return df


def rfm_segment_label(row):
    r, f, m = row.R_score, row.F_score, row.M_score
    if r >= 4 and f >= 4 and m >= 4:
        return "Champions"
    if r >= 4 and f >= 3:
        return "Loyal Customers"
    if r >= 4 and f <= 2:
        return "New / Promising"
    if r <= 2 and f >= 4 and m >= 4:
        return "At-Risk High Value"
    if r <= 2 and f <= 2:
        return "Lost / Dormant"
    if r == 3:
        return "Needs Attention"
    return "Regular"


def kmeans_clusters(df):
    cluster_features = ["recency_days", "frequency", "monetary_net", "avg_order_value",
                         "n_categories_purchased", "avg_discount_pct"]
    X = df[cluster_features].fillna(0)
    X_scaled = StandardScaler().fit_transform(X)

    km = KMeans(n_clusters=N_CLUSTERS, random_state=42, n_init=10)
    df["cluster"] = km.fit_predict(X_scaled)

    # Label clusters by their profile (highest monetary = "cluster 0" naming, etc.)
    profile = df.groupby("cluster")[cluster_features].mean()
    profile["customer_count"] = df.cluster.value_counts()
    return df, profile


def main():
    df = read_table("customer_features_current")
    df = rfm_scores(df)
    df["rfm_segment"] = df.apply(rfm_segment_label, axis=1)
    df, cluster_profile = kmeans_clusters(df)

    out_cols = ["customer_id", "recency_days", "frequency", "monetary_net",
                "R_score", "F_score", "M_score", "RFM_score", "rfm_segment", "cluster"]
    write_table(df[out_cols], OUT_TABLE)

    print("=== RFM Segment Distribution ===")
    print(df.rfm_segment.value_counts().to_string())

    print("\n=== K-Means Cluster Profiles (mean feature values) ===")
    print(cluster_profile.round(1).to_string())

    print(f"\nSaved to business_agent_analytics.{OUT_TABLE}")


if __name__ == "__main__":
    main()
