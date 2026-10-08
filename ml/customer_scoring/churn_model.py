"""
Business Agent — Customer Scoring
Churn Prediction Model (plan Section 8)

Plan's recommended model sequence: Logistic Regression baseline, Random
Forest, and gradient-boosted trees (XGBoost). Explainability via SHAP.

How the model is chosen and used (rebuilt for rare churn):
  * Churn is rare in grocery data (about 1 in 10 households with the 60-day
    label). A single 75/25 split leaves only a couple of dozen churners in the
    test set, so one split's score is noisy. Every model is instead scored with
    5-fold stratified cross-validation: each household is predicted once by a
    model that never saw it.
  * The model is picked by PR-AUC (average precision), which measures how well
    the churners are ranked to the top. ROC-AUC flatters rare-event models.
  * The chosen model's scores are calibrated (sigmoid, cross-validated), so
    churn_risk_score is a real probability of churning in the label window.
    clv_estimation.py relies on that. Sigmoid calibration keeps the ranking
    order of the model (isotonic would create ties and blur the call list).
  * Risk tiers come from the ranking, not a fixed 0.5 cut-off:
        High   = top 10% highest risk  (the call list)
        Medium = next 20%
        Low    = the remaining 70%
    The evaluation report lists, for several call-list sizes, how many of those
    households really churned (precision) and what share of all churners the
    list catches (recall), measured on the cross-validated predictions.
  * Scoring looks forward. The model learns from behaviour up to the cutoff and
    whether the household then went quiet; the scores it writes come from each
    household's behaviour up to the LAST day of data (customer_features_current),
    so churn_risk_score = chance of no purchase in the next LABEL_WINDOW_DAYS.
    Those feature rows were never used in training, so the scores are not
    in-sample.
  * Every score comes with its reasons (customer_churn_reasons): how much each
    factor pushes this household's risk up or down compared with an average
    household. Logistic regression: coefficient x standardised value, exact;
    tree models: SHAP values. Related inputs are added up into one factor
    (trips, spend and profit together are "how often and how much they buy"),
    so correlated inputs explain risk together instead of cancelling out.
"""

import json
import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import shap
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

MODEL_DIR = "../../models"
REPORT_PATH = "../../reports/churn_model_evaluation.json"
SCORES_TABLE = "customer_churn_scores"
REASONS_TABLE = "customer_churn_reasons"

TARGET = "churned"
DROP_COLS = ["customer_id", TARGET]
N_FOLDS = SETTINGS["customer_scoring"]["churn_cv_folds"]
SEED = SETTINGS["general"]["random_seed"]
HIGH_TIER_SHARE = SETTINGS["customer_scoring"]["high_risk_share"]
MEDIUM_TIER_SHARE = SETTINGS["customer_scoring"]["medium_risk_share"]
CALL_LIST_SHARES = SETTINGS["customer_scoring"]["call_list_shares"]
LABEL_WINDOW_DAYS = SETTINGS["customer_scoring"]["label_window_days"]

# Model inputs grouped into the factors a person would name. A name ending in "_" is a prefix (the one-hot
# spend-tier columns). Inputs that match no factor are reported together as "other".
FACTORS = {
    "activity":   ("How often and how much they buy", ("frequency", "monetary_net", "est_min_gross_profit",
                                                       "avg_order_value", "est_cost_coverage_pct", "seg_")),
    "trend":      ("Visits and basket size lately", ("order_count_trend", "aov_trend_pct")),
    "recency":    ("Days since last purchase", ("recency_days",)),
    "tenure":     ("Time as a customer", ("tenure_days",)),
    "variety":    ("Departments shopped", ("n_categories_purchased",)),
    "discounts":  ("Discount use", ("avg_discount_pct",)),
    "regularity": ("How regular their visits are", ("purchase_consistency_std",)),
}


def load(table="customer_features", fill=None):
    """Features with purchase_consistency_std filled in (NaN for single-order customers: a large value =
    maximally inconsistent, rather than dropping the row). Returns (frame, fill value used); pass the
    training fill value when loading the scoring features so both are treated the same."""
    df = read_table(table)
    col = df["purchase_consistency_std"]
    if fill is None:
        fill = col.max() * 1.5 if col.notna().any() else 999
    df["purchase_consistency_std"] = col.fillna(fill)
    return df, fill


def candidates(pos_weight):
    return {
        "logistic_regression": make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=1000, class_weight="balanced", random_state=SEED)),
        "random_forest": RandomForestClassifier(
            n_estimators=300, max_depth=6, class_weight="balanced", random_state=SEED),
        "xgboost": XGBClassifier(
            n_estimators=300, max_depth=4, learning_rate=0.05, scale_pos_weight=pos_weight,
            random_state=SEED, eval_metric="logloss", verbosity=0),
    }


def pos_weight(y):
    return (y == 0).sum() / max((y == 1).sum(), 1)


def out_of_fold_scores(name, X, y):
    oof = np.zeros(len(y))
    for train, test in StratifiedKFold(N_FOLDS, shuffle=True, random_state=SEED).split(X, y):
        model = candidates(pos_weight(y.iloc[train]))[name]
        model.fit(X.iloc[train], y.iloc[train])
        oof[test] = model.predict_proba(X.iloc[test])[:, 1]
    return oof


