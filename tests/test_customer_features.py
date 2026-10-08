"""Customer features and dates (ml/customer_scoring/feature_engineering.py) on a tiny synthetic shop."""
import pandas as pd
import pytest

from conftest import load_module

fe = load_module("ml/customer_scoring/feature_engineering.py", "customer_features_under_test")


@pytest.fixture(scope="module")
def shop():
    days = pd.date_range("2017-01-01", "2018-01-01", freq="7D")
    rows = []
    for i, d in enumerate(days):                         # customer 1 shops weekly all year
        rows.append((len(rows) + 1, 1, d))
    for d in days[:5]:                                   # customer 2 stops after January
        rows.append((len(rows) + 1, 2, d))
    sales = pd.DataFrame(rows, columns=["transaction_id", "customer_id", "transaction_date"])
    sales["total_net_amount"] = 20.0
    sales["estimated_min_gross_profit"] = 5.0
    sales["estimate_covered_net_sales"] = 20.0
    items = pd.DataFrame({"transaction_id": sales.transaction_id, "product_id": 7, "discount_pct": 10.0})
    customers = pd.DataFrame({"customer_id": [1, 2, 3],
                              "onboarding_date": pd.to_datetime(["2017-01-01", "2017-01-01", "2017-01-08"])})
    products = pd.DataFrame({"product_id": [7], "category": ["GROCERY"]})
    return sales, items, customers, products


def test_dates(shop):
    sales = shop[0]
    assert fe.scoring_date(sales) == pd.Timestamp("2017-12-31")
    assert fe.cutoff_date(sales) == fe.scoring_date(sales) - pd.Timedelta(days=fe.LABEL_WINDOW_DAYS)
    assert fe.tenure_cap(sales) == (fe.cutoff_date(sales) - pd.Timestamp("2017-01-01")).days


def test_scoring_features_cap_tenure_and_keep_inactive_customers(shop):
    sales, items, customers, products = shop
    cap = fe.tenure_cap(sales)
    now = fe.build_features(sales, items, customers, products, fe.scoring_date(sales), cap)
    assert set(now.customer_id) == {1, 2, 3}                       # customer 3 never bought: still scored
    assert now.tenure_days.max() == cap                            # no one looks older than in training
    quiet = now.set_index("customer_id").loc[3]
    assert quiet.frequency == 0 and quiet.recency_days == fe.TRAILING_WINDOW_DAYS


def test_labels_look_forward_only(shop):
    sales, items, customers, products = shop
    cutoff = fe.cutoff_date(sales)
    train = fe.build_labels(sales, fe.build_features(sales, items, customers, products, cutoff), cutoff)
    churned = train.set_index("customer_id").churned
    assert churned[1] == 0 and churned[2] == 1                    # 2 bought nothing after the cutoff
