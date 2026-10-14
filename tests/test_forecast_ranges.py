"""Likely ranges of the demand forecast (generate_forecast.apply_range, train_and_evaluate interval sizing)."""
import sys

import numpy as np
import pandas as pd
import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "ml" / "demand_forecast"))
import generate_forecast as gf  # noqa: E402
import train_and_evaluate as te  # noqa: E402


@pytest.mark.parametrize("forecast", [0, 0.5, 3, 120, 2943])
@pytest.mark.parametrize("lo_hi", [(-1.0, 0.5), (0.2, 0.9), (-2.0, -0.5)])
def test_range_contains_forecast_and_stays_positive(forecast, lo_hi):
    low, high = gf.apply_range(forecast, lo_hi)
    assert 0 <= low <= forecast <= high


class RecordingModel:
    """Stands in for the forecast model and keeps every input row it is asked about."""
    def __init__(self):
        self.rows = []

    def predict(self, X):
        self.rows.append(X.iloc[0].to_dict())
        return [10.0]


def test_promotions_and_discount_use_the_plan_else_the_usual_level():
    weeks = pd.date_range("2017-01-02", periods=16, freq="W-MON")
    hist = pd.DataFrame({"week_start": weeks, "quantity": 5.0, "week_index": range(16),
                         "display_stores": [0] * 12 + [4, 4, 0, 0], "mailer_stores": [0] * 14 + [6, 6],
                         "avg_discount_pct": [0.0] * 15 + [40.0]})        # the last week before the forecast: a deal
    model = RecordingModel()
    first_week = weeks[-1] + pd.Timedelta(weeks=1)
    gf.forecast_product(1, hist, model, None, ["display_stores", "mailer_stores", "avg_discount_pct", "lag_1"],
                        planned={"mailer_stores": {first_week: 30}, "avg_discount_pct": {first_week: 25}})
    usual = hist[["display_stores", "mailer_stores", "avg_discount_pct"]].tail(gf.RECENT_WEEKS).mean()
    assert model.rows[0]["mailer_stores"] == 30                          # the planned promotion
    assert model.rows[0]["avg_discount_pct"] == 25                       # the planned discount
    assert model.rows[0]["display_stores"] == pytest.approx(usual.display_stores)
    assert model.rows[1]["mailer_stores"] == pytest.approx(usual.mailer_stores)   # no plan for week 2: usual level
    assert model.rows[1]["avg_discount_pct"] == pytest.approx(usual.avg_discount_pct)   # not last week's 40% deal
    assert len(model.rows) == gf.HORIZON_WEEKS


def test_slow_and_fast_sellers_split_at_the_median():
    assert gf.seller_bands({1: 1, 2: 5, 3: 9, 4: 20}) == {1: "low", 2: "low", 3: "high", 4: "high"}


@pytest.fixture(scope="module")
def backtest_samples():
    """Synthetic forecast-vs-actual cases shaped like recursive_backtest() output: unbiased, 40% log noise."""
    rng = np.random.default_rng(1)
    rows = []
    for start in ["2017-07-17", "2017-08-14", "2017-09-11", "2017-10-09"]:
        for pid in range(150):
            band = "high" if pid % 2 else "low"
            for h, scale in (("7d", 1), ("30d", 4), ("90d", 12)):
                f = rng.uniform(5, 50) * scale
                actual = (f + 1) * np.exp(rng.normal(0, 0.4)) - 1
                rows.append({"start": start, "product_id": pid, "band": band, "kind": "total", "h": h,
                             "forecast": f, "actual": actual})
    return pd.DataFrame(rows)


def test_quantiles_are_sized_per_horizon_and_band(backtest_samples):
    q = te.interval_quantiles(backtest_samples, 0.8)
    assert set(q["total"]) == {"7d", "30d", "90d"}
    for h in q["total"].values():
        for lo, hi in h.values():
            assert lo < 0 < hi                         # unbiased noise: the range sits around the forecast


def test_ranges_hit_their_level_on_unseen_start_weeks(backtest_samples):
    coverage = te.interval_coverage(backtest_samples, 0.8)
    assert set(coverage) == {"7d", "30d", "90d"}
    for v in coverage.values():
        assert 0.72 <= v <= 0.88


def test_total_error_is_the_average_miss_per_horizon():
    cases = pd.DataFrame({"kind": ["total"] * 4 + ["week"], "h": ["7d", "7d", "30d", "30d", "1"],
                          "forecast": [10, 20, 100, 100, 5], "actual": [12, 16, 90, 130, 50]})
    assert te.total_error(cases) == {"7d": 3.0, "30d": 20.0}             # weekly cases are not totals
