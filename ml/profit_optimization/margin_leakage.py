"""
Business Agent — Profit Optimization
Margin Leakage Detection

1. Flag: for each product with enough history, fit a trend of margin % over
   time using every sale line, weighted by net sales (so a small sale can't
   swing the result). Significance comes from a permutation test: shuffle
   which date belongs to which sale line thousands of times and count how
   often chance alone produces a decline at least as steep. This makes no
   assumptions about the data's distribution, so its false-alarm rate holds
   by design. A product is flagged only if the decline is steeper than
   SLOPE_FLAG_THRESHOLD *and* significant after correcting for testing every
   product at once (Benjamini-Hochberg false discovery rate).

   Validated against planted problems (a 25-pt discount creep, a 40% cost
   rise, a 30% price cut: all caught with the right driver) and against
   pure-noise controls with discounts shuffled at random (no false flags).

2. Explain: for each flagged product, split its history into an earlier and
   a recent half and measure how many margin points the change in selling
   price, discount, and unit cost each account for. The three effects add up
   exactly to the actual margin change. A factor is named as the driver only
   if it moved in the margin-eroding direction by at least MATERIAL_PTS
   *and* its line-level change is statistically significant (again FDR
   corrected). Otherwise the product is reported as "not attributable"
   rather than given a label the data can't support.

   margin = 1 - C / N, where N = P x (1 - d) is net price per unit and C is
   unit cost. The N-vs-C split uses the Shapley average of both orderings;
   the N change is then split between price and discount in proportion to
   their log changes (ln N = ln P + ln(1 - d)).

Data: The Complete Journey. Price and discount are REAL. Real cost is not in
the data, so C is the labeled cost ceiling (estimated_max_unit_cost, see
scripts/build_from_complete_journey.py) and margins are ESTIMATED MINIMUM
margins. The ceiling is one fixed number per product, so a decline found here
is always a real fall in net price (lower shelf price or deeper discounting);
"Rising supplier cost" can't be detected without real cost data, and the cost
test correctly never fires.

Scope: the TOP_N_PRODUCTS highest-revenue products that have a cost estimate
(the permutation test runs 9,999 shuffles per product).
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from scipy import stats
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import WAREHOUSE_SCHEMA, read_sql, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

MIN_MONTHS = SETTINGS["margin_leakage"]["min_months"]
SLOPE_FLAG_THRESHOLD = SETTINGS["margin_leakage"]["slope_flag_threshold"]
ALPHA = SETTINGS["margin_leakage"]["alpha"]
MATERIAL_PTS = SETTINGS["margin_leakage"]["material_pts"]
N_PERMUTATIONS = SETTINGS["margin_leakage"]["n_permutations"]
SEED = SETTINGS["general"]["random_seed"]
TOP_N_PRODUCTS = SETTINGS["margin_leakage"]["top_n_products"]

DRIVER_LABELS = {
    "price": "Lower selling price",
    "discount": "Deeper discounting",
    "cost": "Rising supplier cost",
}
NOT_ATTRIBUTABLE = "Not attributable (no significant change in price, discount or cost)"

def load():
    w = WAREHOUSE_SCHEMA
    items = read_sql(
        f"""WITH top AS (
                SELECT product_id FROM {w}.fact_sales_items
                WHERE estimated_max_unit_cost IS NOT NULL
                GROUP BY product_id ORDER BY SUM(net_sales) DESC LIMIT :n)
            SELECT i.product_id, p.sku, p.product_name, p.category, s.transaction_date,
                   i.quantity, i.unit_price, i.discount_pct, i.net_sales, i.gross_amount,
                   i.estimated_max_unit_cost AS unit_cost,
                   i.estimated_max_line_cost AS cost_total,
                   i.estimated_min_gross_profit AS gross_profit
            FROM {w}.fact_sales_items i
            JOIN top USING (product_id)
            JOIN {w}.fact_sales s USING (transaction_id)
            JOIN {w}.dim_product p USING (product_id)""",
        params={"n": TOP_N_PRODUCTS}, parse_dates=["transaction_date"])
    items["product_name"] = items.product_name.fillna("(no name in source)")
    start = items.transaction_date.min()
    # calendar month number, so a gap of several months with no sales is not treated as one month
    items["month_index"] = ((items.transaction_date.dt.year - start.year) * 12
                            + items.transaction_date.dt.month - start.month)
    return items

def monthly_margins(lines):
    m = lines.groupby("month_index").agg(net_sales=("net_sales", "sum"),
                                         gross_profit=("gross_profit", "sum")).reset_index()
    m = m[m.net_sales > 0]
    m["margin_pct"] = m.gross_profit / m.net_sales * 100
    return m

def margin_trend(lines, rng):
    """Net-sales-weighted slope of line margin % per month elapsed, and a one-sided
    permutation p-value for 'margin is declining'."""
    lines = lines[lines.net_sales > 0]
    w = lines.net_sales.to_numpy(float)
    y = (lines.gross_profit / lines.net_sales * 100).to_numpy(float)
    x = ((lines.transaction_date - lines.transaction_date.min()).dt.days / 30.44).to_numpy(float)
    total_w = w.sum()
    y_c = y - (w * y).sum() / total_w

    def weighted_slopes(xs):
        x_c = xs - (xs * w).sum(axis=-1, keepdims=True) / total_w
        return (w * x_c * y_c).sum(axis=-1) / (w * x_c * x_c).sum(axis=-1)

    observed = weighted_slopes(x[None, :])[0]
    as_steep = 0
    for start in range(0, N_PERMUTATIONS, 1000):
        batch = min(1000, N_PERMUTATIONS - start)
        shuffled = x[rng.random((batch, len(x))).argsort(axis=1)]
        as_steep += (weighted_slopes(shuffled) <= observed).sum()
    return observed, (as_steep + 1) / (N_PERMUTATIONS + 1)

def period_summary(lines):
    qty = lines.quantity.sum()
    net = lines.net_sales.sum()
    return {
        "P": lines.gross_amount.sum() / qty,          # quantity-weighted list price
        "N": net / qty,                               # net price per unit after discount
        "C": lines.cost_total.sum() / qty,            # quantity-weighted unit cost
        "margin_pct": (net - lines.cost_total.sum()) / net * 100,
    }

def decompose(early, recent):
    """Split the margin change (in % points) into price, discount and cost effects."""
    def m(N, C):
        return (1 - C / N) * 100

    n_effect = 0.5 * ((m(recent["N"], early["C"]) - m(early["N"], early["C"]))
                      + (m(recent["N"], recent["C"]) - m(early["N"], recent["C"])))
    cost_effect = 0.5 * ((m(early["N"], recent["C"]) - m(early["N"], early["C"]))
                         + (m(recent["N"], recent["C"]) - m(recent["N"], early["C"])))

    dln_p = np.log(recent["P"] / early["P"])
    dln_n = np.log(recent["N"] / early["N"])
    price_share = dln_p / dln_n if abs(dln_n) > 1e-12 else 0.0
    return {
        "price": n_effect * price_share,
        "discount": n_effect * (1 - price_share),
        "cost": cost_effect,
    }

def change_p_value(early_vals, recent_vals):
    """Two-sided Mann-Whitney test of a line-level field between the two halves.
    A field that never varies (e.g. a fixed standard cost) cannot have changed."""
    if pd.concat([early_vals, recent_vals]).nunique() < 2:
        return 1.0
    return stats.mannwhitneyu(early_vals, recent_vals, alternative="two-sided").pvalue

def detect_leakage(items):
    # --- step 1: trend for every product with enough history ---
    rng = np.random.default_rng(SEED)
    trends = []
    for (pid, sku, name, cat), lines in items.groupby(["product_id", "sku", "product_name", "category"]):
        if len(monthly_margins(lines)) < MIN_MONTHS:
            continue
        slope, p = margin_trend(lines, rng)
        trends.append({"product_id": pid, "sku": sku, "product_name": name, "category": cat,
                       "slope": slope, "p": p})
    trends = pd.DataFrame(trends)
    trends["q"] = multipletests(trends.p, method="fdr_bh")[1]
    flagged = trends[(trends.slope < SLOPE_FLAG_THRESHOLD) & (trends.q < ALPHA)]

    # --- step 2: explain each flagged product ---
    rows = []
    for r in flagged.itertuples(index=False):
        lines = items[items.product_id == r.product_id]
        months = sorted(lines.month_index.unique())
        split = months[len(months) // 2]
        early_lines, recent_lines = lines[lines.month_index < split], lines[lines.month_index >= split]
        early, recent = period_summary(early_lines), period_summary(recent_lines)
        effects = decompose(early, recent)
        rows.append({
            "product_id": r.product_id, "sku": r.sku, "product_name": r.product_name, "category": r.category,
            "margin_trend_pts_per_month": round(r.slope, 3),
            "trend_q_value": round(r.q, 4),
            "est_min_margin_pct_earlier": round(early["margin_pct"], 2),
            "est_min_margin_pct_recent": round(recent["margin_pct"], 2),
            "margin_change_pts": round(recent["margin_pct"] - early["margin_pct"], 2),
            "price_effect_pts": round(effects["price"], 2),
            "discount_effect_pts": round(effects["discount"], 2),
            "cost_effect_pts": round(effects["cost"], 2),
            "_p_price": change_p_value(early_lines.unit_price, recent_lines.unit_price),
            "_p_discount": change_p_value(early_lines.discount_pct, recent_lines.discount_pct),
            "_p_cost": change_p_value(early_lines.unit_cost, recent_lines.unit_cost),
        })

    columns = ["product_id", "sku", "product_name", "category", "margin_trend_pts_per_month",
               "trend_q_value", "est_min_margin_pct_earlier", "est_min_margin_pct_recent", "margin_change_pts",
               "price_effect_pts", "discount_effect_pts", "cost_effect_pts",
               "price_change_q", "discount_change_q", "cost_change_q", "likely_driver"]
    if not rows:
        # typed empty frame, so the saved table keeps numeric columns even with no rows
        text_cols = {"sku", "product_name", "category", "likely_driver"}
        empty = pd.DataFrame({c: pd.Series(dtype="object" if c in text_cols else
                                           "int64" if c == "product_id" else "float64") for c in columns})
        return trends, empty

    out = pd.DataFrame(rows)
    for factor in DRIVER_LABELS:
        out[f"{factor}_change_q"] = multipletests(out[f"_p_{factor}"], method="fdr_bh")[1].round(4)

    def driver(row):
        confirmed = {f: row[f"{f}_effect_pts"] for f in DRIVER_LABELS
                     if row[f"{f}_effect_pts"] <= -MATERIAL_PTS and row[f"{f}_change_q"] < ALPHA}
        if not confirmed:
            return NOT_ATTRIBUTABLE
        return DRIVER_LABELS[min(confirmed, key=confirmed.get)]

    out["likely_driver"] = out.apply(driver, axis=1)
    return trends, out[columns].sort_values("margin_trend_pts_per_month").reset_index(drop=True)

def main():
    items = load()
    trends, leakage = detect_leakage(items)

    raw_count = (trends.slope < SLOPE_FLAG_THRESHOLD).sum()
    print(f"Products tested: {len(trends)}  |  declining faster than {abs(SLOPE_FLAG_THRESHOLD)} pts/month: "
          f"{raw_count}  |  of those, statistically significant (FDR {ALPHA:.0%}): {len(leakage)}")
    print("Only the significant ones are flagged — the rest are within normal month-to-month variation.\n")
    if len(leakage):
        show = ["sku", "product_name", "margin_trend_pts_per_month", "est_min_margin_pct_earlier",
                "est_min_margin_pct_recent",
                "price_effect_pts", "discount_effect_pts", "cost_effect_pts", "likely_driver"]
        print(leakage[show].to_string(index=False))

    write_table(leakage, "margin_leakage_report")
    print("\nSaved to business_agent_analytics.margin_leakage_report")

if __name__ == "__main__":
    main()
