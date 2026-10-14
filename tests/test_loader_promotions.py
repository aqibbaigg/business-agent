"""Promotions in the loader (scripts/load_dataset.py build_promotions): source rows are product x store x week;
the warehouse keeps, per product and Monday week, how many stores had it on display and in the mailer."""
import pandas as pd

from conftest import load_module

loader = load_module("scripts/load_dataset.py", "load_dataset_under_test")
SPEC = {"product_id": {"column": "product_id", "parse": "numeric_id"},
        "week": {"column": "week", "week_1_starts": "2016-12-26"},
        "on_display": "display_location != '0'", "in_mailer": "mailer_location != '0'"}
PRODUCTS = pd.DataFrame({"product_id": [1, 2], "sku": ["100", "200"]})     # source code 300 is not a product


def test_promotions_become_weekly_store_counts(tmp_path):
    src = tmp_path / "promotions.csv"
    pd.DataFrame({"product_id": ["100", "100", "100", "200", "300"], "store_id": [1, 2, 3, 1, 1],
                  "display_location": ["0", "3", "A", "0", "5"], "mailer_location": ["A", "0", "0", "0", "0"],
                  "week": [2, 2, 2, 2, 3]}).to_csv(src, index=False)
    table, note = loader.build_promotions({"promotions": {"file": str(src), **SPEC}}, PRODUCTS)
    assert list(table.columns) == loader.PROMO_COLS
    assert table.to_dict("records") == [{"product_id": 1, "week_start": pd.Timestamp("2017-01-02").date(),
                                         "display_stores": 2, "mailer_stores": 1}]   # product 2: nothing promoted
    assert note["provided"] and note["rows_unmatched_product"] == 1                 # code 300 has no product


def test_no_promotions_section_means_an_empty_table():
    table, note = loader.build_promotions({}, PRODUCTS)
    assert table.empty and list(table.columns) == loader.PROMO_COLS
    assert note == {"provided": False}
