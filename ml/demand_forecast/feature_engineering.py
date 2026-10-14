"""
Business Agent — Demand Forecasting
Feature Engineering (Section 9 of the project plan)

Builds a complete product x week grid (including zero-demand weeks —
essential, since most SKUs don't sell every week) with:
    - lag features (1, 2, 3, 4, 8, 12 weeks)
    - rolling mean/std (4, 8, 12 weeks)
    - calendar features (month, quarter, year)
    - price/discount features (real shelf price and real retailer discount)
    - product category (one-hot)
    - promotions, when the dataset has them (fact_promotions_weekly): how many
      stores had the product on display / in the weekly mailer that week.
      Promotions are planned ahead, so a shop knows them when it forecasts;
      measured on past weeks they cut the 30-day error by 16-19%. Without
      promotions the features are simply left out.

Scope: the TOP_N_PRODUCTS products by net sales. The warehouse holds 68K
products, most selling a handful of times a year; a full grid would be
millions of mostly-empty rows. The top products carry the forecastable,
regularly-selling demand. Only complete Monday-Sunday weeks are used, so a
partial first or last week can't look like a demand drop.

Cost: real cost isn't in the data. est_min_gross_profit and
estimated_max_unit_cost are the labeled minimum-cost estimate from the
warehouse (see scripts/build_from_complete_journey.py).

Output: business_agent_analytics.demand_features (PostgreSQL)
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, table_exists, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OUT_TABLE = "demand_features"
TOP_N_PRODUCTS = SETTINGS["demand_forecast"]["top_n_products"]
LAGS = SETTINGS["demand_forecast"]["lags"]
ROLL_WINDOWS = SETTINGS["demand_forecast"]["roll_windows"]
PROMO_COLS = ["display_stores", "mailer_stores"]


def load_promotions(product_ids):
    """Weekly promotion counts for these products, or None when the dataset has no promotions."""
    if not table_exists("fact_promotions_weekly"):
        return None
    promos = read_sql(f"SELECT product_id, week_start, {', '.join(PROMO_COLS)} "
                      f"FROM {WAREHOUSE_SCHEMA}.fact_promotions_weekly", parse_dates=["week_start"])
    promos = promos[promos.product_id.isin(product_ids)]
    return promos if len(promos) else None


def load_data():
    w = WAREHOUSE_SCHEMA
    items = read_sql(
        f"""
        WITH top AS (
            SELECT product_id FROM {w}.fact_sales_items
            GROUP BY product_id ORDER BY SUM(net_sales) DESC LIMIT :n
        )
        SELECT s.transaction_date, i.product_id, i.quantity, i.net_sales, i.unit_price,
               i.discount_pct, i.estimated_min_gross_profit
        FROM {w}.fact_sales_items i
        JOIN top USING (product_id)
        JOIN {w}.fact_sales s USING (transaction_id)
        """,
        params={"n": TOP_N_PRODUCTS}, parse_dates=["transaction_date"],
    )
    products = read_table("dim_product")
    products = products[products.product_id.isin(items.product_id.unique())]
    dates = read_table("dim_date", parse_dates=["date_key"])
    return items, products, dates


def complete_weeks(dates):
    """Monday dates of every Monday-Sunday week fully inside the data range."""
    first, last = dates.date_key.min(), dates.date_key.max()
    first_monday = first + pd.Timedelta(days=(7 - first.dayofweek) % 7)
    last_sunday = last - pd.Timedelta(days=(last.dayofweek + 1) % 7)
    return pd.date_range(first_monday, last_sunday - pd.Timedelta(days=6), freq="W-MON")


def build_weekly_grid(items, products, dates):
    items = items.copy()
    items["week_start"] = items.transaction_date - pd.to_timedelta(items.transaction_date.dt.dayofweek, unit="D")
    weeks = complete_weeks(dates)
    items = items[items.week_start.isin(weeks)]

    weekly_sales = items.groupby(["product_id", "week_start"]).agg(
        quantity=("quantity", "sum"),
        net_sales=("net_sales", "sum"),
        est_min_gross_profit=("estimated_min_gross_profit", "sum"),
        avg_unit_price=("unit_price", "mean"),
        avg_discount_pct=("discount_pct", "mean"),
    ).reset_index()

    # Full grid: every product x every complete week (fills zero-demand weeks)
    grid = pd.MultiIndex.from_product(
        [sorted(products.product_id.unique()), weeks], names=["product_id", "week_start"]
    ).to_frame(index=False)
    df = grid.merge(weekly_sales, on=["product_id", "week_start"], how="left")
    for col in ["quantity", "net_sales", "est_min_gross_profit"]:
        df[col] = df[col].fillna(0)

    df["month"] = df.week_start.dt.month
    df["quarter"] = df.week_start.dt.quarter
    df["year"] = df.week_start.dt.year

    # Price exists only in weeks with sales: carry it forward/back within the product
    df = df.sort_values(["product_id", "week_start"])
    df["avg_unit_price"] = df.groupby("product_id")["avg_unit_price"].transform(lambda s: s.ffill().bfill())
    df["avg_discount_pct"] = df["avg_discount_pct"].fillna(0)

    df = df.merge(products[["product_id", "category", "estimated_max_unit_cost", "list_price"]],
                  on="product_id", how="left")

    promos = load_promotions(products.product_id.unique())
    if promos is not None:            # a product-week with no promotion row had none
        df = df.merge(promos, on=["product_id", "week_start"], how="left")
        df[PROMO_COLS] = df[PROMO_COLS].fillna(0).astype(int)
    return df


def add_time_series_features(df):
    df = df.sort_values(["product_id", "week_start"]).reset_index(drop=True)
    g = df.groupby("product_id")["quantity"]
    for lag in LAGS:
        df[f"lag_{lag}"] = g.shift(lag)
    for window in ROLL_WINDOWS:
        df[f"roll_mean_{window}"] = g.transform(lambda s: s.shift(1).rolling(window, min_periods=1).mean())
        df[f"roll_std_{window}"] = g.transform(lambda s: s.shift(1).rolling(window, min_periods=1).std())
    df["week_index"] = df.groupby("product_id").cumcount()
    df = pd.get_dummies(df, columns=["category"], prefix="cat", dtype=int)
    return df


def main():
    items, products, dates = load_data()
    print(f"Building weekly product x week grid for the top {TOP_N_PRODUCTS} products by net sales...")
    weekly = build_weekly_grid(items, products, dates)
    print(f"  Grid shape before features: {weekly.shape}")

    print("Adding lag / rolling / calendar features...")
    featured = add_time_series_features(weekly)

    # Drop the earliest 12 weeks per product (insufficient lag history)
    featured = featured[featured.week_index >= max(LAGS)].reset_index(drop=True)

    write_table(featured, OUT_TABLE)
    if PROMO_COLS[0] in featured:
        promoted = (featured[PROMO_COLS].sum(axis=1) > 0).mean()
        print(f"  Promotions included: {promoted:.0%} of product-weeks had a display or mailer somewhere")
    else:
        print("  No promotions in this dataset: forecast built without them")
    print(f"  Final feature set: {featured.shape} "
          f"({featured.week_start.min().date()} to {featured.week_start.max().date()})")
    print(f"  Saved to business_agent_analytics.{OUT_TABLE}")


if __name__ == "__main__":
    main()
