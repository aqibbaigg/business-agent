"""
Business Agent — Generic Dataset Loader

Loads ANY transactional dataset into the warehouse, given a mapping file
(config/mappings/*.toml). Replaces the dataset-specific build: the same mapping
the readiness gate checks is the one that gets loaded.

    1. Readiness gate (check_dataset_readiness.py): refuses the dataset if a
       required field is missing or unusable. Nothing is written in that case.
    2. Customers first seen after the churn-scoring cutoff are dropped (they have
       no history to score; the window comes from the churn model's own setting).
    3. Money: net sales and each discount rounded to the cent;
       gross = net + retailer discount; unit price = gross / quantity.
    4. Minimum-cost estimate per product (always, since the profit modules use
       it); REAL cost columns are filled only when the dataset has real cost.
    5. Star-schema tables -> sync checks on every row -> PostgreSQL (all or nothing).

Keys: if a dataset's product / customer / store / supplier IDs are all whole
numbers they are kept as they are; otherwise each code gets an integer key and
the original code is kept in sku / customer_code / store_code / supplier_code.

    python load_dataset.py ../config/mappings/complete_journey.toml --reset
    python load_dataset.py ../config/mappings/uci_online_retail.toml --dry-run
    python load_dataset.py ../config/mappings/complete_journey.toml --compare

--dry-run  builds and validates every table but loads nothing
--compare  builds the tables and diffs them against the warehouse now in PostgreSQL
--reset    allows replacing an existing warehouse (it is wiped first)

Writes reports/loaded_dataset.json (which dataset is loaded, which fields are real
and which are placeholders, module readiness) after a successful load.
"""

import argparse
import importlib.util
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db import WAREHOUSE_TABLES, ensure_database, read_table, table_exists  # noqa: E402

REPORT = ROOT / "reports" / "loaded_dataset.json"
NO_CATEGORY = "UNCATEGORIZED"   # dim_product.category is NOT NULL; marked as a placeholder in the report
VARCHAR = {("dim_product", "sku"): 30, ("dim_product", "product_name"): 150, ("dim_product", "category"): 50,
           ("dim_product", "sub_category"): 50, ("dim_product", "brand"): 20, ("dim_product", "unit_of_measure"): 20,
           ("dim_customer", "customer_code"): 20, ("dim_location", "store_code"): 20,
           ("dim_supplier", "supplier_code"): 20, ("fact_sales", "transaction_id"): 20}
CUSTOMER_ATTRS = ["age", "income", "home_ownership", "marital_status", "household_size", "household_comp", "kids_count"]


