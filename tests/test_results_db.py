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


@pytest.mark.slow
def test_database_health_check_passes():
    run = subprocess.run([sys.executable, "check_database.py"], cwd=ROOT / "scripts", capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=600)
    fails = [line for line in run.stdout.splitlines() if "[FAIL]" in line]
    assert run.returncode == 0 and not fails, "\n".join(fails) or run.stdout[-2000:]


@pytest.mark.slow
@pytest.mark.parametrize("page", ["overview", "data_run", "forecast", "customers", "profit", "quality"])
def test_app_page_runs_without_errors(page):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "app.py"), default_timeout=300)
    at.run()
    at.switch_page(f"views/{page}.py")
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.metric) > 0