def call_list_table(y, scores):
    order = np.argsort(-scores)
    rows = []
    for share in CALL_LIST_SHARES:
        k = max(1, int(round(len(y) * share)))
        hits = int(y.values[order[:k]].sum())
        rows.append({"top_share": share, "households": k, "churners_in_list": hits,
                     "precision": round(hits / k, 3), "recall": round(hits / y.sum(), 3)})
    return rows


def summarize(y, scores):
    pred = (scores >= 0.5).astype(int)
    return {
        "pr_auc": round(average_precision_score(y, scores), 3),
        "roc_auc": round(roc_auc_score(y, scores), 3),
        "precision_at_0.5": round(precision_score(y, pred, zero_division=0), 3),
        "recall_at_0.5": round(recall_score(y, pred, zero_division=0), 3),
        "call_list": call_list_table(y, scores),
    }


def shap_matrix(fitted, X):
    """SHAP values for the churn class, shape (rows, features), whatever the SHAP version returns."""
    values = shap.TreeExplainer(fitted).shap_values(X)
    if isinstance(values, list):          # older SHAP: [class0, class1]
        values = values[1]
    values = np.array(values)
    if values.ndim == 3:                  # newer SHAP: (samples, features, classes)
        values = values[:, :, 1]
    return values


def feature_importance(name, fitted, X):
    if name == "logistic_regression":
        coefs = fitted.named_steps["logisticregression"].coef_[0]
        return sorted(zip(X.columns, np.abs(coefs).tolist()), key=lambda x: -x[1]), "|standardized coefficient|"
    values = shap_matrix(fitted, X)
    return sorted(zip(X.columns, np.abs(values).mean(axis=0).tolist()), key=lambda x: -x[1]), "mean |SHAP value|"


def contributions(name, fitted, X):
    """How much each input pushes each household's risk up (+) or down (-) compared with an average
    household, on the model's log-odds scale. Logistic regression: coefficient x standardised value
    (exact: they add up to the score's log-odds minus the intercept). Tree models: SHAP values."""
    if name == "logistic_regression":
        scaler = fitted.named_steps["standardscaler"]
        coefs = fitted.named_steps["logisticregression"].coef_[0]
        return pd.DataFrame(scaler.transform(X) * coefs, columns=X.columns, index=X.index)
    return pd.DataFrame(shap_matrix(fitted, X), columns=X.columns, index=X.index)


def factor_columns(columns):
    """{factor: [model inputs]} following FACTORS; unmatched inputs go to "other"."""
    def matches(col, names):
        return any(col == n or (n.endswith("_") and col.startswith(n)) for n in names)
    groups = {key: [c for c in columns if matches(c, names)] for key, (_, names) in FACTORS.items()}
    taken = {c for cols in groups.values() for c in cols}
    groups["other"] = [c for c in columns if c not in taken]
    return {k: v for k, v in groups.items() if v}


def reasons_table(customer_ids, contrib):
    """Long table: one row per household and factor, the factor's push on risk, ranked by size."""
    by_factor = pd.DataFrame({k: contrib[cols].sum(axis=1) for k, cols in factor_columns(contrib.columns).items()})
    by_factor.insert(0, "customer_id", np.asarray(customer_ids))
    long = by_factor.melt(id_vars="customer_id", var_name="factor", value_name="contribution")
    long["factor_label"] = long.factor.map(lambda k: FACTORS[k][0] if k in FACTORS else "Other signals")
    long["effect"] = np.where(long.contribution > 0, "raises risk", "lowers risk")
    long["rank"] = (long.contribution.abs().groupby(long.customer_id)
                    .rank(ascending=False, method="first").astype(int))
    long["contribution"] = long.contribution.round(4)
    return long.sort_values(["customer_id", "rank"])[
        ["customer_id", "rank", "factor", "factor_label", "contribution", "effect"]]


def risk_tiers(scores):
    rank_pct = pd.Series(scores).rank(ascending=False, method="first") / len(scores)
    tier = np.where(rank_pct <= HIGH_TIER_SHARE, "High",
                    np.where(rank_pct <= HIGH_TIER_SHARE + MEDIUM_TIER_SHARE, "Medium", "Low"))
    return rank_pct.values, tier