def _module(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _module("scripts/check_dataset_readiness.py", "readiness")
build = _module("scripts/build_from_complete_journey.py", "build_cj")   # shared: spend_tier, COPY loader
churn_fe = _module("ml/customer_scoring/feature_engineering.py", "churn_fe")


def key_map(codes):
    """code -> integer key. Whole-number codes are kept; anything else is numbered in sorted order."""
    uniq = pd.Series(codes.dropna().unique()).astype(str)
    if uniq.str.fullmatch(r"\d{1,9}").all():
        return {c: int(c) for c in uniq}, True
    return {c: i for i, c in enumerate(sorted(uniq), start=1)}, False


def first_per(df, key, cols):
    """Most frequent non-null value of each column per key (ties: the first in sorted order)."""
    out, conflicts = {}, {}
    for c in cols:
        if c not in df:
            continue
        sub = df[[key, c]].dropna()
        counts = sub.groupby([key, c], sort=True).size().reset_index(name="n")
        conflicts[c] = int((counts.groupby(key).size() > 1).sum())
        counts = counts.sort_values([key, "n"], ascending=[True, False], kind="stable")
        out[c] = counts.drop_duplicates(key).set_index(key)[c]
    return pd.DataFrame(out), conflicts


# ---------------------------------------------------------------------

def prepare_lines(valid, fields, mapping):
    """Canonical rows -> line frame with warehouse money columns."""
    tx = valid.copy()
    has = lambda f: fields.get(f, {}).get("status") in ("mapped", "derived")  # noqa: E731

    # customers first seen after the churn-scoring cutoff have no history to score
    dates = tx.transaction_date.dt.normalize()
    cutoff = dates.max() - pd.Timedelta(days=churn_fe.LABEL_WINDOW_DAYS)
    first = dates.groupby(tx.customer_id).transform("min")
    late = first > cutoff
    print(f"  dropped {tx.customer_id[late].nunique():,} customers first seen after the scoring cutoff "
          f"{cutoff.date()} ({int(late.sum()):,} lines, {tx.net_sales[late].sum():,.2f} net sales)")
    tx = tx[~late].copy()

    tx["net_sales"] = tx.net_sales.round(2)
    zero = tx.net_sales <= 0   # e.g. 1 x 0.001: positive in the source, $0.00 at the cent (warehouse needs > 0)
    if zero.any():
        print(f"  dropped {int(zero.sum()):,} lines whose net sales round to $0.00")
        tx = tx[~zero].copy()
    if has("loyalty_discount") or has("coupon_match_discount"):
        tx["retail_disc"] = tx.get("loyalty_discount", 0).fillna(0).round(2) if has("loyalty_discount") else 0.0
        tx["coupon_match_disc"] = tx.coupon_match_discount.fillna(0).round(2) if has("coupon_match_discount") else 0.0
    elif has("discount_amount"):
        tx["retail_disc"], tx["coupon_match_disc"] = tx.discount_amount.fillna(0).round(2), 0.0
    else:
        tx["retail_disc"], tx["coupon_match_disc"] = 0.0, 0.0
    tx["coupon_disc"] = tx.manufacturer_coupon.fillna(0).round(2) if has("manufacturer_coupon") else 0.0
    tx["retailer_discount_amount"] = (tx.retail_disc + tx.coupon_match_disc).round(2)
    bad = int(((tx.retail_disc < 0) | (tx.coupon_match_disc < 0)).sum())
    if bad:
        sys.exit(f"REFUSED: {bad:,} lines have a negative discount. Fix the mapping (discounts are positive amounts).")
    tx["gross_amount"] = (tx.net_sales + tx.retailer_discount_amount).round(2)
    tx["unit_price"] = tx.gross_amount / tx.quantity
    tx["discount_pct"] = tx.retailer_discount_amount / tx.gross_amount * 100
    tx["real_unit_cost"] = tx.unit_cost if has("unit_cost") else np.nan
    return tx


def add_cost_estimate(tx):
    """Same minimum-cost estimate as the original build (5th-percentile net unit price, 10+ sales)."""
    net_unit = tx.net_sales / tx.quantity
    g = net_unit.groupby(tx.product_key)
    prod = pd.DataFrame({"cost_estimate_lines": g.size(), "ceiling": g.quantile(build.COST_ESTIMATE_PERCENTILE),
                         "median_net_unit_price": g.median()})
    prod["estimated_max_unit_cost"] = prod.ceiling.where(prod.cost_estimate_lines >= build.COST_ESTIMATE_MIN_LINES).round(4)
    prod["estimated_min_margin_pct"] = ((prod.median_net_unit_price - prod.estimated_max_unit_cost)
                                        / prod.median_net_unit_price * 100).round(2)
    prod = prod[["cost_estimate_lines", "estimated_max_unit_cost", "estimated_min_margin_pct"]]
    tx = tx.merge(prod[["estimated_max_unit_cost"]], left_on="product_key", right_index=True, how="left")
    tx["estimated_max_line_cost"] = (tx.quantity * tx.estimated_max_unit_cost).round(2)
    tx["estimated_min_gross_profit"] = (tx.net_sales - tx.estimated_max_line_cost).round(2)
    covered = tx.estimated_max_unit_cost.notna()
    print(f"  cost estimate: {prod.estimated_max_unit_cost.notna().sum():,} of {len(prod):,} products | "
          f"{covered.mean() * 100:.1f}% of lines | {tx.net_sales[covered].sum() / tx.net_sales.sum() * 100:.1f}% of revenue")
    return tx, prod


def build_tables(tx, mapping, has_real_cost):
    wh = mapping.get("warehouse", {})
    notes = {}
    t = {}

    # keys
    pmap, p_native = key_map(tx.product_id)
    cmap, c_native = key_map(tx.customer_id)
    tx["product_key"] = tx.product_id.map(pmap).astype(np.int64)
    tx["customer_key"] = tx.customer_id.map(cmap).astype(np.int64)
    has_store = "store_id" in tx and tx.store_id.notna().any()
    smap, s_native = key_map(tx.store_id) if has_store else ({}, True)
    tx["store_key"] = tx.store_id.map(smap).astype("Int64") if has_store else pd.array([pd.NA] * len(tx), dtype="Int64")
    notes["keys"] = {"product": "source ids" if p_native else "assigned (code kept in sku)",
                     "customer": "source ids" if c_native else "assigned (code kept in customer_code)",
                     "store": ("source ids" if s_native else "assigned (code kept in store_code)") if has_store else "none"}
    tx["transaction_timestamp"] = tx.transaction_date
    tx["transaction_date"] = tx.transaction_date.dt.normalize()

    tx, cost_est = add_cost_estimate(tx)

    d = pd.DataFrame({"date_key": pd.date_range(tx.transaction_date.min(), tx.transaction_date.max(), freq="D")})
    d["year"], d["quarter"], d["month"] = d.date_key.dt.year, d.date_key.dt.quarter, d.date_key.dt.month
    d["month_name"] = d.date_key.dt.month_name()
    d["week_of_year"] = d.date_key.dt.isocalendar().week.astype(int)
    d["day_of_week"] = d.date_key.dt.dayofweek
    d["day_name"] = d.date_key.dt.day_name()
    d["is_weekend"] = d.day_of_week.isin([5, 6])
    d["date_key"] = d.date_key.dt.date
    t["dim_date"] = d

    if has_store:
        inv = {v: k for k, v in smap.items()}
        stores = sorted(tx.store_key.dropna().astype(int).unique())
        t["dim_location"] = pd.DataFrame({"location_id": stores,
                                          "store_code": [wh.get("store_code_prefix", "") + inv[s] for s in stores],
                                          "emirate": None, "city": None, "region_type": None})
    else:
        t["dim_location"] = pd.DataFrame(columns=["location_id", "store_code", "emirate", "city", "region_type"])

    attrs, conflicts = first_per(tx, "product_key", ["product_id", "product_name", "category", "sub_category",
                                                     "brand", "unit_of_measure", "supplier_id"])
    notes["product_attribute_conflicts"] = {k: v for k, v in conflicts.items() if v}
    if "supplier_id" in attrs and attrs.supplier_id.notna().any():
        sup_map, _ = key_map(attrs.supplier_id)
        sup_inv = {v: k for k, v in sup_map.items()}
        attrs["supplier_key"] = attrs.supplier_id.map(sup_map).astype("Int64")
        mfr = sorted(attrs.supplier_key.dropna().astype(int).unique())
        t["dim_supplier"] = pd.DataFrame({"supplier_id": mfr,
                                          "supplier_code": [wh.get("supplier_code_prefix", "") + sup_inv[m] for m in mfr],
                                          "supplier_name": None, "country": None, "default_lead_time_days": None,
                                          "payment_terms_days": None, "is_active": None})
    else:
        attrs["supplier_key"] = pd.array([pd.NA] * len(attrs), dtype="Int64")
        t["dim_supplier"] = pd.DataFrame(columns=["supplier_id", "supplier_code", "supplier_name", "country",
                                                  "default_lead_time_days", "payment_terms_days", "is_active"])
    if "category" not in attrs:
        attrs["category"] = NO_CATEGORY
        notes["category"] = f"not in dataset: every product set to '{NO_CATEGORY}' (placeholder)"
    else:
        attrs["category"] = attrs.category.fillna(NO_CATEGORY)

    median_shelf = tx.groupby("product_key").unit_price.median()
    real_std = None
    if has_real_cost:
        w = tx.dropna(subset=["real_unit_cost"])
        real_std = ((w.real_unit_cost * w.quantity).groupby(w.product_key).sum()
                    / w.quantity.groupby(w.product_key).sum()).round(4)
    keys = attrs.index.to_series()
    p = pd.DataFrame({
        "product_id": keys.values,
        "sku": attrs.product_id.values,
        "product_name": attrs.get("product_name"),
        "category": attrs.category,
        "sub_category": attrs.get("sub_category"),
        "brand": attrs.get("brand"),
        "unit_of_measure": attrs.get("unit_of_measure"),
        "primary_supplier_id": attrs.supplier_key,
        "standard_cost": keys.map(real_std) if real_std is not None else None,
        "list_price": keys.map(median_shelf).round(4),
        "min_order_qty": None,
        "is_active": None,
    }).reset_index(drop=True).merge(cost_est, left_on="product_id", right_index=True, how="left")
    t["dim_product"] = p.sort_values("product_id").reset_index(drop=True)

    g = tx.groupby("customer_key")
    c = pd.DataFrame({
        "customer_id": g.size().index,
        "onboarding_date": g.transaction_date.min().dt.date.values,
        "location_id": (g.store_key.agg(lambda s: s.dropna().mode().iloc[0] if s.notna().any() else pd.NA)
                        .astype("Int64").values),
        "annual_net_spend": g.net_sales.sum().round(2).values,
    })
    cinv = {v: k for k, v in cmap.items()}
    c["customer_code"] = wh.get("customer_code_prefix", "") + c.customer_id.map(cinv)
    c["customer_name"] = None
    c["customer_segment"] = build.spend_tier(c.annual_net_spend)
    c["credit_terms_days"], c["is_active"], c["sales_rep"] = None, None, None
    ca = mapping.get("customer_attributes")
    if ca:
        demo = gate.read_file(ca["file"])
        key = gate.numeric_id(demo[ca["key"]]).astype("string") if ca.get("key_parse") == "numeric_id" \
            else demo[ca["key"]].astype("string")
        demo = demo.assign(customer_id=key.map(cmap))[["customer_id"] + list(ca["columns"].values())]
        demo = demo.rename(columns={v: k for k, v in ca["columns"].items()}).dropna(subset=["customer_id"])
        demo["customer_id"] = demo.customer_id.astype(np.int64)
        c = c.merge(demo, on="customer_id", how="left")
    for col in CUSTOMER_ATTRS:
        if col not in c:
            c[col] = None
    t["dim_customer"] = c[["customer_id", "customer_code", "customer_name", "customer_segment", "location_id",
                           "onboarding_date", "credit_terms_days", "is_active", "sales_rep", "annual_net_spend"]
                          + CUSTOMER_ATTRS].sort_values("customer_id").reset_index(drop=True)

    # lines: same order as the original build (timestamp, transaction, product)
    num_tx = tx.transaction_id.str.fullmatch(r"\d+").all()
    tx["_tx_sort"] = tx.transaction_id.astype("int64") if num_tx else tx.transaction_id
    tx = tx.sort_values(["transaction_timestamp", "_tx_sort", "product_key"], kind="stable").reset_index(drop=True)
    real = tx.real_unit_cost
    items = pd.DataFrame({
        "sales_item_id": np.arange(1, len(tx) + 1),
        "transaction_id": tx.transaction_id.astype(str),
        "product_id": tx.product_key,
        "quantity": tx.quantity,
        "unit_price": tx.unit_price.round(4),
        "discount_pct": tx.discount_pct.round(2),
        "net_sales": tx.net_sales,
        "unit_cost": real.round(4) if has_real_cost else None,
        "gross_profit": (tx.net_sales - tx.quantity * real).round(2) if has_real_cost else None,
        "gross_amount": tx.gross_amount,
        "retailer_discount_amount": tx.retailer_discount_amount,
        "retail_disc": tx.retail_disc,
        "coupon_match_disc": tx.coupon_match_disc,
        "coupon_disc": tx.coupon_disc,
        "estimated_max_unit_cost": tx.estimated_max_unit_cost,
        "estimated_max_line_cost": tx.estimated_max_line_cost,
        "estimated_min_gross_profit": tx.estimated_min_gross_profit,
    })
    t["fact_sales_items"] = items

    tx["covered_net"] = np.where(tx.estimated_max_unit_cost.notna(), tx.net_sales, 0.0)
    if has_real_cost:
        tx["_real_cost"] = (tx.quantity * real).round(2)
        tx["_real_gp"] = (tx.net_sales - tx.quantity * real).round(2)
    g = tx.groupby("_tx_sort")
    multi = int((g.customer_key.nunique() > 1).sum())
    if multi:
        notes["transactions_with_several_customers"] = f"{multi:,} (the first customer is used)"
    s = pd.DataFrame({
        "transaction_id": g.transaction_id.first().values,
        "transaction_date": g.transaction_date.min().dt.date.values,
        "transaction_timestamp": g.transaction_timestamp.min().values,
        "customer_id": g.customer_key.first().values,
        "location_id": g.store_key.first().astype("Int64").values,
        "total_gross_amount": g.gross_amount.sum().round(2).values,
        "total_discount": g.retailer_discount_amount.sum().round(2).values,
        "total_net_amount": g.net_sales.sum().round(2).values,
        "total_cost": g["_real_cost"].sum().round(2).values if has_real_cost else None,
        "total_gross_profit": g["_real_gp"].sum().round(2).values if has_real_cost else None,
        "payment_status": None,
        "manufacturer_coupon_total": g.coupon_disc.sum().round(2).values,
        "estimate_covered_net_sales": g.covered_net.sum().round(2).values,
        "estimated_max_total_cost": g.estimated_max_line_cost.sum().round(2).values,
        "estimated_min_gross_profit": g.estimated_min_gross_profit.sum().round(2).values,
    })
    none_covered = s.estimate_covered_net_sales == 0
    s.loc[none_covered, ["estimated_max_total_cost", "estimated_min_gross_profit"]] = np.nan
    s["cost_coverage_pct"] = (s.estimate_covered_net_sales / s.total_net_amount * 100).round(2)
    t["fact_sales"] = s.sort_values(["transaction_date", "transaction_id"]).reset_index(drop=True)

    for name, cols in [("fact_purchases", ["purchase_id", "purchase_date", "supplier_id", "product_id", "quantity",
                                           "purchase_cost", "order_date", "expected_delivery_date",
                                           "actual_delivery_date", "lead_time_days"]),
                       ("fact_inventory", ["inventory_snapshot_id", "snapshot_date", "product_id", "inventory_qty",
                                           "inventory_value", "days_since_last_sale"]),
                       ("fact_expenses", ["expense_id", "expense_date", "expense_category", "amount", "location_id"])]:
        t[name] = pd.DataFrame(columns=cols)
    return t, notes


PROMO_COLS = ["product_id", "week_start", "display_stores", "mailer_stores"]


def build_promotions(mapping, products):
    """fact_promotions_weekly from the mapping's optional [promotions] section: for each product and Monday week,
    how many stores had it on display and how many in the weekly mailer. Source rows are product x store x week;
    products are matched to the warehouse by their original code (sku). Returns (table, report note);
    the table is empty when the dataset has no promotions."""
    spec = mapping.get("promotions")
    if not spec:
        return pd.DataFrame(columns=PROMO_COLS), {"provided": False}
    raw = gate.read_file(spec["file"])
    pid = gate.field_spec(spec["product_id"])
    code = raw[pid["column"]]
    code = (gate.numeric_id(code) if pid.get("parse") == "numeric_id" else code).astype("string").str.strip()
    week = spec["week"]
    if isinstance(week, dict) and "week_1_starts" in week:     # weeks numbered 1, 2, ... from a given Monday
        first = pd.Timestamp(week["week_1_starts"])
        week_start = first + pd.to_timedelta((pd.to_numeric(raw[week["column"]]) - 1) * 7, unit="D")
    else:                                                       # a date column: its Monday
        d = pd.to_datetime(raw[week if isinstance(week, str) else week["column"]], errors="coerce").dt.normalize()
        week_start = d - pd.to_timedelta(d.dt.dayofweek, unit="D")
    df = pd.DataFrame({"product_id": code.map(products.set_index(products.sku.astype(str)).product_id),
                       "week_start": week_start.values,
                       "display_stores": raw.eval(spec["on_display"], engine="python").fillna(False).astype(int).values,
                       "mailer_stores": raw.eval(spec["in_mailer"], engine="python").fillna(False).astype(int).values})
    unmatched = int(df.product_id.isna().sum())
    weekly = (df.dropna(subset=["product_id", "week_start"])
              .groupby(["product_id", "week_start"], as_index=False)[["display_stores", "mailer_stores"]].sum())
    weekly = weekly[(weekly.display_stores + weekly.mailer_stores) > 0]
    weekly["product_id"] = weekly.product_id.astype(int)
    weekly["week_start"] = pd.to_datetime(weekly.week_start).dt.date
    note = {"provided": True, "file": spec["file"], "source_rows": len(raw), "rows_unmatched_product": unmatched,
            "product_weeks": len(weekly), "products": int(weekly.product_id.nunique()),
            "weeks": int(weekly.week_start.nunique())}
    return weekly[PROMO_COLS].reset_index(drop=True), note


def validate(t, has_real_cost):
    """The original build's sync checks, with real cost allowed when the dataset has it."""
    s, i, p = t["fact_sales"], t["fact_sales_items"], t["dim_product"]
    c, loc, sup, d = t["dim_customer"], t["dim_location"], t["dim_supplier"], t["dim_date"]
    TOL = 0.011
    agg = i.groupby("transaction_id").agg(
        gross=("gross_amount", "sum"), disc=("retailer_discount_amount", "sum"), net=("net_sales", "sum"),
        est_cost=("estimated_max_line_cost", "sum"), est_gp=("estimated_min_gross_profit", "sum"))
    m = s.set_index("transaction_id").join(agg)
    est = i.estimated_max_unit_cost.notna()
    checks = {
        "line: gross - discount != net": (abs(i.gross_amount - i.retailer_discount_amount - i.net_sales) > TOL).sum(),
        "line: gross != quantity x unit_price": (abs(i.quantity * i.unit_price - i.gross_amount)
                                                 > 0.005 + 0.00005 * i.quantity).sum(),
        "line: quantity <= 0": (i.quantity <= 0).sum(),
        "line: unit_price <= 0": (i.unit_price <= 0).sum(),
        "line: discount_pct outside 0-100": ((i.discount_pct < 0) | (i.discount_pct > 100)).sum(),
        "line: est cost != quantity x est unit cost":
            (abs(i.quantity * i.estimated_max_unit_cost - i.estimated_max_line_cost)[est] > 0.006).sum(),
        "line: net - est cost != est min profit":
            (abs(i.net_sales - i.estimated_max_line_cost - i.estimated_min_gross_profit)[est] > TOL).sum(),
        "line: estimate columns half-filled":
            ((i.estimated_max_line_cost.notna() != i.estimated_min_gross_profit.notna())
             | (est != i.estimated_max_line_cost.notna())).sum(),
        "invoice: gross != sum of lines": (abs(m.total_gross_amount - m.gross) > 0.02).sum(),
        "invoice: discount != sum of lines": (abs(m.total_discount - m.disc) > 0.02).sum(),
        "invoice: net != sum of lines": (abs(m.total_net_amount - m.net) > 0.02).sum(),
        "invoice: gross - discount != net":
            (abs(s.total_gross_amount - s.total_discount - s.total_net_amount) > 0.02).sum(),
        "invoice: est cost != sum of lines": (abs(m.estimated_max_total_cost.fillna(0) - m.est_cost) > 0.02).sum(),
        "invoice: covered net - est cost != est min profit":
            (abs(s.estimate_covered_net_sales - s.estimated_max_total_cost.fillna(0)
                 - s.estimated_min_gross_profit.fillna(0)) > 0.02).sum(),
        "invoice: covered net > total net": (s.estimate_covered_net_sales > s.total_net_amount + 0.01).sum(),
        "product: estimate below zero": (p.estimated_max_unit_cost <= 0).sum(),
        "product: list price <= 0": (p.list_price <= 0).sum(),
        "orphan: line -> product": (~i.product_id.isin(p.product_id)).sum(),
        "orphan: line -> invoice": (~i.transaction_id.isin(s.transaction_id)).sum(),
        "orphan: invoice -> customer": (~s.customer_id.isin(c.customer_id)).sum(),
        "orphan: invoice -> store": (s.location_id.notna() & ~s.location_id.isin(loc.location_id)).sum(),
        "orphan: invoice -> date": (~pd.Series(s.transaction_date).isin(set(d.date_key))).sum(),
        "orphan: product -> supplier": (~p.primary_supplier_id.dropna().isin(sup.supplier_id)).sum(),
        "duplicate ids": int(s.transaction_id.duplicated().sum() + p.product_id.duplicated().sum()
                             + c.customer_id.duplicated().sum() + i.sales_item_id.duplicated().sum()
                             + p.sku.duplicated().sum() + c.customer_code.duplicated().sum()),
    }
    if has_real_cost:
        checks["line: net - real cost != real profit"] = (
            abs(i.net_sales - i.quantity * i.unit_cost - i.gross_profit) > TOL).sum()
        rc = i.groupby("transaction_id").gross_profit.sum()
        checks["invoice: real profit != sum of lines"] = (abs(s.set_index("transaction_id").total_gross_profit
                                                              - rc) > 0.02).sum()
    else:
        checks["real-cost columns not empty"] = sum(int(pd.Series(x).notna().sum()) for x in
                                                    (p.standard_cost, i.unit_cost, i.gross_profit,
                                                     s.total_cost, s.total_gross_profit))
    for (table, col), n in VARCHAR.items():
        checks[f"length: {table}.{col} > {n}"] = int((t[table][col].dropna().astype(str).str.len() > n).sum())
    pr = t.get("fact_promotions_weekly")
    if pr is not None and len(pr):
        checks["promotions: duplicate product-week"] = int(pr.duplicated(["product_id", "week_start"]).sum())
        checks["orphan: promotion -> product"] = int((~pr.product_id.isin(p.product_id)).sum())
        checks["promotions: negative or empty store counts"] = int(
            ((pr.display_stores < 0) | (pr.mailer_stores < 0) | (pr.display_stores + pr.mailer_stores <= 0)).sum())
    failed = {k: int(v) for k, v in checks.items() if v}
    print(f"  {len(checks) - len(failed)} of {len(checks)} sync checks passed")
    if failed:
        for k, v in failed.items():
            print(f"  FAIL {k}: {v:,} rows")
        sys.exit("Sync validation failed — nothing was loaded.")
    return len(checks)


def compare_with_warehouse(t):
    """Diff the built tables against the warehouse now in PostgreSQL (row order ignored)."""
    keys = {"dim_date": ["date_key"], "dim_location": ["location_id"], "dim_supplier": ["supplier_id"],
            "dim_product": ["product_id"], "dim_customer": ["customer_id"], "fact_sales": ["transaction_id"],
            "fact_sales_items": ["sales_item_id"], "fact_promotions_weekly": ["product_id", "week_start"]}
    all_same = True
    for name in WAREHOUSE_TABLES:
        new = t[name]
        old = read_table(name) if table_exists(name) else new.iloc[0:0]   # a table added after the last load
        if name in keys and len(new) == len(old) == 0:
            print(f"  {name:<18} identical (both empty)")
            continue
        if name not in keys:
            same = len(new) == len(old) == 0
            print(f"  {name:<18} {'identical' if same else 'DIFFERENT'} ({len(new)} vs {len(old)} rows)")
            all_same &= same
            continue
        diffs = []
        if set(new.columns) != set(old.columns):
            diffs.append(f"columns differ: {sorted(set(new.columns) ^ set(old.columns))}")
        if len(new) != len(old):
            diffs.append(f"rows {len(new):,} vs {len(old):,}")
        if not diffs:
            a = new.sort_values(keys[name]).reset_index(drop=True)
            b = old.sort_values(keys[name]).reset_index(drop=True)
            for col in new.columns:
                x, y = a[col], b[col]
                if col in ("transaction_timestamp", "date_key", "onboarding_date", "transaction_date", "week_start"):
                    # compare as instants: to_numeric would read different time units (s vs ns)
                    bad = pd.to_datetime(x).astype("datetime64[ns]") != pd.to_datetime(y).astype("datetime64[ns]")
                    if bad.any():
                        diffs.append(f"{col}: {int(bad.sum()):,} values differ")
                    continue
                xn, yn = pd.to_numeric(x, errors="coerce"), pd.to_numeric(y, errors="coerce")
                if x.notna().sum() and xn.notna().sum() == x.notna().sum() and yn.notna().sum() == y.notna().sum():
                    bad = ~(np.isclose(xn.astype(float), yn.astype(float), rtol=0, atol=1e-6)
                            | (xn.isna() & yn.isna()))
                else:
                    norm = lambda v: v.map(lambda e: "" if pd.isna(e) else str(e))  # noqa: E731
                    xs, ys = norm(x), norm(y)
                    if col in ("transaction_timestamp", "date_key", "onboarding_date", "transaction_date"):
                        xs, ys = norm(pd.to_datetime(x).astype("datetime64[ns]")), norm(pd.to_datetime(y).astype("datetime64[ns]"))
                    bad = xs != ys
                if bad.any():
                    diffs.append(f"{col}: {int(bad.sum()):,} values differ")
        print(f"  {name:<18} {'identical' if not diffs else 'DIFFERENT: ' + '; '.join(diffs)} ({len(new):,} rows)")
        all_same &= not diffs
    return all_same


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mapping")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="build and validate, load nothing")
    mode.add_argument("--compare", action="store_true", help="diff the built tables against the current warehouse")
    ap.add_argument("--reset", action="store_true", help="replace an existing warehouse")
    a = ap.parse_args()

    contract = tomllib.loads(gate.CONTRACT.read_text(encoding="utf-8"))
    settings = gate.pipeline_settings()
    if not (a.dry_run or a.compare):
        ensure_database()
        if table_exists("fact_sales") and not a.reset:
            print("The warehouse already holds data. Nothing changed. Re-run with --reset to replace it.")
            return

    print("Step 1: readiness gate")
    report, data = gate.run(a.mapping, contract, settings, keep_data=True)
    if report["verdict"] != "CAN LOAD":
        sys.exit("REFUSED by the readiness gate — nothing was loaded.")
    valid, fields, mapping = data["valid"], data["fields"], data["mapping"]
    has_real_cost = fields.get("unit_cost", {}).get("status") == "mapped"

    print("Step 2: preparing lines")
    tx = prepare_lines(valid, fields, mapping)
    print("Step 3: building star-schema tables")
    tables, notes = build_tables(tx, mapping, has_real_cost)
    for k, v in notes.items():
        print(f"  note — {k}: {v}")
    tables["fact_promotions_weekly"], promo_note = build_promotions(mapping, tables["dim_product"])
    print("  promotions: " + (f"{promo_note['product_weeks']:,} product-weeks ({promo_note['products']:,} products, "
                              f"{promo_note['weeks']} weeks) from {promo_note['source_rows']:,} source rows"
                              if promo_note["provided"] else "none in this dataset"))
    print("Step 4: sync checks")
    n_checks = validate(tables, has_real_cost)
    for name in WAREHOUSE_TABLES:
        print(f"  {name}: {len(tables[name]):,} rows")

    if a.compare:
        print("\nStep 5: comparing with the warehouse now in PostgreSQL")
        same = compare_with_warehouse(tables)
        print("\nRESULT: " + ("IDENTICAL to the current warehouse" if same else "DIFFERENT from the current warehouse"))
        sys.exit(0 if same else 1)
    if a.dry_run:
        print("\nDRY RUN: every table built and validated; nothing was loaded.")
        return

    print("Step 5: loading PostgreSQL (all or nothing)")
    build.load_warehouse(tables)
    REPORT.write_text(json.dumps({
        "loaded_at": datetime.now().isoformat(timespec="seconds"), "dataset": report["dataset"],
        "mapping": report["mapping"], "real_cost": has_real_cost, "sync_checks_passed": n_checks,
        "fields": {f: r["status"] for f, r in fields.items()}, "placeholders": notes, "promotions": promo_note,
        "modules": {m: {"status": r["status"], "reasons": r["reasons"]} for m, r in report["modules"].items()},
        "rows": {n: len(tables[n]) for n in WAREHOUSE_TABLES},
    }, indent=2, default=str), encoding="utf-8")
    print(f"\nDone. Loaded '{report['dataset']}'. Details: {REPORT.relative_to(ROOT)}")
    print("Next: python run_full_pipeline.py")


if __name__ == "__main__":
    main()
