"""Model health drift rules (scripts/model_health.py): quiet on noise, loud on a real fault."""
import numpy as np
import pandas as pd
import pytest

from conftest import load_module

mh = load_module("scripts/model_health.py", "model_health_under_test")


def test_psi_is_zero_for_the_same_data_and_large_for_a_shift():
    rng = np.random.default_rng(0)
    x = rng.normal(100, 15, 3000)
    assert mh.psi(x, x) == pytest.approx(0, abs=1e-9)
    assert mh.psi(x, x + 30) > mh.VERY                       # two standard deviations higher
    assert mh.outside_share(x, x) == 0
    assert mh.outside_share([0, 10], [5, 11, 12, -1]) == 0.75


def test_a_value_never_seen_in_training_counts_as_a_shift():
    assert mh.psi([0, 1] * 500, [0, 1] * 500) == pytest.approx(0, abs=1e-9)
    assert mh.psi([0, 1] * 500, [0, 1, 2, 2] * 250) > mh.VERY     # half the rows have a new value


def test_random_halves_of_the_same_data_are_never_flagged():
    rng = np.random.default_rng(1)
    data = pd.DataFrame({"spend": rng.lognormal(4, 1, 2400), "visits": rng.poisson(6, 2400),
                         "member": rng.integers(0, 2, 2400)})
    for _ in range(20):
        half = rng.random(len(data)) < 0.5
        d = mh.drift("Churn", data[half], data[~half], list(data), {}, {})
        assert set(d.status) == {"GOOD"}, d


def test_the_old_tenure_bug_is_flagged_even_with_a_note():
    rng = np.random.default_rng(2)
    train = pd.DataFrame({"tenure_days": rng.integers(0, 305, 2000)})
    now = pd.DataFrame({"tenure_days": train.tenure_days + 60})             # 60 days later, no cap
    d = mh.drift("Churn", train, now, ["tenure_days"], {}, mh.CHURN_NOTES)
    assert d.status.iloc[0] == "PROBLEM" and d.difference.iloc[0] == "Outside what it learned"
    assert mh.inputs_check("Churn", d)["status"] == "PROBLEM"


@pytest.mark.parametrize("p, out, note, calendar, expected", [
    (0.02, 0.0, "", False, ("Same", "GOOD")),
    (0.15, 0.0, "", False, ("Somewhat different", "GOOD")),
    (0.60, 0.0, "", False, ("Very different", "WATCH")),
    (0.60, 0.0, "smoother by design", False, ("Very different", "INFO")),      # expected: a note, no alarm
    (0.60, 0.30, "smoother by design", False, ("Outside what it learned", "PROBLEM")),   # a note never hides this
    (9.00, 1.00, "the calendar moves on", True, ("Outside what it learned", "INFO")),    # future weeks: expected
])
def test_verdict_rules(p, out, note, calendar, expected):
    assert mh.verdict(p, out, note, calendar) == expected


def test_overall_status_is_the_worst_check():
    checks = [{"status": s} for s in ("GOOD", "INFO", "WATCH", "GOOD")]
    assert mh.overall(checks) == "WATCH"
    assert mh.overall([{"status": "INFO"}]) == "INFO"
