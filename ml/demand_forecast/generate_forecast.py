"""
Business Agent — Demand Forecasting
Forecast Generation

Produces forward-looking demand forecasts per product at the 7/30/90-day
horizons named in the plan (approximated here as 1/4/12 weeks, matching
the weekly granularity used for training).

Recursive (iterative) forecasting: each future week's prediction becomes
part of the lag/rolling-window history for the next week's prediction —
required because lag_1, roll_mean_4 etc. aren't known in advance for
future weeks.

Likely ranges: train_and_evaluate.py re-ran this same recursion from past
start weeks and measured how far the real sales landed from it, per week
ahead and per horizon total, separately for slower and faster sellers. Each
forecast gets the range that held INTERVAL_LEVEL of those past outcomes
(apply_range). Outputs: demand_forecast_output (7/30/90-day totals with
ranges) and demand_forecast_weekly (each forecast week with its range).
"""

import pandas as pd
import numpy as np
import joblib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

MODEL_PATH = "../../models/demand_forecast_model.pkl"
OUT_TABLE = "demand_forecast_output"
WEEKLY_TABLE = "demand_forecast_weekly"

HORIZON_WEEKS = SETTINGS["demand_forecast"]["horizon_weeks"]
LAGS = SETTINGS["demand_forecast"]["lags"]
ROLL_WINDOWS = SETTINGS["demand_forecast"]["roll_windows"]
HORIZONS = {"7d": 1, "30d": 4, "90d": 12}       # the plan's named horizons, in forecast weeks
RECENT_WEEKS = 12                               # "recent average": slower / faster sellers, usual promotion level
# Inputs a shop plans ahead (promotions, discount). A forecast week takes the planned value when one is given and
# otherwise the product's usual level: its average over the last RECENT_WEEKS weeks. Measured on past weeks:
#   promotions at the usual level beat leaving them out (30-day error 55 -> 46 units);
#   the usual discount beat copying last week's (46 -> 39; 30-day range 1.85x -> 1.17x the forecast), because the
#   last week before a forecast is often a promotion week whose deep discount would be assumed to last 12 weeks.
USUAL_LEVEL_COLS = ("display_stores", "mailer_stores", "avg_discount_pct")


def load():
    df = read_table("demand_features", parse_dates=["week_start"])
    bundle = joblib.load(MODEL_PATH)
    products = read_table("dim_product")
    return (df, bundle.get("model"), bundle.get("baseline_method"), bundle["feature_cols"], products,
            bundle.get("intervals"))


def seller_bands(recent_means):
    """{product: "high" | "low"}: at or above the median recent weekly sales = a faster seller. Relative error
    is much wider for slow sellers, so each half gets its own range."""
    split = float(np.median(list(recent_means.values()))) if recent_means else 0.0
    return {pid: "high" if m >= split else "low" for pid, m in recent_means.items()}


def apply_range(forecast, lo_hi):
    """Likely (low, high) for a forecast, from the log error-ratio quantiles measured in backtesting:
    log((actual + 1) / (forecast + 1)) fell between lo and hi in INTERVAL_LEVEL of past cases. The range
    always contains the forecast itself and never goes below zero."""
    lo, hi = lo_hi
    low = max(0.0, (forecast + 1) * np.exp(lo) - 1)
    high = max(0.0, (forecast + 1) * np.exp(hi) - 1)
    return min(low, forecast), max(high, forecast)


