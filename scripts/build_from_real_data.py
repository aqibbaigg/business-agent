"""
Business Agent — REAL Data Builder
Builds the star-schema data warehouse from real, public transactional
data (replaces the old generate_synthetic_data.py generator).

Data provenance (be honest about what's real vs. derived):

  1) UCI Online Retail Dataset (REAL) — ~530K genuine invoice line items
     from a UK-based online gift wholesaler/retailer, Dec 2010-Dec 2011.
     Source: UCI Machine Learning Repository (standard, widely-cited
     dataset). This supplies: real customers, real products (descriptions),
     real invoice dates, real quantities, real unit prices, real countries.

  2) Sample Superstore Dataset (labelled "fictional" by its distributor,
     but an industry-standard, realistic BI/analytics practice dataset).
     This supplies: realistic profit-margin and discount-rate DISTRIBUTIONS
     by product category, which the UCI dataset does not contain (it has
     no cost/margin data at all). We sample from Superstore's real
     empirical Sales/Discount/Profit numbers — we do not invent numbers
     out of thin air — to derive standard_cost and per-line discount_pct
     for the UCI transactions.

  Fields with NO real source in either dataset (sales_rep, credit_terms,
  payment_status, supplier/purchase/inventory records) are filled with
  flat, clearly-non-fabricated placeholders rather than invented detail,
  and are called out below and in the README.

Output: the business_agent warehouse schema in PostgreSQL (sql/schema.sql),
loaded with primary/foreign keys enforced. This is a one-time seeding step —
the database is the system of record afterwards, so re-running requires
--reset and wipes everything in the warehouse, including rows added since.

    python build_from_real_data.py            # first-time load
    python build_from_real_data.py --reset    # drop and rebuild from raw files
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import WAREHOUSE_SCHEMA, WAREHOUSE_TABLES, ensure_database, get_engine, table_exists

SEED = 42
np.random.seed(SEED)
rng = np.random.default_rng(SEED)

RAW_DIR = "../data/real_sources"
UCI_PATH = f"{RAW_DIR}/uci_online_retail.csv"
SUPERSTORE_PATH = f"{RAW_DIR}/superstore.csv"
SCHEMA_SQL = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"

# SERIAL keys loaded with explicit values: advance their sequences afterwards
# so rows inserted later (by an app or by hand) get the next free id.
SERIAL_KEYS = [
    ("dim_location", "location_id"), ("dim_supplier", "supplier_id"),
    ("dim_product", "product_id"), ("dim_customer", "customer_id"),
    ("fact_expenses", "expense_id"),
]

TOP_N_PRODUCTS = 150   # by revenue — keeps runtime reasonable on a laptop
TOP_N_CUSTOMERS = 500  # by revenue, among transactions on those products

# ---------------------------------------------------------------------
# Category keyword buckets, derived from real UCI product descriptions.
# Mapped onto one of Superstore's 3 real categories purely so we can
# borrow a realistic margin/discount distribution shape for that bucket.
# ---------------------------------------------------------------------
CATEGORY_RULES = [
    ("Christmas & Seasonal", ["CHRISTMAS", "XMAS", "ADVENT", "EASTER", "HALLOWEEN"], "Furniture"),
    ("Candles & Lighting", ["CANDLE", "LANTERN", "LIGHT HOLDER", "NIGHT LIGHT", "LAMP"], "Furniture"),
    ("Bags & Purses", ["BAG", "PURSE", "WALLET", "HOLDALL"], "Office Supplies"),
    ("Kitchen & Dining", ["MUG", "CUP", "PLATE", "BOWL", "KITCHEN", "TEAPOT", "CUTLERY", "JAR", "TIN", "COASTER"], "Furniture"),
    ("Stationery & Cards", ["CARD", "NOTEBOOK", "PENCIL", "PEN ", "STICKER", "PAPER", "NAPKIN", "DOILIE", "DOILY"], "Office Supplies"),
    ("Storage & Boxes", ["BOX", "STORAGE", "BASKET", "TIN "], "Office Supplies"),
    ("Toys & Games", ["TOY", "GAME", "PLAYING CARDS", "PUZZLE", "SKULL"], "Technology"),
    ("Jewelry & Accessories", ["BRACELET", "NECKLACE", "RING", "EARRING", "BEAD"], "Office Supplies"),
    ("Garden & Outdoor", ["GARDEN", "BIRDHOUSE", "BIRD HOUSE", "PLANT", "OUTDOOR"], "Furniture"),
    ("Textiles & Linens", ["APRON", "CUSHION", "THROW", "TOWEL", "DOORMAT", "RIBBON"], "Furniture"),
    ("Home Décor", ["FRAME", "MIRROR", "SIGN", "DECORATION", "ORNAMENT", "HANGING", "DOORSTOP", "CLOCK"], "Furniture"),
]
DEFAULT_CATEGORY = ("General Gifts", "Office Supplies")


def classify_category(desc: str):
    d = str(desc).upper()
    for cat, keywords, super_cat in CATEGORY_RULES:
        if any(k in d for k in keywords):
            return cat, super_cat
    return DEFAULT_CATEGORY


# ---------------------------------------------------------------------
# 1. Load + clean UCI real transactions
# ---------------------------------------------------------------------

def load_uci():
    print("Loading UCI Online Retail (real transactions)...")
    df = pd.read_csv(UCI_PATH, parse_dates=["InvoiceDate"])
    df = df[(df.UnitPrice > 0) & (df.Quantity > 0)].copy()
    df = df.dropna(subset=["CustomerID", "StockCode", "Description"])
    df["CustomerID"] = df["CustomerID"].astype(int)
    # This cleaned re-host of the UCI dataset encodes missing/guest customers
    # as CustomerID == 0 instead of leaving them NaN (verified: ~133K/531K
    # rows, ~25% of the file). Treating that as one real customer would
    # inflate a single pseudo-customer to an unrealistic scale and corrupt
    # segmentation/CLV/churn — drop it, same as we'd drop a true NaN.
    df = df[df.CustomerID != 0]
    # The UCI dataset mixes in a handful of known non-product administrative
    # StockCodes (postage, manual adjustments, bank charges, samples, carriage,
    # marketplace fees) alongside real products. Left in, these can rank high
    # enough by revenue to get selected as "top products" and distort the
    # profit/margin analysis (verified: POST and M both landed in the top 10
    # by revenue on this cut, and M's near-zero real unit price combined with
    # a large per-line discount sample produced a -685% margin outlier that
    # dominated the margin-leakage report despite not being a real product).
    NON_PRODUCT_CODES = {
        "POST", "D", "M", "m", "C2", "DOT", "BANK CHARGES", "CRUK",
        "S", "AMAZONFEE", "PADS", "B", "ADJUST", "ADJUST2",
    }
    df = df[~df.StockCode.isin(NON_PRODUCT_CODES)]
    df["revenue"] = df.Quantity * df.UnitPrice

    prod_rev = df.groupby("StockCode")["revenue"].sum().sort_values(ascending=False)
    top_products = prod_rev.head(TOP_N_PRODUCTS).index
    sub = df[df.StockCode.isin(top_products)]

    cust_rev = sub.groupby("CustomerID")["revenue"].sum().sort_values(ascending=False)
    top_customers = cust_rev.head(TOP_N_CUSTOMERS).index
    final = sub[sub.CustomerID.isin(top_customers)].copy()

    print(f"  Kept top {TOP_N_PRODUCTS} products x top {TOP_N_CUSTOMERS} customers "
          f"(by revenue): {len(final):,} real transaction lines, "
          f"{final.InvoiceNo.nunique():,} real invoices, "
          f"{final.CustomerID.nunique()} real customers, "
          f"{final.StockCode.nunique()} real products.")
    print(f"  Real date range: {final.InvoiceDate.min().date()} to {final.InvoiceDate.max().date()}")
    return final


def load_superstore():
    print("Loading Sample Superstore (real category margin/discount distributions)...")
    df = pd.read_csv(SUPERSTORE_PATH, encoding="latin1")
    # Superstore's Sales and Profit are AFTER discount, so Profit/Sales already has the
    # discount baked in. Cost here is applied to the undiscounted price and a discount is
    # applied separately per sale line, so the margin sampled must be the PRE-discount one:
    #   cost / undiscounted_price = (Sales - Profit) / (Sales / (1 - Discount))
    # Using Profit/Sales instead counted the discount twice and pushed most categories
    # into artificial losses.
    undiscounted = df["Sales"] / (1 - df["Discount"])
    df["margin_before_discount"] = (1 - (df["Sales"] - df["Profit"]) / undiscounted).clip(-0.10, 0.60)
    df["Discount"] = df["Discount"].clip(0, 0.5)
    by_cat = {
        cat: {
            "margin": grp["margin_before_discount"].dropna().values,
            "discount": grp["Discount"].dropna().values,
        }
        for cat, grp in df.groupby("Category")
    }
    return by_cat


# ---------------------------------------------------------------------
# 2. dim_date — real calendar range of the UCI transactions
# ---------------------------------------------------------------------

def build_dim_date(uci):
    start = uci.InvoiceDate.min().normalize()
    end = uci.InvoiceDate.max().normalize()
    dates = pd.date_range(start, end, freq="D")
    out = pd.DataFrame({"date_key": dates})
    out["year"] = out.date_key.dt.year
    out["quarter"] = out.date_key.dt.quarter
    out["month"] = out.date_key.dt.month
    out["month_name"] = out.date_key.dt.month_name()
    out["week_of_year"] = out.date_key.dt.isocalendar().week.astype(int)
    out["day_of_week"] = out.date_key.dt.dayofweek
    out["day_name"] = out.date_key.dt.day_name()
    out["is_weekend"] = out.day_of_week.isin([5, 6])
    out["is_ramadan"] = False       # not applicable — no real signal for this dataset
    out["is_summer_slow"] = out.month.isin([6, 7, 8])  # generic seasonal marker only
    return out


# ---------------------------------------------------------------------
# 3. dim_location — real countries present in the kept transactions
# ---------------------------------------------------------------------

def build_dim_location(uci):
    countries = sorted(uci.Country.unique().tolist())
    rows = []
    for i, c in enumerate(countries, start=1):
        rows.append({
            "location_id": i,
            "emirate": c,       # repurposed: real country of the customer
            "city": c,
            "region_type": "Domestic" if c == "United Kingdom" else "International",
        })
    return pd.DataFrame(rows), {c: i for i, c in enumerate(countries, start=1)}


# ---------------------------------------------------------------------
# 4. dim_supplier — NOT present in either real dataset. Minimal
#    placeholder set kept only for schema completeness; unused by any
#    current ML/BI script (verified: no downstream script reads it).
# ---------------------------------------------------------------------

def build_dim_supplier(n=6):
    rows = []
    for i in range(1, n + 1):
        rows.append({
            "supplier_id": i,
            "supplier_code": f"SUP-{i:03d}",
            "supplier_name": f"Supplier {i} (no real source — placeholder)",
            "country": "Unknown",
            "default_lead_time_days": 14,
            "payment_terms_days": 30,
            "is_active": True,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# 5. dim_product — real StockCode/Description, category derived from
#    real description text, cost derived from Superstore's real margin
#    distribution for the mapped category.
# ---------------------------------------------------------------------

def build_dim_product(uci, superstore_dist, supplier_ids):
    prod = (
        uci.groupby("StockCode")
        .agg(product_name=("Description", "first"), list_price=("UnitPrice", "median"))
        .reset_index()
    )
    prod["list_price"] = prod["list_price"].round(2)
    # Cost is anchored to what a unit actually sells for on average (quantity-weighted),
    # not the median line price: most LINES are small orders at full price, but most UNITS
    # go to bulk buyers at lower tier prices. Anchoring to the median made every bulk sale
    # look sold below cost.
    uci_rev = uci.assign(_amount=uci.Quantity * uci.UnitPrice)
    avg_unit_price = uci_rev.groupby("StockCode")._amount.sum() / uci_rev.groupby("StockCode").Quantity.sum()
    prod["avg_unit_price"] = prod.StockCode.map(avg_unit_price)

    rows = []
    for i, r in enumerate(prod.itertuples(index=False), start=1):
        category, super_cat = classify_category(r.product_name)
        dist = superstore_dist[super_cat]
        margin = float(rng.choice(dist["margin"]))  # pre-discount margin, see load_superstore
        cost = round(max(r.avg_unit_price * (1 - margin), 0.01), 2)
        rows.append({
            "product_id": i,
            "sku": r.StockCode,
            "product_name": r.product_name.strip().title(),
            "category": category,
            "sub_category": category,
            "unit_of_measure": "unit",
            "primary_supplier_id": int(rng.choice(supplier_ids)),
            "standard_cost": cost,
            "list_price": r.list_price,
            "min_order_qty": 1,
            "is_active": True,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# 6. dim_customer — real CustomerID/Country/first-seen date; segment
#    derived from real spend quartiles (data-driven, not fabricated).
# ---------------------------------------------------------------------

def build_dim_customer(uci, location_map):
    agg = uci.groupby("CustomerID").agg(
        onboarding_date=("InvoiceDate", "min"),
        country=("Country", lambda s: s.mode().iloc[0]),
        monetary=("revenue", "sum"),
    ).reset_index()

    q80, q40, q10 = agg.monetary.quantile([0.90, 0.60, 0.20])

    def segment(m):
        if m >= agg.monetary.quantile(0.90):
            return "Key Account"
        elif m >= agg.monetary.quantile(0.60):
            return "Regular Wholesale"
        elif m >= agg.monetary.quantile(0.20):
            return "Small Retailer"
        return "Occasional Buyer"

    teams = ["Team Alpha", "Team Beta", "Team Gamma", "Team Delta"]

    rows = []
    for r in agg.itertuples(index=False):
        rows.append({
            "customer_id": int(r.CustomerID),
            "customer_code": f"CUST-{int(r.CustomerID)}",
            "customer_name": f"Customer #{int(r.CustomerID)}",  # dataset is anonymized — no real names
            "customer_segment": segment(r.monetary),
            "location_id": location_map[r.country],
            "onboarding_date": r.onboarding_date.date(),
            "credit_terms_days": 30,     # no real source — schema default
            "is_active": True,
            "sales_rep": teams[int(r.CustomerID) % len(teams)],  # no real source — generic team label
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# 7. fact_sales / fact_sales_items — real invoices, real quantities,
#    real per-line unit prices; discount_pct sampled from Superstore's
#    real discount distribution (by the product's mapped category).
# ---------------------------------------------------------------------

def build_sales(uci, products_df, customers_df, superstore_dist):
    sku_to_pid = dict(zip(products_df.sku, products_df.product_id))
    cost_map = dict(zip(products_df.product_id, products_df.standard_cost))
    cat_map = dict(zip(products_df.product_id, products_df.category))
    supercat_map = {}
    for cat, _, super_cat in CATEGORY_RULES:
        supercat_map[cat] = super_cat
    supercat_map[DEFAULT_CATEGORY[0]] = DEFAULT_CATEGORY[1]

    cust_loc = dict(zip(customers_df.customer_id, customers_df.location_id))

    item_rows = []
    for r in uci.itertuples(index=False):
        pid = sku_to_pid.get(r.StockCode)
        if pid is None:
            continue
        category = cat_map[pid]
        super_cat = supercat_map.get(category, "Office Supplies")
        discount_pct = float(rng.choice(superstore_dist[super_cat]["discount"]))
        unit_cost = cost_map[pid]

        qty = float(r.Quantity)
        unit_price = round(float(r.UnitPrice), 2)
        net_sales = round(qty * unit_price * (1 - discount_pct), 2)
        cost = round(qty * unit_cost, 2)
        gp = round(net_sales - cost, 2)

        item_rows.append({
            "transaction_id": r.InvoiceNo,
            "product_id": pid,
            "quantity": qty,
            "unit_price": unit_price,
            "discount_pct": round(discount_pct * 100, 2),
            "net_sales": net_sales,
            "unit_cost": unit_cost,
            "gross_profit": gp,
            "_customer_id": r.CustomerID,
            "_date": r.InvoiceDate,
        })

    items = pd.DataFrame(item_rows)

    grp = items.groupby("transaction_id")
    gross = (items.quantity * items.unit_price).groupby(items.transaction_id).sum()
    net = grp["net_sales"].sum()
    cost_total = (items.quantity * items.unit_cost).groupby(items.transaction_id).sum()
    gp_total = grp["gross_profit"].sum()
    first_cust = grp["_customer_id"].first()
    first_date = grp["_date"].first()

    fact_sales = pd.DataFrame({
        "transaction_id": gross.index,
        "transaction_date": first_date.reindex(gross.index).dt.date.values,
        "customer_id": first_cust.reindex(gross.index).values,
        "total_gross_amount": gross.round(2).values,
        "total_discount": (gross - net.reindex(gross.index)).round(2).values,
        "total_net_amount": net.reindex(gross.index).round(2).values,
        "total_cost": cost_total.round(2).values,
        "total_gross_profit": gp_total.reindex(gross.index).round(2).values,
    })
    fact_sales["location_id"] = fact_sales.customer_id.map(cust_loc)
    fact_sales["payment_status"] = "Paid"  # no real source — schema default
    fact_sales = fact_sales[[
        "transaction_id", "transaction_date", "customer_id", "location_id",
        "total_gross_amount", "total_discount", "total_net_amount",
        "total_cost", "total_gross_profit", "payment_status",
    ]]

    items_out = items[["transaction_id", "product_id", "quantity", "unit_price",
                        "discount_pct", "net_sales", "unit_cost", "gross_profit"]]
    return fact_sales, items_out


# ---------------------------------------------------------------------
# 8. fact_inventory — no real inventory feed in either dataset.
#    days_since_last_sale IS derived from real sales dates; inventory_qty
#    is a lightweight heuristic (trailing-4-week demand x cover factor),
#    clearly not a real stock count. Not used by any current ML script —
#    kept only for schema completeness / future Power BI inventory page.
# ---------------------------------------------------------------------

def build_inventory(fact_sales, fact_sales_items, products_df, dates_df):
    sales = fact_sales.merge(
        fact_sales_items[["transaction_id", "product_id", "quantity"]], on="transaction_id"
    )
    sales["transaction_date"] = pd.to_datetime(sales["transaction_date"])

    snapshot_dates = dates_df[dates_df.day_of_week == 0].date_key  # every Monday
    rows = []
    for snap_date in snapshot_dates:
        window_start = snap_date - pd.Timedelta(days=28)
        recent = sales[(sales.transaction_date > window_start) & (sales.transaction_date <= snap_date)]
        recent_demand = recent.groupby("product_id")["quantity"].sum()
        last_sale = sales[sales.transaction_date <= snap_date].groupby("product_id")["transaction_date"].max()

        for _, prod in products_df.iterrows():
            pid = prod.product_id
            weekly_demand = recent_demand.get(pid, 0) / 4.0
            inventory_qty = max(round(weekly_demand * 6), 5)  # ~6 weeks cover, heuristic
            last = last_sale.get(pid)
            days_since = (snap_date - last).days if pd.notna(last) else 999
            rows.append({
                "snapshot_date": snap_date.date(),
                "product_id": pid,
                "inventory_qty": inventory_qty,
                "inventory_value": round(inventory_qty * prod.standard_cost, 2),
                "days_since_last_sale": max(days_since, 0),
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# 9. fact_purchases, fact_expenses — no real source in either dataset.
#    Minimal placeholders for schema completeness only (unused by any
#    current ML/BI script — verified via grep across the codebase).
# ---------------------------------------------------------------------

def build_purchases(products_df, dates_df, n=300):
    rows = []
    dr = (dates_df.date_key.max() - dates_df.date_key.min()).days
    start = dates_df.date_key.min()
    for i in range(1, n + 1):
        prod = products_df.sample(1, random_state=i).iloc[0]
        order_date = (start + pd.Timedelta(days=int(rng.integers(0, max(dr, 1))))).date()
        lead = 14
        rows.append({
            "purchase_id": f"PO-{i:06d}",
            "purchase_date": order_date,
            "supplier_id": int(prod.primary_supplier_id),
            "product_id": int(prod.product_id),
            "quantity": int(rng.choice([50, 100, 200])),
            "purchase_cost": round(prod.standard_cost * 100, 2),
            "order_date": order_date,
            "expected_delivery_date": order_date,
            "actual_delivery_date": order_date,
            "lead_time_days": lead,
        })
    return pd.DataFrame(rows)


def build_expenses(locations_df, dates_df):
    categories = ["Rent", "Salaries", "Logistics", "Marketing", "Admin & Other"]
    months = dates_df[["year", "month"]].drop_duplicates()
    rows = []
    eid = 1
    for _, m in months.iterrows():
        for cat in categories:
            rows.append({
                "expense_id": eid,
                "expense_date": pd.Timestamp(int(m.year), int(m.month), 1).date(),
                "expense_category": cat,
                "amount": 0.0,   # no real source — placeholder, not fabricated variety
                "location_id": int(locations_df.location_id.iloc[0]),
            })
            eid += 1
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------

def load_warehouse(tables):
    engine = get_engine()
    with engine.begin() as conn:
        conn.exec_driver_sql(SCHEMA_SQL.read_text(encoding="utf-8"))
    for name in WAREHOUSE_TABLES:
        if name not in tables:              # an optional table this build does not make (promotions)
            continue
        tables[name].to_sql(name, engine, schema=WAREHOUSE_SCHEMA, if_exists="append",
                            index=False, method="multi", chunksize=5000)
    with engine.begin() as conn:
        for table, col in SERIAL_KEYS:
            conn.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{WAREHOUSE_SCHEMA}.{table}', '{col}'), "
                f"(SELECT MAX({col}) FROM {WAREHOUSE_SCHEMA}.{table}))"
            ))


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

    uci = load_uci()
    superstore_dist = load_superstore()

    print("Building dimension tables from real data...")
    dim_date = build_dim_date(uci)
    dim_location, location_map = build_dim_location(uci)
    dim_supplier = build_dim_supplier()
    dim_product = build_dim_product(uci, superstore_dist, dim_supplier.supplier_id.values)
    dim_customer = build_dim_customer(uci, location_map)

    print("Building fact_sales / fact_sales_items from real invoices...")
    fact_sales, fact_sales_items = build_sales(uci, dim_product, dim_customer, superstore_dist)

    print("Building fact_inventory (heuristic — see notes in script header)...")
    fact_inventory = build_inventory(fact_sales, fact_sales_items, dim_product, dim_date)

    print("Building placeholder fact_purchases / fact_expenses (no real source, unused downstream)...")
    fact_purchases = build_purchases(dim_product, dim_date)
    fact_expenses = build_expenses(dim_location, dim_date)

    tables = {
        "dim_date": dim_date, "dim_location": dim_location, "dim_supplier": dim_supplier,
        "dim_product": dim_product, "dim_customer": dim_customer, "fact_sales": fact_sales,
        "fact_sales_items": fact_sales_items, "fact_purchases": fact_purchases,
        "fact_inventory": fact_inventory, "fact_expenses": fact_expenses,
    }
    print(f"Loading into PostgreSQL schema '{WAREHOUSE_SCHEMA}' (keys and foreign keys enforced)...")
    load_warehouse(tables)

    print("\nDone. Row counts:")
    for name in WAREHOUSE_TABLES:
        print(f"  {WAREHOUSE_SCHEMA}.{name}: {len(tables.get(name, ())):,} rows")

    print(f"\nReal-data date range: {dim_date.date_key.min().date()} to {dim_date.date_key.max().date()}")
    print("NOTE: ml/customer_scoring/feature_engineering.py's CUTOFF_DATE must fall inside this")
    print("      range with room for its trailing/label windows — see README for the value to use.")


if __name__ == "__main__":
    main()
