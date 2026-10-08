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
from db import read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

MODEL_DIR = "../../models"
REPORT_PATH = "../../reports/churn_model_evaluation.json"
SCORES_TABLE = "customer_churn_scores"

TARGET = "churned"
DROP_COLS = ["customer_id", TARGET]
N_FOLDS = SETTINGS["customer_scoring"]["churn_cv_folds"]
SEED = SETTINGS["general"]["random_seed"]
HIGH_TIER_SHARE = SETTINGS["customer_scoring"]["high_risk_share"]
MEDIUM_TIER_SHARE = SETTINGS["customer_scoring"]["medium_risk_share"]
CALL_LIST_SHARES = SETTINGS["customer_scoring"]["call_list_shares"]


def load():
    df = read_table("customer_features")
    # purchase_consistency_std is NaN for single-order customers — fill with a
    # large value (maximally inconsistent) rather than dropping the row
    df["purchase_consistency_std"] = df["purchase_consistency_std"].fillna(
        df["purchase_consistency_std"].max() * 1.5 if df["purchase_consistency_std"].notna().any() else 999
    )
    return df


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


def feature_importance(name, fitted, X):
    if name == "logistic_regression":
        coefs = fitted.named_steps["logisticregression"].coef_[0]
        return sorted(zip(X.columns, np.abs(coefs).tolist()), key=lambda x: -x[1]), "|standardized coefficient|"
    values = shap.TreeExplainer(fitted).shap_values(X)
    if isinstance(values, list):          # older SHAP: [class0, class1]
        values = values[1]
    values = np.array(values)
    if values.ndim == 3:                  # newer SHAP: (samples, features, classes)
        values = values[:, :, 1]
    return sorted(zip(X.columns, np.abs(values).mean(axis=0).tolist()), key=lambda x: -x[1]), "mean |SHAP value|"


def risk_tiers(scores):
    rank_pct = pd.Series(scores).rank(ascending=False, method="first") / len(scores)
    tier = np.where(rank_pct <= HIGH_TIER_SHARE, "High",
                    np.where(rank_pct <= HIGH_TIER_SHARE + MEDIUM_TIER_SHARE, "Medium", "Low"))
    return rank_pct.values, tier


def main():
    df = load()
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
    scores = final.predict_proba(X)[:, 1]

    raw = candidates(pos_weight(y))[best].fit(X, y)   # uncalibrated fit, for explanations only
    importance, importance_kind = feature_importance(best, raw, X)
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
    scored = df[["customer_id"]].copy()
    scored["churn_risk_score"] = scores.round(4)
    scored["risk_rank_pct"] = (rank_pct * 100).round(2)
    scored["risk_tier"] = tier
    scored = scored.sort_values("churn_risk_score", ascending=False)
    write_table(scored, SCORES_TABLE)
    print(f"\nChurn risk scores for all {len(scored)} households saved to business_agent_analytics.{SCORES_TABLE}")
    print(f"High-risk (call list) households: {(scored.risk_tier == 'High').sum()}")


if __name__ == "__main__":
    main()
