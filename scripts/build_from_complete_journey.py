"""
Business Agent — Warehouse Builder (The Complete Journey)

Builds the business_agent star-schema warehouse in PostgreSQL from ONE real source:
dunnhumby / 84.51° "The Complete Journey" — 2,467 real households shopping at
a US grocery retailer, 2017-01-01 to 2018-01-01 (2,451 loaded: 16 first seen
in the final 60 days are dropped, see SCORING_LABEL_WINDOW_DAYS). Replaces the old
build_from_real_data.py (UCI Online Retail + Superstore sampling), which is
kept only so the old warehouse can be rebuilt if ever needed.

Rules this script follows
  * One source only. Nothing is simulated or sampled from another dataset.
  * Every value is REAL (copied from the source), DERIVED (calculated exactly
    from real values), ESTIMATE (the labeled minimum-cost columns, below) or
    EMPTY (the source has no such field; left NULL, never a placeholder).
  * The source has no cost. Real-cost columns (standard_cost, unit_cost,
    gross_profit, total_cost, total_gross_profit) stay NULL, reserved for
    real cost data. A clearly labeled estimate goes in separate columns:
        estimated_max_unit_cost    = 5th-percentile net unit price the product
                                     sold at (products with >= 10 sales only).
                                     Assumes the retailer rarely sells below
                                     cost, so real cost is at or below this.
        estimated_min_gross_profit = net_sales - quantity x estimated_max_unit_cost
                                     i.e. "profit was AT LEAST this much".
  * Before anything is written, 24 sync checks run on every row (line totals,
    invoice totals, estimate identities, keys). If any fails, nothing loads.
    The schema's CHECK constraints then enforce the same rules inside
    PostgreSQL.

Price and discount (source convention): sales_value is what the retailer
receives, already net of the loyalty-card discount (retail_disc) and the
retailer's coupon match (coupon_match_disc). Manufacturer coupons
(coupon_disc) are reimbursed to the retailer. Discounts are positive amounts.
    gross_amount             = sales_value + retail_disc + coupon_match_disc
    retailer_discount_amount = retail_disc + coupon_match_disc
    unit_price               = gross_amount / quantity        (shelf price)
    discount_pct             = retailer_discount_amount / gross_amount x 100
    net_sales                = sales_value

Raw files: data/real_sources/complete_journey/ (transactions.rds,
products.rda, demographics.rda). Downloaded automatically if missing.
Needs: pip install pyreadr

    python build_from_complete_journey.py            # first-time load
    python build_from_complete_journey.py --reset    # wipe the warehouse and rebuild
"""

import argparse
import io
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import WAREHOUSE_SCHEMA, WAREHOUSE_TABLES, ensure_database, get_engine, table_exists  # noqa: E402
from settings import SETTINGS  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "real_sources" / "complete_journey"
SCHEMA_SQL = PROJECT_ROOT / "sql" / "schema.sql"
SOURCE_URL = "https://raw.githubusercontent.com/bradleyboehmke/completejourney/master/data/{}"
SOURCE_FILES = ["transactions.rds", "products.rda", "demographics.rda"]

# Non-merchandise lines, excluded the same way the UCI build excluded POST / M:
# FUEL quantities are pump/odometer units (median 10,004 per line), COUPON is a
# coupon line, the rest are store services / supplies, not products.
EXCLUDE_DEPARTMENTS = {"FUEL", "COUPON", "POSTAL CENTER", "CNTRL/STORE SUP", "PROD-WHS SALES"}
EXCLUDE_PRODUCT_CATEGORIES = {"COUPON/MISC ITEMS"}

# Customer scoring builds features up to (last sale date - this many days) and
# labels churn in the days after. Households whose first purchase falls inside
# that final window have no history to score, so they are dropped here (all of
# their lines) to keep one customer population across the warehouse, the
# validation report and the models. Read from config/pipeline_settings.toml,
# the same value the churn model uses.
SCORING_LABEL_WINDOW_DAYS = SETTINGS["customer_scoring"]["label_window_days"]

