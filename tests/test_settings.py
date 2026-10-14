"""config/pipeline_settings.toml holds every model setting; these are the rules the scripts rely on."""
from settings import SETTINGS


def test_every_section_is_present():
    for section in ("general", "pipeline", "cost_estimate", "customer_scoring", "demand_forecast", "profit",
                    "price_elasticity", "margin_leakage"):
        assert section in SETTINGS, section


def test_optional_steps_are_plain_switches():
    assert isinstance(SETTINGS["pipeline"]["power_bi_export"], bool)


def test_churn_windows_and_tiers():
    cs = SETTINGS["customer_scoring"]
    assert cs["history_window_days"] > cs["label_window_days"] > 0
    assert 0 < cs["high_risk_share"] < cs["high_risk_share"] + cs["medium_risk_share"] < 1
    assert cs["churn_cv_folds"] >= 2
    assert all(0 < s < 1 for s in cs["call_list_shares"])


def test_forecast_settings():
    df = SETTINGS["demand_forecast"]
    assert df["horizon_weeks"] >= 12                  # the 90-day horizon is read off the weekly series
    assert 0.5 <= df["interval_level"] < 1
    assert df["interval_origins"] >= 2                # ranges are checked on start weeks left out of the sizing
    assert max(df["lags"]) <= 12
