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

HORIZON_WEEKS = SETTINGS["demand_forecast"]["horizon_weeks"]
LAGS = SETTINGS["demand_forecast"]["lags"]
ROLL_WINDOWS = SETTINGS["demand_forecast"]["roll_windows"]


def load():
    df = read_table("demand_features", parse_dates=["week_start"])
    bundle = joblib.load(MODEL_PATH)
    products = read_table("dim_product")
    return df, bundle.get("model"), bundle.get("baseline_method"), bundle["feature_cols"], products


def forecast_product(product_id, history, model, baseline_method, feature_cols):
    """history: DataFrame of that product's past weeks, sorted ascending,
    with a 'quantity' column plus the static (non-time-series) feature values
    already present. Category/price are approximated forward using the most
    recent known values (acceptable for a first prototype); the calendar
    (month/quarter/year) moves forward with each forecast week.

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
        forecasts.append({"product_id": product_id, "step_week": step, "forecast_qty": round(pred, 1)})

    return forecasts


def main():
    df, model, baseline_method, feature_cols, products = load()
    df = df.sort_values(["product_id", "week_start"])
    if model is None:
        print(f"Note: backtesting selected the '{baseline_method}' baseline over ML models — "
              f"forecasts below use that same baseline method, not a trained model.\n")

    all_forecasts = []
    for pid, hist in df.groupby("product_id"):
        hist = hist.reset_index(drop=True)
        if len(hist) < 12:
            continue  # not enough history for this product
        all_forecasts.extend(forecast_product(pid, hist, model, baseline_method, feature_cols))

    fc_df = pd.DataFrame(all_forecasts)
    fc_df = fc_df.merge(products[["product_id", "sku", "product_name", "category"]], on="product_id")

    # Roll up to the plan's named horizons: 7 days (1wk), 30 days (~4wk), 90 days (~12wk)
    summary = fc_df.groupby(["product_id", "sku", "product_name", "category"]).apply(
        lambda g: pd.Series({
            "forecast_7d": g[g.step_week == 1].forecast_qty.sum(),
            "forecast_30d": g[g.step_week <= 4].forecast_qty.sum(),
            "forecast_90d": g[g.step_week <= 12].forecast_qty.sum(),
        })
    ).reset_index()

    summary = summary.sort_values("forecast_90d", ascending=False)
    write_table(summary, OUT_TABLE)

    print(f"Forecasts generated for {summary.shape[0]} products.")
    print(f"Saved to business_agent_analytics.{OUT_TABLE}\n")
    print("Top 10 products by 90-day forecasted demand:")
    print(summary.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