COST_ESTIMATE_PERCENTILE = SETTINGS["cost_estimate"]["percentile"]
COST_ESTIMATE_MIN_LINES = SETTINGS["cost_estimate"]["min_lines"]


# ---------------------------------------------------------------------
# 0. Raw files
# ---------------------------------------------------------------------

def ensure_raw_files():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for name in SOURCE_FILES:
        dest = RAW_DIR / name
        if dest.exists() and dest.stat().st_size > 0:
            continue
        print(f"  downloading {name} ...")
        urllib.request.urlretrieve(SOURCE_URL.format(name), dest)


def load_raw():
    try:
        import pyreadr
    except ImportError:
        sys.exit("pyreadr is required to read the source files: pip install pyreadr")

    def read(name):
        return next(iter(pyreadr.read_r(str(RAW_DIR / name)).values()))

    tx, products, demographics = (read(n) for n in SOURCE_FILES)
    for df in (tx, products, demographics):
        for col in df.columns:
            if str(df[col].dtype) == "category":
                df[col] = df[col].astype(str).replace({"nan": np.nan})

    # IDs are stored as R character strings, and R writes round numbers in
    # scientific notation (product 900000 is stored as "9e+05"). Parse them
    # numerically in every table so the same ID always matches.
    def to_id(s):
        return pd.to_numeric(s, errors="coerce").round().astype("Int64")

    for col in ["household_id", "store_id", "basket_id", "product_id"]:
        tx[col] = to_id(tx[col])
    products["product_id"] = to_id(products.product_id)
    products["manufacturer_id"] = to_id(products.manufacturer_id)
    demographics["household_id"] = to_id(demographics.household_id)
    return tx, products, demographics


# ---------------------------------------------------------------------
# 1. Clean lines + price/discount + cost estimate
# ---------------------------------------------------------------------

def clean_lines(tx, products):
    n0 = len(tx)
    tx = tx[(tx.quantity > 0) & (tx.sales_value > 0)].copy()
    n_nonpositive = n0 - len(tx)
    tx = tx.merge(products[["product_id", "department", "product_category"]], on="product_id", how="inner")
    n_unmatched = n0 - n_nonpositive - len(tx)
    nonmerch = tx.department.isin(EXCLUDE_DEPARTMENTS) | tx.product_category.isin(EXCLUDE_PRODUCT_CATEGORIES)
    tx = tx[~nonmerch].drop(columns=["department", "product_category"])

    for col in ["sales_value", "retail_disc", "coupon_disc", "coupon_match_disc"]:
        tx[col] = tx[col].round(2)
    tx["gross_amount"] = (tx.sales_value + tx.retail_disc + tx.coupon_match_disc).round(2)
    tx["retailer_discount_amount"] = (tx.retail_disc + tx.coupon_match_disc).round(2)
    tx["unit_price"] = tx.gross_amount / tx.quantity
    tx["discount_pct"] = tx.retailer_discount_amount / tx.gross_amount * 100
    tx["transaction_date"] = tx.transaction_timestamp.dt.normalize()
    for col in ["household_id", "store_id", "product_id", "basket_id"]:
        tx[col] = tx[col].astype(np.int64)

    print(f"  source lines: {n0:,} | removed: {n_nonpositive:,} zero/negative, "
          f"{n_unmatched:,} unknown product, {int(nonmerch.sum()):,} non-merchandise | kept: {len(tx):,}")
    return tx


def drop_unscoreable_households(tx):
    """Drop households first seen after the customer-scoring cutoff (see SCORING_LABEL_WINDOW_DAYS)."""
    cutoff = tx.transaction_date.max() - pd.Timedelta(days=SCORING_LABEL_WINDOW_DAYS)
    first_seen = tx.groupby("household_id").transaction_date.min()
    late = first_seen.index[first_seen > cutoff]
    dropped = tx.household_id.isin(late)
    print(f"  dropped {len(late)} households first seen after the scoring cutoff {cutoff.date()} "
          f"({int(dropped.sum()):,} lines, {tx.sales_value[dropped].sum():,.2f} net sales) | "
          f"households kept: {first_seen.size - len(late):,}")
    return tx[~dropped].copy()


