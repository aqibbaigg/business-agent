"""
Business Agent — Profit Optimization
Price Elasticity Estimation

Question: when a product's price goes up, do customers buy fewer units?

Method, per category (weekly product-level data, weeks with sales):
    log(units) = b * log(effective price) + product effect + week effect
b is the price elasticity.

Three things keep the estimate from picking up patterns that are not customer
price response:
  1. Posted price, not order-size price. In this data bigger orders get a lower
     unit price (bulk tiers), so "low price, high quantity" is caused by the
     quantity, not the other way round. The price used here is the median unit
     price of the product's small orders that week (at or below its median order
     size), carried forward to weeks without small orders.
  2. Product effects: each product is compared only with itself over time, so
     cheap products selling more units than expensive ones doesn't count.
  3. Week effects: demand swings that hit every product in the category at once
     (Christmas, Ramadan, summer) are removed rather than read as price response.

Inference: standard errors clustered by product (t-distribution with
products - 1 degrees of freedom), and a Benjamini-Hochberg correction across
categories. Categories with fewer than MIN_PRODUCTS products are reported as
insufficient data rather than given an unreliable number.

Validated with (a) planted demand with a known elasticity of -1.5, recovered
within its confidence interval, and (b) placebo runs where each product's price
history is time-shifted so it no longer lines up with its demand: no false
significant results.

Scope: per category, the MAX_PRODUCTS_PER_CATEGORY highest-revenue products
that sold in at least MIN_WEEKS_SOLD weeks. The warehouse has 68K products,
most selling a few times a year; a product+week dummy regression over all of
them would not fit in memory, and rarely-sold products carry almost no price
signal anyway.

Data: The Complete Journey. The discount is REAL (loyalty-card and coupon-match
discounts), so the price variation comes from actual promotions. A "not
significant" result still means the data can't tell, not that demand ignores
price.
"""

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

OUT_TABLE = "price_elasticity_by_category"
MIN_PRODUCTS = SETTINGS["price_elasticity"]["min_products"]
MIN_OBS = SETTINGS["price_elasticity"]["min_obs"]
ALPHA = SETTINGS["price_elasticity"]["alpha"]
MAX_PRODUCTS_PER_CATEGORY = SETTINGS["price_elasticity"]["max_products_per_category"]
MIN_WEEKS_SOLD = SETTINGS["price_elasticity"]["min_weeks_sold"]


def load_weekly():
    w = WAREHOUSE_SCHEMA
    lines = read_sql(
        f"""WITH eligible AS (
                SELECT i.product_id, p.category, SUM(i.net_sales) AS revenue,
                       COUNT(DISTINCT date_trunc('week', s.transaction_date)) AS weeks_sold
                FROM {w}.fact_sales_items i
                JOIN {w}.fact_sales s USING (transaction_id)
                JOIN {w}.dim_product p USING (product_id)
                GROUP BY i.product_id, p.category),
            ranked AS (
                SELECT product_id, category,
                       ROW_NUMBER() OVER (PARTITION BY category ORDER BY revenue DESC) AS rnk
                FROM eligible WHERE weeks_sold >= :min_weeks)
            SELECT i.product_id, r.category, s.transaction_date, i.quantity, i.unit_price, i.discount_pct
            FROM {w}.fact_sales_items i
            JOIN ranked r ON r.product_id = i.product_id AND r.rnk <= :max_products
            JOIN {w}.fact_sales s USING (transaction_id)""",
        params={"min_weeks": MIN_WEEKS_SOLD, "max_products": MAX_PRODUCTS_PER_CATEGORY},
        parse_dates=["transaction_date"])
    lines["week_start"] = lines.transaction_date - pd.to_timedelta(lines.transaction_date.dt.dayofweek, unit="D")

    lines["small_order"] = lines.quantity <= lines.groupby("product_id").quantity.transform("median")
    posted = (lines[lines.small_order].groupby(["product_id", "week_start"]).unit_price.median()
              .rename("posted_price"))

    lines["disc_x_qty"] = lines.discount_pct * lines.quantity
    weekly = lines.groupby(["product_id", "category", "week_start"]).agg(
        units=("quantity", "sum"), disc_x_qty=("disc_x_qty", "sum")).reset_index()
    weekly["discount_pct"] = weekly.disc_x_qty / weekly.units
    weekly = weekly.merge(posted, on=["product_id", "week_start"], how="left").sort_values(["product_id", "week_start"])
    weekly["posted_price"] = weekly.groupby("product_id").posted_price.transform(lambda s: s.ffill().bfill())
    weekly = weekly[(weekly.units > 0) & (weekly.posted_price > 0)].copy()
    weekly["effective_price"] = weekly.posted_price * (1 - weekly.discount_pct / 100)
    weekly["log_units"] = np.log(weekly.units)
    weekly["log_price"] = np.log(weekly.effective_price.clip(lower=0.01))
    weekly["week"] = weekly.week_start.dt.strftime("%Y-%m-%d")
    return weekly


