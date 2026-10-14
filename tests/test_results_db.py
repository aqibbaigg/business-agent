"""Checks on the real results in PostgreSQL (needs the database and a finished run_full_pipeline.py)."""
import json
import subprocess
import sys

import pandas as pd
import pytest

from conftest import ROOT

pytestmark = pytest.mark.db


def table(name):
    from db import read_table
    return read_table(name)


def test_every_customer_is_scored_with_reasons():
    customers, scores = table("dim_customer"), table("customer_churn_scores")
    current, reasons = table("customer_features_current"), table("customer_churn_reasons")
    assert len(scores) == len(current) == len(customers)
    assert scores.churn_risk_score.between(0, 1).all()
    assert set(reasons.customer_id) == set(scores.customer_id)
    assert (scores.risk_tier == "High").mean() == pytest.approx(0.10, abs=0.01)


def test_scores_look_forward_from_the_last_day_of_data():
    from db import WAREHOUSE_SCHEMA, read_sql
    from settings import SETTINGS
    report = json.loads((ROOT / "reports" / "churn_model_evaluation.json").read_text(encoding="utf-8"))
    last = pd.Timestamp(read_sql(f"SELECT MAX(transaction_date) AS d FROM {WAREHOUSE_SCHEMA}.fact_sales").d.iloc[0])
    window = SETTINGS["customer_scoring"]["label_window_days"]
    assert report["scored_as_of"] == str(last.date())
    assert report["trained_as_of"] == str((last - pd.Timedelta(days=window)).date())


def test_forecast_ranges_contain_the_forecast():
    fc, weekly = table("demand_forecast_output"), table("demand_forecast_weekly")
    for h in ("7d", "30d", "90d"):
        assert (fc[f"forecast_{h}_low"] <= fc[f"forecast_{h}"]).all()
        assert (fc[f"forecast_{h}"] <= fc[f"forecast_{h}_high"]).all()
    assert len(weekly) == len(fc) * weekly.step_week.max()
    assert (weekly.forecast_low <= weekly.forecast_qty).all() and (weekly.forecast_qty <= weekly.forecast_high).all()
    first = weekly[weekly.step_week == 1].set_index("product_id").forecast_qty
    assert (first - fc.set_index("product_id").forecast_7d).abs().max() < 0.06    # same numbers, two tables


def test_promotions_reach_the_forecast():
    report = json.loads((ROOT / "reports" / "loaded_dataset.json").read_text(encoding="utf-8"))
    feats = table("demand_features")
    if not (report.get("promotions") or {}).get("provided"):
        assert "display_stores" not in feats                         # no promotions: forecast as before
        return
    assert len(table("fact_promotions_weekly")) == report["promotions"]["product_weeks"]
    promoted = feats[["display_stores", "mailer_stores"]].sum(axis=1) > 0
    assert 0.2 < promoted.mean() < 0.95                               # some weeks promoted, not all
    assert feats.quantity[feats.mailer_stores > 0].mean() > feats.quantity[feats.mailer_stores == 0].mean()


def test_a_planned_promotion_narrows_the_forecast_error():
    ev = json.loads((ROOT / "reports" / "demand_forecast_evaluation.json").read_text(encoding="utf-8"))
    iv = ev["intervals"]
    if ev["selected_model"] not in ("lightgbm", "xgboost"):           # a baseline ignores promotions and discount
        return
    for h in ("7d", "30d", "90d"):
        assert 0.7 <= iv["coverage_planned"][h] <= 0.9                 # the what-if ranges hold their 80% too
        assert iv["total_error_planned"][h] < iv["total_error"][h]     # knowing the plan helps


def test_power_bi_checks_follow_the_export_switch():
    from settings import SETTINGS
    report = json.loads((ROOT / "reports" / "validation_report.json").read_text(encoding="utf-8"))
    csv_checks = [ch for ch in report["checks"] if ch["section"] == 2 or "CSV" in ch["check"]]
    assert csv_checks
    if SETTINGS["pipeline"]["power_bi_export"]:
        assert all(ch["status"] != "SKIP" for ch in csv_checks)
    else:                                                             # old CSVs are not checked as if current
        assert all(ch["status"] == "SKIP" for ch in csv_checks)
    assert report["overall_status"] != "FAIL"