def add_cost_estimate(tx):
    tx = tx.copy()
    net_unit = tx.sales_value / tx.quantity
    g = net_unit.groupby(tx.product_id)
    prod = pd.DataFrame({
        "cost_estimate_lines": g.size(),
        "ceiling": g.quantile(COST_ESTIMATE_PERCENTILE),
        "median_net_unit_price": g.median(),
    })
    prod["estimated_max_unit_cost"] = prod.ceiling.where(
        prod.cost_estimate_lines >= COST_ESTIMATE_MIN_LINES).round(4)
    prod["estimated_min_margin_pct"] = (
        (prod.median_net_unit_price - prod.estimated_max_unit_cost) / prod.median_net_unit_price * 100).round(2)
    prod = prod[["cost_estimate_lines", "estimated_max_unit_cost", "estimated_min_margin_pct"]]

    tx = tx.merge(prod[["estimated_max_unit_cost"]], left_on="product_id", right_index=True, how="left")
    tx["estimated_max_line_cost"] = (tx.quantity * tx.estimated_max_unit_cost).round(2)
    tx["estimated_min_gross_profit"] = (tx.sales_value - tx.estimated_max_line_cost).round(2)
    covered = tx.estimated_max_unit_cost.notna()
    print(f"  cost estimate: {prod.estimated_max_unit_cost.notna().sum():,} of {len(prod):,} products | "
          f"{covered.mean() * 100:.1f}% of lines | "
          f"{tx.sales_value[covered].sum() / tx.sales_value.sum() * 100:.1f}% of revenue")
    return tx, prod


# ---------------------------------------------------------------------
# 2. Star-schema tables
# ---------------------------------------------------------------------

def spend_tier(values):
    """Quantile tier of real net spend (same cut points as the old segment rule)."""
    q90, q60, q20 = values.quantile([0.90, 0.60, 0.20])
    return np.select([values >= q90, values >= q60, values >= q20],
                     ["High Value", "Upper Mid", "Lower Mid"], default="Low Value")