def fit_category(g):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = smf.ols("log_units ~ log_price + C(product_id) + C(week)", data=g).fit(
            cov_type="cluster", cov_kwds={"groups": g.product_id.astype("category").cat.codes}, use_t=True)
    return model.params["log_price"], model.pvalues["log_price"]


def estimate_elasticity(weekly):
    rows = []
    for category, g in weekly.groupby("category"):
        n_products = g.product_id.nunique()
        row = {"category": category, "n_obs": len(g), "n_products": n_products,
               "elasticity": np.nan, "p_value": np.nan}
        if n_products >= MIN_PRODUCTS and len(g) >= MIN_OBS:
            row["elasticity"], row["p_value"] = fit_category(g)
        rows.append(row)
    df = pd.DataFrame(rows)

    tested = df.p_value.notna()
    df["q_value"] = np.nan
    if tested.any():
        df.loc[tested, "q_value"] = multipletests(df.loc[tested, "p_value"], method="fdr_bh")[1]
    df["significant_at_5pct"] = df.q_value < ALPHA

    def interpret(r):
        if np.isnan(r.elasticity):
            return f"insufficient data (fewer than {MIN_PRODUCTS} products)"
        if not r.significant_at_5pct:
            return "not significant — data can't tell how price-sensitive this category is"
        if r.elasticity < -1:
            return "elastic (demand sensitive to price)"
        if r.elasticity <= 0:
            return "inelastic (demand relatively insensitive to price)"
        return ("positive sign — not a usable price response (in this data usually one customer's own "
                "price, or a price rise timed with a seasonal peak); treat as inconclusive")

    df["interpretation"] = df.apply(interpret, axis=1)
    for c, d in [("elasticity", 3), ("p_value", 4), ("q_value", 4)]:
        df[c] = df[c].round(d)
    cols = ["category", "elasticity", "p_value", "q_value", "significant_at_5pct",
            "n_obs", "n_products", "interpretation"]
    return df[cols].sort_values("elasticity", na_position="last").reset_index(drop=True)


def main():
    weekly = load_weekly()
    print("Estimating price elasticity by category (posted price, product + week effects)...\n")
    elasticity_df = estimate_elasticity(weekly)
    print(elasticity_df.to_string(index=False))

    write_table(elasticity_df, OUT_TABLE)
    print(f"\nSaved to business_agent_analytics.{OUT_TABLE}")

    n_tested = elasticity_df.elasticity.notna().sum()
    n_sig = elasticity_df.significant_at_5pct.sum()
    print(f"\n{n_sig}/{n_tested} estimable categories are statistically significant (FDR {ALPHA:.0%}); "
          f"{len(elasticity_df) - n_tested} have too few products to estimate.")
    print("Treat non-significant ones as inconclusive rather than acting on the point estimate.")


if __name__ == "__main__":
    main()