def forecast_product(product_id, history, model, baseline_method, feature_cols, planned=None):
    """history: DataFrame of that product's past weeks, sorted ascending,
    with a 'quantity' column plus the static (non-time-series) feature values
    already present. Category/price are approximated forward using the most
    recent known values (acceptable for a first prototype); the calendar
    (month/quarter/year) moves forward with each forecast week. Promotions and
    discount (USUAL_LEVEL_COLS) take the product's usual level; planned[col][week_start]
    overrides any input for that week (planned promotions, a planned discount).

    If backtesting picked a baseline over an ML model (model is None), the
    same baseline logic used in train_and_evaluate.py is applied here —
    never silently falls back to an ML model that backtesting rejected."""
    series = list(history["quantity"].values)
    # Recursive forecasts feed each prediction back in as next week's lag, so an
    # error can compound: on The Complete Journey data a product ending on its
    # holiday peak was forecast to keep climbing past anything it ever sold.
    # A forecast week is therefore capped at the product's best week on record —
    # the same "no unsupported number" principle as the dormant-product rule below.
    best_week_on_record = max(series) if series else 0
    last_row = history.iloc[-1].copy()
    usual = {c: float(history[c].tail(RECENT_WEEKS).mean()) for c in USUAL_LEVEL_COLS if c in history}
    planned = planned or {}
    forecasts = []

    for step in range(1, HORIZON_WEEKS + 1):
        row = last_row.copy()
        for lag in LAGS:
            row[f"lag_{lag}"] = series[-lag] if len(series) >= lag else 0
        for w in ROLL_WINDOWS:
            window_vals = series[-w:] if len(series) >= 1 else [0]
            row[f"roll_mean_{w}"] = np.mean(window_vals)
            row[f"roll_std_{w}"] = np.std(window_vals) if len(window_vals) > 1 else 0
        row["week_index"] = last_row["week_index"] + step
        # Move the calendar forward with the forecast week. Holding the last
        # known month fixed would forecast every future week as if it were
        # still that month (e.g. 12 weeks of December holiday demand).
        week_start = last_row["week_start"] + pd.Timedelta(weeks=step)
        for col, value in (("month", week_start.month), ("quarter", week_start.quarter),
                           ("year", week_start.year)):
            if col in row.index:
                row[col] = value
        for col, value in usual.items():          # promotions and discount: the usual level unless planned
            row[col] = value
        for col, plan in planned.items():         # anything planned for this week (promotions, discount, ...)
            if week_start in plan and col in row.index:
                row[col] = plan[week_start]

        # A product with zero sales in every one of its last 12 known weeks
        # (all lag_* features simultaneously 0) is a feature combination the
        # ML model rarely or never saw enough of in training: verified against
        # the saved model, it extrapolates wildly (one product forecast 79,532
        # units/week against a historical best-ever week of 125) instead of the
        # near-zero demand that a fully dormant product should get. Forecast
        # zero directly for this case rather than trust an out-of-distribution
        # model prediction — the same "no unsupported number" principle
        # discount_optimization.py already applies when elasticity evidence is
        # insufficient.
        all_lags_zero = all(row[f"lag_{lag}"] == 0 for lag in LAGS)

        if all_lags_zero:
            pred = 0
        elif model is not None:
            X = pd.DataFrame([row[feature_cols]])
            pred = max(0, model.predict(X)[0])
        elif baseline_method == "seasonal_naive":
            pred = max(0, row["lag_1"])
        else:  # moving_average (or unset — same conservative default)
            pred = max(0, row["roll_mean_4"])

        pred = min(pred, best_week_on_record)
        series.append(pred)
        forecasts.append({"product_id": product_id, "step_week": step, "week_start": week_start,
                          "forecast_qty": round(pred, 1)})

    return forecasts


def main():
    df, model, baseline_method, feature_cols, products, intervals = load()
    df = df.sort_values(["product_id", "week_start"])
    if model is None:
        print(f"Note: backtesting selected the '{baseline_method}' baseline over ML models — "
              f"forecasts below use that same baseline method, not a trained model.\n")
    q = intervals["quantiles"] if intervals else None
    if q is None:
        print("Note: the model bundle has no measured ranges (re-run train_and_evaluate.py); ranges left empty.\n")

    histories = {pid: hist.reset_index(drop=True) for pid, hist in df.groupby("product_id")}
    histories = {pid: h for pid, h in histories.items() if len(h) >= 12}    # not enough history otherwise
    bands = seller_bands({pid: h.quantity.tail(RECENT_WEEKS).mean() for pid, h in histories.items()})

    weekly, totals = [], []
    for pid, hist in histories.items():
        fc = forecast_product(pid, hist, model, baseline_method, feature_cols)
        for f in fc:
            lo, hi = apply_range(f["forecast_qty"], q["week"][str(f["step_week"])][bands[pid]]) if q else (np.nan, np.nan)
            weekly.append({**f, "forecast_low": round(lo, 1), "forecast_high": round(hi, 1)})
        # Roll up to the plan's named horizons: 7 days (1wk), 30 days (~4wk), 90 days (~12wk)
        row = {"product_id": pid}
        for name, n_weeks in HORIZONS.items():
            total = round(sum(f["forecast_qty"] for f in fc if f["step_week"] <= n_weeks), 1)
            lo, hi = apply_range(total, q["total"][name][bands[pid]]) if q else (np.nan, np.nan)
            row.update({f"forecast_{name}": total, f"forecast_{name}_low": round(lo, 1),
                        f"forecast_{name}_high": round(hi, 1)})
        totals.append(row)

    info = products[["product_id", "sku", "product_name", "category"]]
    summary = info.merge(pd.DataFrame(totals), on="product_id")
    cols = ["product_id", "sku", "product_name", "category", "forecast_7d", "forecast_30d", "forecast_90d"]
    summary = summary[cols + [c for c in summary.columns if c not in cols]]
    summary = summary.sort_values("forecast_90d", ascending=False)
    write_table(summary, OUT_TABLE)
    weekly_df = pd.DataFrame(weekly)
    write_table(weekly_df[weekly_df.product_id.isin(summary.product_id)], WEEKLY_TABLE)

    print(f"Forecasts generated for {summary.shape[0]} products.")
    if q:
        print(f"Likely ranges: {intervals['level']:.0%} of past test outcomes landed inside them "
              f"(measured coverage {', '.join(f'{h} {v:.0%}' for h, v in intervals.get('coverage', {}).items())})")
    print(f"Saved to business_agent_analytics.{OUT_TABLE} and {WEEKLY_TABLE}\n")
    print("Top 10 products by 90-day forecasted demand:")
    print(summary.head(10)[cols[2:] + [c for c in ("forecast_30d_low", "forecast_30d_high") if c in summary]]
          .to_string(index=False))


if __name__ == "__main__":
    main()