def build_tables(tx, products, demographics, cost_est):
    t = {}

    dates = pd.date_range(tx.transaction_date.min(), tx.transaction_date.max(), freq="D")
    d = pd.DataFrame({"date_key": dates})
    d["year"] = d.date_key.dt.year
    d["quarter"] = d.date_key.dt.quarter
    d["month"] = d.date_key.dt.month
    d["month_name"] = d.date_key.dt.month_name()
    d["week_of_year"] = d.date_key.dt.isocalendar().week.astype(int)
    d["day_of_week"] = d.date_key.dt.dayofweek
    d["day_name"] = d.date_key.dt.day_name()
    d["is_weekend"] = d.day_of_week.isin([5, 6])
    d["date_key"] = d.date_key.dt.date
    t["dim_date"] = d

    stores = sorted(tx.store_id.unique())
    t["dim_location"] = pd.DataFrame({
        "location_id": stores, "store_code": [f"STORE-{s}" for s in stores],
        "emirate": None, "city": None, "region_type": None,
    })

    used = products[products.product_id.isin(tx.product_id.unique())].copy()
    used["product_id"] = used.product_id.astype(np.int64)
    mfr = sorted(used.manufacturer_id.dropna().astype(np.int64).unique())
    t["dim_supplier"] = pd.DataFrame({
        "supplier_id": mfr, "supplier_code": [f"MFR-{m}" for m in mfr],
        "supplier_name": None, "country": None, "default_lead_time_days": None,
        "payment_terms_days": None, "is_active": None,
    })

    median_shelf = tx.groupby("product_id").unit_price.median()
    p = pd.DataFrame({
        "product_id": used.product_id,
        "sku": used.product_id.astype(str),
        "product_name": used.product_type,       # closest real descriptor; no item name in source
        "category": used.department,
        "sub_category": used.product_category,
        "brand": used.brand,
        "unit_of_measure": used.package_size,
        "primary_supplier_id": used.manufacturer_id,
        "standard_cost": None,                   # reserved for real cost
        "list_price": used.product_id.map(median_shelf).round(4),
        "min_order_qty": None,
        "is_active": None,
    }).merge(cost_est, left_on="product_id", right_index=True, how="left")
    t["dim_product"] = p.sort_values("product_id").reset_index(drop=True)

    g = tx.groupby("household_id")
    c = pd.DataFrame({
        "customer_id": g.size().index,
        "onboarding_date": g.transaction_date.min().dt.date.values,   # first purchase seen in the data
        "location_id": g.store_id.agg(lambda s: s.mode().iloc[0]).values,
        "annual_net_spend": g.sales_value.sum().round(2).values,
    })
    c["customer_code"] = "HH-" + c.customer_id.astype(str)
    c["customer_name"] = None
    c["customer_segment"] = spend_tier(c.annual_net_spend)
    c["credit_terms_days"] = None
    c["is_active"] = None
    c["sales_rep"] = None
    demo = demographics.rename(columns={"household_id": "customer_id"})
    demo["customer_id"] = demo.customer_id.astype(np.int64)
    c = c.merge(demo, on="customer_id", how="left")
    t["dim_customer"] = c[["customer_id", "customer_code", "customer_name", "customer_segment", "location_id",
                           "onboarding_date", "credit_terms_days", "is_active", "sales_rep", "annual_net_spend",
                           "age", "income", "home_ownership", "marital_status", "household_size",
                           "household_comp", "kids_count"]].sort_values("customer_id").reset_index(drop=True)

    tx = tx.sort_values(["transaction_timestamp", "basket_id", "product_id"]).reset_index(drop=True)
    items = pd.DataFrame({
        "sales_item_id": np.arange(1, len(tx) + 1),
        "transaction_id": tx.basket_id.astype(str),
        "product_id": tx.product_id,
        "quantity": tx.quantity,
        "unit_price": tx.unit_price.round(4),
        "discount_pct": tx.discount_pct.round(2),
        "net_sales": tx.sales_value,
        "unit_cost": None,                       # reserved for real cost
        "gross_profit": None,                    # reserved for real profit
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

    tx["covered_net"] = np.where(tx.estimated_max_unit_cost.notna(), tx.sales_value, 0.0)
    g = tx.groupby("basket_id")
    s = pd.DataFrame({
        "transaction_id": g.size().index.astype(str),
        "transaction_date": g.transaction_date.min().dt.date.values,
        "transaction_timestamp": g.transaction_timestamp.min().values,
        "customer_id": g.household_id.first().values,
        "location_id": g.store_id.first().values,
        "total_gross_amount": g.gross_amount.sum().round(2).values,
        "total_discount": g.retailer_discount_amount.sum().round(2).values,
        "total_net_amount": g.sales_value.sum().round(2).values,
        "total_cost": None,
        "total_gross_profit": None,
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

    # No source for these: kept as empty tables (no placeholder rows)
    t["fact_purchases"] = pd.DataFrame(columns=[
        "purchase_id", "purchase_date", "supplier_id", "product_id", "quantity", "purchase_cost",
        "order_date", "expected_delivery_date", "actual_delivery_date", "lead_time_days"])
    t["fact_inventory"] = pd.DataFrame(columns=[
        "inventory_snapshot_id", "snapshot_date", "product_id", "inventory_qty", "inventory_value",
        "days_since_last_sale"])
    t["fact_expenses"] = pd.DataFrame(columns=[
        "expense_id", "expense_date", "expense_category", "amount", "location_id"])
    return t


# ---------------------------------------------------------------------
# 3. Sync validation — nothing is loaded if any value is out of sync
# ---------------------------------------------------------------------

def validate(t):
    s, i, p = t["fact_sales"], t["fact_sales_items"], t["dim_product"]
    c, loc, sup, d = t["dim_customer"], t["dim_location"], t["dim_supplier"], t["dim_date"]
    TOL = 0.011
    agg = i.groupby("transaction_id").agg(
        gross=("gross_amount", "sum"), disc=("retailer_discount_amount", "sum"), net=("net_sales", "sum"),
        est_cost=("estimated_max_line_cost", "sum"), est_gp=("estimated_min_gross_profit", "sum"))
    m = s.set_index("transaction_id").join(agg)
    est = i.estimated_max_unit_cost.notna()
    real_cost_filled = sum(int(pd.Series(x).notna().sum()) for x in
                           (p.standard_cost, i.unit_cost, i.gross_profit, s.total_cost, s.total_gross_profit))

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
        "real-cost columns not empty": real_cost_filled,
        "product: estimate below zero": (p.estimated_max_unit_cost <= 0).sum(),
        "orphan: line -> product": (~i.product_id.isin(p.product_id)).sum(),
        "orphan: line -> invoice": (~i.transaction_id.isin(s.transaction_id)).sum(),
        "orphan: invoice -> customer": (~s.customer_id.isin(c.customer_id)).sum(),
        "orphan: invoice -> store": (~s.location_id.isin(loc.location_id)).sum(),
        "orphan: invoice -> date": (~pd.Series(s.transaction_date).isin(set(d.date_key))).sum(),
        "orphan: product -> supplier": (~p.primary_supplier_id.dropna().isin(sup.supplier_id)).sum(),
        "duplicate ids": int(s.transaction_id.duplicated().sum() + p.product_id.duplicated().sum()
                             + c.customer_id.duplicated().sum() + i.sales_item_id.duplicated().sum()),
    }
    failed = {k: int(v) for k, v in checks.items() if v}
    print(f"  {len(checks) - len(failed)} of {len(checks)} sync checks passed")
    if failed:
        for k, v in failed.items():
            print(f"  FAIL {k}: {v:,} rows")
        sys.exit("Sync validation failed — nothing was loaded.")


# ---------------------------------------------------------------------
# 4. Load (PostgreSQL COPY — fast enough for 1.4M lines on a laptop)
# ---------------------------------------------------------------------

def copy_table(conn, name, df):
    if df.empty:
        return
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    cols = ", ".join(f'"{c}"' for c in df.columns)
    with conn.connection.cursor() as cur:
        cur.copy_expert(
            f"COPY {WAREHOUSE_SCHEMA}.{name} ({cols}) FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)


def load_warehouse(tables):
    engine = get_engine()
    with engine.begin() as conn:
        conn.exec_driver_sql(SCHEMA_SQL.read_text(encoding="utf-8"))
        for name in WAREHOUSE_TABLES:
            if name not in tables:          # an optional table this build does not make (promotions)
                print(f"  {WAREHOUSE_SCHEMA}.{name}: not built here (left empty)")
                continue
            copy_table(conn, name, tables[name])
            print(f"  {WAREHOUSE_SCHEMA}.{name}: {len(tables[name]):,} rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true",
                        help="drop and rebuild the warehouse even if it already holds data")
    args = parser.parse_args()

    ensure_database()
    if table_exists("fact_sales") and not args.reset:
        print(f"The {WAREHOUSE_SCHEMA} warehouse already exists and holds data. Nothing changed.")
        print("Re-run with --reset to wipe it and rebuild from the raw source files.")
        return

    print("Reading The Complete Journey source files...")
    ensure_raw_files()
    tx, products, demographics = load_raw()

    print("Cleaning lines and calculating price, discount and the minimum-cost estimate...")
    tx = clean_lines(tx, products)
    tx = drop_unscoreable_households(tx)
    tx, cost_est = add_cost_estimate(tx)

    print("Building star-schema tables...")
    tables = build_tables(tx, products, demographics, cost_est)

    print("Checking that every value is in sync...")
    validate(tables)

    print(f"Loading into PostgreSQL schema '{WAREHOUSE_SCHEMA}' (keys, foreign keys and CHECK rules enforced)...")
    load_warehouse(tables)
    # a report from scripts/load_dataset.py would now describe a different load
    (PROJECT_ROOT / "reports" / "loaded_dataset.json").unlink(missing_ok=True)

    dd = tables["dim_date"].date_key
    print(f"\nDone. Data covers {dd.min()} to {dd.max()}.")
    print("Next: python run_full_pipeline.py")


if __name__ == "__main__":
    main()
