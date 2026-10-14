"""Profit-aware discount advice (ml/profit_optimization/discount_optimization.py)."""
import numpy as np
import pandas as pd
import pytest

from conftest import load_module

do = load_module("ml/profit_optimization/discount_optimization.py", "discount_optimization_under_test")


def row(**kw):
    base = {"avg_discount_pct": 15.0, "elasticity": -2.0, "significant_at_5pct": True, "margin_pct": 20.0,
            "margin_is_real": False}
    return pd.Series({**base, **kw})


def test_a_cut_raises_the_price_paid_by_the_right_share():
    dp, dv, dr, _, _ = do.profit_scenario(15, -2.0, 0.2, cut_pp=2)
    assert dp == pytest.approx(2 / 85)                       # 85% paid before, 87% after
    assert dv == pytest.approx(-2.0 * dp)
    assert dr == pytest.approx((1 + dp) * (1 + dv) - 1)


def test_profit_is_zero_exactly_at_the_break_even_margin():
    *_, be = do.profit_scenario(15, -2.5, 0.2)
    assert 0 < be < 1
    assert do.profit_scenario(15, -2.5, be)[3] == pytest.approx(0, abs=1e-12)
    assert do.profit_scenario(15, -2.5, be - 0.05)[3] > 0     # thinner margin: the saved cost wins
    assert do.profit_scenario(15, -2.5, be + 0.05)[3] < 0     # fatter margin: the lost revenue wins


@pytest.mark.parametrize("e", [-1.5, -2.76, -4.0])
def test_break_even_is_the_textbook_markup_for_a_small_cut(e):
    *_, be = do.profit_scenario(15, e, 0.2, cut_pp=0.01)
    assert be == pytest.approx(1 / abs(e), rel=0.01)         # profit-maximising margin = 1 / |elasticity|


@pytest.mark.parametrize("e", [0.0, -0.3, -0.9])
def test_when_revenue_rises_profit_rises_at_any_margin(e):
    dp, dv, dr, dgp, be = do.profit_scenario(15, e, 0.9)
    assert dr > 0 and be == np.inf and dgp > 0


def test_profit_never_looks_worse_than_revenue_when_units_fall():
    for margin in (0.05, 0.3, 0.6, 0.95):
        dp, dv, dr, dgp, _ = do.profit_scenario(15, -2.0, margin)
        assert dgp >= dr                                    # the units not sold no longer cost anything


@pytest.mark.parametrize("kw, starts", [
    ({"avg_discount_pct": 1.0}, "No action"),
    ({"elasticity": np.nan}, "Test cut"),
    ({"significant_at_5pct": False}, "Test cut"),
    ({"elasticity": 0.4}, "Test cut"),
    ({"elasticity": -0.5}, "Reduce discount (a cut raises revenue"),
    ({"elasticity": -2.0, "margin_pct": 20.0}, "Reduce discount if your margin is below"),   # minimum: depends
    ({"elasticity": -2.0, "margin_pct": 60.0}, "Hold discount (a cut loses profit even at the lowest"),
    ({"elasticity": -2.0, "margin_pct": 20.0, "margin_is_real": True}, "Reduce discount (your margin of 20%"),
    ({"elasticity": -2.0, "margin_pct": 60.0, "margin_is_real": True}, "Hold discount (your margin of 60%"),
])
def test_advice_rules(kw, starts):
    assert do.recommend(row(**kw)).startswith(starts)


def test_the_old_revenue_only_advice_is_kept_for_comparison():
    assert do.revenue_only_recommendation(row(elasticity=-2.0)) == "Hold discount"
    assert do.revenue_only_recommendation(row(elasticity=-0.5)) == "Reduce discount"
    assert do.recommend(row(elasticity=-2.0)).startswith("Reduce discount if")      # profit view differs


def test_the_real_margin_is_used_when_the_dataset_has_real_cost():
    items = pd.DataFrame({"category": ["A", "A", "B", "B"], "net_sales": [100.0, 100.0, 50.0, 50.0],
                          "estimated_min_gross_profit": [10.0, 10.0, 5.0, np.nan],
                          "gross_profit": [40.0, 40.0, np.nan, np.nan]})
    m = do.margin_by_category(items).set_index("category")
    assert m.loc["A", "margin_is_real"] and m.loc["A", "margin_pct"] == 40.0        # real profit
    assert not m.loc["B", "margin_is_real"] and m.loc["B", "margin_pct"] == 10.0    # estimate, covered sales only
    assert m.loc["B", "revenue_with_cost"] == 50.0
