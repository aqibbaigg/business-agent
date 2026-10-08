"""Reasons behind each churn score (ml/customer_scoring/churn_model.py), checked on synthetic households."""
import numpy as np
import pandas as pd
import pytest

from conftest import load_module

cm = load_module("ml/customer_scoring/churn_model.py", "churn_model_under_test")


@pytest.fixture(scope="module")
def households():
    rng = np.random.default_rng(0)
    n = 400
    X = pd.DataFrame({
        "recency_days": rng.integers(0, 180, n), "frequency": rng.integers(1, 120, n),
        "monetary_net": rng.gamma(2, 400, n), "order_count_trend": rng.integers(-40, 40, n),
        "tenure_days": rng.integers(30, 305, n), "seg_High Value": rng.integers(0, 2, n),
        "seg_Low Value": rng.integers(0, 2, n), "odd_input": rng.normal(size=n),
    })
    logit = 0.03 * X.recency_days - 0.04 * X.frequency - 0.05 * X.order_count_trend - 1.5
    y = pd.Series((rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int))
    return X, y


def test_logistic_contributions_add_up_to_the_score(households):
    X, y = households
    model = cm.candidates(cm.pos_weight(y))["logistic_regression"].fit(X, y)
    contrib = cm.contributions("logistic_regression", model, X)
    intercept = model.named_steps["logisticregression"].intercept_[0]
    assert np.allclose(contrib.sum(axis=1) + intercept, model.decision_function(X))


def test_contributions_point_the_right_way(households):
    X, y = households
    model = cm.candidates(cm.pos_weight(y))["logistic_regression"].fit(X, y)
    contrib = cm.contributions("logistic_regression", model, X)
    long_gone = X.recency_days.idxmax()                # the longest absence pushes risk up
    assert contrib.loc[long_gone, "recency_days"] > 0


def test_inputs_are_grouped_into_factors(households):
    X, _ = households
    groups = cm.factor_columns(X.columns)
    assert set(groups["activity"]) == {"frequency", "monetary_net", "seg_High Value", "seg_Low Value"}
    assert groups["recency"] == ["recency_days"] and groups["trend"] == ["order_count_trend"]
    assert groups["other"] == ["odd_input"]
    assert sum(len(v) for v in groups.values()) == len(X.columns)      # every input in exactly one factor


def test_reasons_table(households):
    X, y = households
    model = cm.candidates(cm.pos_weight(y))["logistic_regression"].fit(X, y)
    contrib = cm.contributions("logistic_regression", model, X)
    ids = pd.Series(range(1000, 1000 + len(X)))
    table = cm.reasons_table(ids, contrib)
    factors = len(cm.factor_columns(X.columns))
    assert len(table) == len(X) * factors
    one = table[table.customer_id == 1000].sort_values("rank")
    assert list(one["rank"]) == list(range(1, factors + 1))
    assert one.contribution.abs().is_monotonic_decreasing                # rank 1 = strongest push
    assert ((table.contribution > 0) == (table.effect == "raises risk")).all()
    grouped = contrib.loc[0, ["frequency", "monetary_net", "seg_High Value", "seg_Low Value"]].sum()
    assert one.loc[one.factor == "activity", "contribution"].item() == pytest.approx(grouped, abs=1e-4)


def test_tree_models_explained_with_shap(households):
    X, y = households
    model = cm.candidates(cm.pos_weight(y))["xgboost"].fit(X, y)
    contrib = cm.contributions("xgboost", model, X)
    assert contrib.shape == X.shape and contrib.notna().all().all()