def test_discount_advice_is_judged_by_profit():
    from conftest import load_module
    do = load_module("ml/profit_optimization/discount_optimization.py", "discount_optimization_under_test")
    dr = table("discount_optimization_recommendations")
    for r in dr.itertuples():
        if r.avg_discount_pct < do.TEST_CUT_PP or not do.usable_elasticity(r):
            continue
        assert r.scenario_profit_change >= r.revenue_with_cost * r.scenario_net_revenue_change_pct / 100 - 0.01
        if pd.isna(r.break_even_margin_pct):                          # revenue rises: profit at any margin
            assert r.recommendation.startswith("Reduce discount (a cut raises revenue")
        elif r.margin_pct >= r.break_even_margin_pct:
            assert r.recommendation.startswith("Hold")
        else:
            assert r.recommendation.startswith("Reduce discount")
            assert f"{r.break_even_margin_pct / 100:.0%}" in r.recommendation


def test_model_health_covers_every_model_that_ran():
    from conftest import load_module
    mh = load_module("scripts/model_health.py", "model_health_under_test")
    checks, drift = table("model_health_checks"), table("model_input_drift")
    assert set(checks.status) <= {"GOOD", "WATCH", "PROBLEM", "INFO"}
    for model, module in (("Demand forecast", "demand_forecast"), ("Churn", "churn_prediction")):
        assert (model in set(checks.model)) == (not mh.module_blocked(module)), model
    churn = drift[drift.model == "Churn"]
    if len(churn):                                   # every churn input is compared with its training data
        import joblib
        assert set(churn.input) == set(joblib.load(ROOT / "models" / "churn_model.pkl")["feature_cols"])


def test_model_health_is_quiet_on_random_halves_of_real_data():
    """Noise control: two random halves of the churn training data must never look different."""
    import joblib
    import numpy as np
    from conftest import load_module
    mh = load_module("scripts/model_health.py", "model_health_under_test")
    train = table("customer_features")
    cols = joblib.load(ROOT / "models" / "churn_model.pkl")["feature_cols"]
    rng = np.random.default_rng(7)
    for _ in range(20):
        half = rng.random(len(train)) < 0.5
        d = mh.drift("Churn", train[half], train[~half], cols, {}, {})
        assert set(d.status) == {"GOOD"} and d.psi.max() < mh.SOMEWHAT, d.sort_values("psi").tail(3)


def test_model_health_flags_the_old_tenure_bug_on_real_data():
    """Planted problem: score tenure without the Step 1 cap, as before the fix -> PROBLEM."""
    from conftest import load_module
    from db import WAREHOUSE_SCHEMA, read_sql
    mh = load_module("scripts/model_health.py", "model_health_under_test")
    train, now = table("customer_features"), table("customer_features_current")
    first = read_sql(f"SELECT customer_id, MIN(transaction_date) AS first FROM {WAREHOUSE_SCHEMA}.fact_sales "
                     "GROUP BY customer_id", parse_dates=["first"])
    last = pd.Timestamp(read_sql(f"SELECT MAX(transaction_date) AS d FROM {WAREHOUSE_SCHEMA}.fact_sales").d.iloc[0])
    bug = now.merge(first, on="customer_id").assign(tenure_days=lambda d: (last - d["first"]).dt.days)
    today = mh.drift("Churn", train, now, ["tenure_days"], {}, mh.CHURN_NOTES)
    planted = mh.drift("Churn", train, bug, ["tenure_days"], {}, mh.CHURN_NOTES)
    assert today.status.iloc[0] != "PROBLEM"                           # today's capped tenure: expected
    assert planted.status.iloc[0] == "PROBLEM" and planted.outside_range_share.iloc[0] > 0.5


@pytest.mark.slow
def test_forecast_what_if_box():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "app.py"), default_timeout=300)
    at.run()
    at.switch_page("views/forecast.py")
    at.run()
    discount = [s for s in at.slider if (s.key or "").startswith("whatif_discount_")]
    assert len(discount) == 1
    plain = len(at.metric)
    discount[0].set_value(0 if discount[0].value else 20).run()      # plan another discount for the next 4 weeks
    assert not at.exception, [e.message for e in at.exception]
    labels = [m.label for m in at.metric]
    assert len(at.metric) == plain + 4 and "In the planned weeks" in labels
    assert all("vs usual" in m.delta for m in at.metric[plain:])
    at.selectbox[0].set_value(at.selectbox[0].options[1]).run()       # another product: plan starts over
    assert len(at.metric) == plain


@pytest.mark.slow
def test_database_health_check_passes():
    run = subprocess.run([sys.executable, "check_database.py"], cwd=ROOT / "scripts", capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=600)
    fails = [line for line in run.stdout.splitlines() if "[FAIL]" in line]
    assert run.returncode == 0 and not fails, "\n".join(fails) or run.stdout[-2000:]


@pytest.mark.slow
@pytest.mark.parametrize("page", ["overview", "data_run", "forecast", "customers", "profit", "quality", "health"])
def test_app_page_runs_without_errors(page):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "app.py"), default_timeout=300)
    at.run()
    at.switch_page(f"views/{page}.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.metric) > 0