def main():
    df, fill = load()
    feature_cols = [c for c in df.columns if c not in DROP_COLS]
    X, y = df[feature_cols], df[TARGET]
    print(f"Households: {len(y)}  |  churned: {int(y.sum())} ({y.mean():.1%})  |  "
          f"{N_FOLDS}-fold cross-validation, every household predicted once\n")

    results, oof_scores = {}, {}
    for name in candidates(1):
        oof_scores[name] = out_of_fold_scores(name, X, y)
        results[name] = summarize(y, oof_scores[name])

    base_rate = y.mean()
    print("=== Model comparison (cross-validated) ===")
    print(f"{'Model':<22}{'PR-AUC':>8}{'ROC-AUC':>9}{'Top-10% precision':>19}{'Top-10% recall':>16}")
    for name, r in results.items():
        top10 = next(c for c in r["call_list"] if c["top_share"] == 0.10)
        print(f"{name:<22}{r['pr_auc']:>8}{r['roc_auc']:>9}{top10['precision']:>19}{top10['recall']:>16}")
    print(f"(random guessing: PR-AUC and precision = {base_rate:.3f})")

    best = max(results, key=lambda k: results[k]["pr_auc"])
    print(f"\nSelected by PR-AUC: {best}")

    # Final model on every household, with calibrated probabilities
    final = CalibratedClassifierCV(candidates(pos_weight(y))[best], method="sigmoid", cv=N_FOLDS)
    final.fit(X, y)

    # Score every household on its behaviour up to the last day of data: rows the model never saw
    current, _ = load("customer_features_current", fill)
    X_now = current.reindex(columns=feature_cols, fill_value=0)   # a spend tier can be empty on one date
    scores = final.predict_proba(X_now)[:, 1]
    last_day = pd.Timestamp(read_sql(f"SELECT MAX(transaction_date) AS d FROM {WAREHOUSE_SCHEMA}.fact_sales")
                            .d.iloc[0]).normalize()
    trained_as_of = last_day - pd.Timedelta(days=LABEL_WINDOW_DAYS)
    print(f"\nTrained on behaviour up to {trained_as_of.date()}; scored on behaviour up to {last_day.date()} "
          f"(chance of no purchase in the next {LABEL_WINDOW_DAYS} days)")
    print(f"Expected to stop buying: {scores.sum():.0f} of {len(scores)} households ({scores.mean():.1%})")

    raw = candidates(pos_weight(y))[best].fit(X, y)   # uncalibrated fit, for explanations only
    importance, importance_kind = feature_importance(best, raw, X)
    reasons = reasons_table(current.customer_id, contributions(best, raw, X_now))
    print(f"\nTop 8 features driving churn risk ({importance_kind}):")
    for feat, val in importance[:8]:
        print(f"  {feat:<28} {val:.4f}")

    print("\n=== Call list: how reliable is the risk ranking? (cross-validated) ===")
    print(f"{'List size':<22}{'Households':>11}{'Really churned':>16}{'Precision':>11}{'Catches':>9}")
    for c in results[best]["call_list"]:
        print(f"{'Top ' + format(c['top_share'], '.0%') + ' highest risk':<22}{c['households']:>11}"
              f"{c['churners_in_list']:>16}{c['precision']:>11.0%}{c['recall']:>9.0%}")

    os.makedirs("../../reports", exist_ok=True)
    with open(REPORT_PATH, "w") as f:
        json.dump({
            "cutoff_context": "See feature_engineering.py (cutoff = last sale date - LABEL_WINDOW_DAYS)",
            "trained_as_of": str(trained_as_of.date()), "scored_as_of": str(last_day.date()),
            "score_meaning": f"chance of no purchase in the {LABEL_WINDOW_DAYS} days after the scoring date",
            "scored_households": int(len(scores)), "expected_churners": round(float(scores.sum()), 1),
            "households": int(len(y)), "churners": int(y.sum()), "churn_rate": round(float(base_rate), 4),
            "evaluation": f"{N_FOLDS}-fold stratified cross-validation, out-of-fold predictions",
            "selection_metric": "pr_auc",
            "results": results,
            "selected_model": best,
            "probabilities": "sigmoid-calibrated (CalibratedClassifierCV)",
            "risk_tiers": {"High": f"top {HIGH_TIER_SHARE:.0%}", "Medium": f"next {MEDIUM_TIER_SHARE:.0%}",
                           "Low": "remainder"},
            "feature_importance_kind": importance_kind,
            "feature_importance": importance,
        }, f, indent=2)
    print(f"\nEvaluation report saved to {REPORT_PATH}")

    os.makedirs(MODEL_DIR, exist_ok=True)
    joblib.dump({"model": final, "feature_cols": feature_cols, "model_name": best},
                f"{MODEL_DIR}/churn_model.pkl")

    rank_pct, tier = risk_tiers(scores)
    scored = current[["customer_id"]].copy()
    scored["churn_risk_score"] = scores.round(4)
    scored["risk_rank_pct"] = (rank_pct * 100).round(2)
    scored["risk_tier"] = tier
    scored = scored.sort_values("churn_risk_score", ascending=False)
    write_table(scored, SCORES_TABLE)
    print(f"\nChurn risk scores for all {len(scored)} households saved to business_agent_analytics.{SCORES_TABLE}")
    print(f"High-risk (call list) households: {(scored.risk_tier == 'High').sum()}")

    write_table(reasons, REASONS_TABLE)
    top = reasons[reasons["rank"] == 1]
    print(f"Reasons for every score saved to business_agent_analytics.{REASONS_TABLE}; the strongest factor is")
    for label, n in top.factor_label.value_counts().head(4).items():
        print(f"  {label:<36} for {n} households")


if __name__ == "__main__":
    main()
