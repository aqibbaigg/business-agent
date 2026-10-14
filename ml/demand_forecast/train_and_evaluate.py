"""
Business Agent — Demand Forecasting
Model Training & Walk-Forward Backtesting

Plan's stated strategy (Section 9): establish a simple baseline first, then
compare XGBoost/LightGBM against it, and select based on back-tested
performance rather than complexity.

Evaluation (Section 21): MAE, RMSE, MAPE — reported per-fold via walk-forward
validation (never a random split — that would leak future weeks into training).

Likely ranges: the walk-forward folds score one week ahead with the real lags
known. The live forecast runs 12 weeks ahead, feeding its own predictions back
in, so its error grows with the horizon. recursive_backtest() therefore re-runs
that exact recursion (generate_forecast.forecast_product) from INTERVAL_ORIGINS
past start weeks, each with the chosen model trained only on the weeks before
it, and records how far real sales landed from the forecast. The quantiles of
that error become the forecast's likely range; their hit rate is checked on
start weeks left out of the sizing (interval_coverage).
"""

import pandas as pd
import numpy as np
import json
import joblib
from lightgbm import LGBMRegressor
from xgboost import XGBRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from db import read_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

MODEL_DIR = "../../models"
REPORT_PATH = "../../reports/demand_forecast_evaluation.json"

TARGET = "quantity"
# Same-week outcomes (derived from the quantity being predicted) are never features
DROP_COLS = ["product_id", "week_start", "quantity", "net_sales", "est_min_gross_profit"]
N_BACKTEST_FOLDS = SETTINGS["demand_forecast"]["backtest_folds"]
FOLD_SIZE_WEEKS = SETTINGS["demand_forecast"]["fold_size_weeks"]
HORIZON_WEEKS = SETTINGS["demand_forecast"]["horizon_weeks"]
INTERVAL_LEVEL = SETTINGS["demand_forecast"]["interval_level"]
INTERVAL_ORIGINS = SETTINGS["demand_forecast"]["interval_origins"]

MODEL_BUILDERS = {
    "lightgbm": lambda: LGBMRegressor(n_estimators=300, max_depth=6, learning_rate=0.05,
                                      min_child_samples=10, verbosity=-1, random_state=42),
    "xgboost": lambda: XGBRegressor(n_estimators=300, max_depth=6, learning_rate=0.05,
                                    random_state=42, verbosity=0),
}


def load_features():
    df = read_table("demand_features", parse_dates=["week_start"])
    df = df.sort_values(["week_start", "product_id"]).reset_index(drop=True)
    return df


def get_feature_cols(df):
    return [c for c in df.columns if c not in DROP_COLS]


def mape(y_true, y_pred):
    mask = y_true > 0  # MAPE undefined at zero actuals; report on non-zero-demand weeks
    if mask.sum() == 0:
        return np.nan
    return np.mean(np.abs((y_true[mask] - y_pred[mask]) / y_true[mask])) * 100


def seasonal_naive_forecast(train_df, test_df):
    """Baseline: predict this week's demand = same product's demand 1 week ago (lag_1)."""
    return test_df["lag_1"].fillna(0).values


def moving_average_forecast(test_df):
    """Baseline: predict = trailing 4-week rolling mean."""
    return test_df["roll_mean_4"].fillna(0).values


def walk_forward_backtest(df, feature_cols, model_builder, model_name):
    weeks = sorted(df.week_start.unique())
    fold_metrics = []

    for fold in range(N_BACKTEST_FOLDS):
        test_end_idx = len(weeks) - fold * FOLD_SIZE_WEEKS
        test_start_idx = test_end_idx - FOLD_SIZE_WEEKS
        if test_start_idx <= 12:  # need enough training history
            break

        train_weeks = weeks[:test_start_idx]
        test_weeks = weeks[test_start_idx:test_end_idx]

        train = df[df.week_start.isin(train_weeks)]
        test = df[df.week_start.isin(test_weeks)]

        X_train, y_train = train[feature_cols], train[TARGET]
        X_test, y_test = test[feature_cols], test[TARGET]

        if model_name == "seasonal_naive":
            preds = seasonal_naive_forecast(train, test)
        elif model_name == "moving_average":
            preds = moving_average_forecast(test)
        else:
            model = model_builder()
            model.fit(X_train, y_train)
            preds = model.predict(X_test)
            preds = np.clip(preds, 0, None)  # demand can't be negative

        mae = mean_absolute_error(y_test, preds)
        rmse = np.sqrt(mean_squared_error(y_test, preds))
        mape_val = mape(y_test.values, preds)

        fold_metrics.append({
            "fold": fold,
            "test_weeks": [str(w.date()) for w in test_weeks],
            "mae": round(mae, 3),
            "rmse": round(rmse, 3),
            "mape_pct": round(mape_val, 2) if not np.isnan(mape_val) else None,
        })

    avg = {
        "model": model_name,
        "avg_mae": round(np.mean([f["mae"] for f in fold_metrics]), 3),
        "avg_rmse": round(np.mean([f["rmse"] for f in fold_metrics]), 3),
        "avg_mape_pct": round(
            np.nanmean([f["mape_pct"] for f in fold_metrics if f["mape_pct"] is not None]), 2
        ),
        "folds": fold_metrics,
    }
    return avg


def recursive_backtest(df, feature_cols, model_name, planned=False):
    """Re-run the live 12-week forecast from past start weeks; one row per product, start week and
    horizon (each single week ahead, and the 7/30/90-day totals) with the forecast and what really sold.
    planned=True: the forecast is told the real promotions and discount of the weeks it forecasts, as when a
    shop has planned them (this sizes the ranges of the Forecast page's what-if box)."""
    from generate_forecast import (HORIZONS, RECENT_WEEKS, USUAL_LEVEL_COLS, forecast_product,  # the live recursion
                                   seller_bands)

    weeks = sorted(df.week_start.unique())
    starts = [len(weeks) - HORIZON_WEEKS - k * FOLD_SIZE_WEEKS for k in range(INTERVAL_ORIGINS)]
    starts = [s for s in starts if s > 12]                       # enough history to train on
    rows = []
    for s in starts:
        train = df[df.week_start < weeks[s]].sort_values(["product_id", "week_start"])
        ahead = df[df.week_start.isin(weeks[s:s + HORIZON_WEEKS])].sort_values(["product_id", "week_start"])
        model = MODEL_BUILDERS[model_name]() if model_name in MODEL_BUILDERS else None
        if model is not None:
            model.fit(train[feature_cols], train[TARGET])
        future = {pid: g for pid, g in ahead.groupby("product_id")}
        histories = {pid: h.reset_index(drop=True) for pid, h in train.groupby("product_id") if len(h) >= 12}
        bands = seller_bands({pid: h[TARGET].tail(RECENT_WEEKS).mean() for pid, h in histories.items()})
        for pid, hist in histories.items():
            g = future.get(pid)
            if g is None or len(g) < HORIZON_WEEKS:
                continue
            sold = g[TARGET].values
            plan = ({c: dict(zip(g.week_start, g[c])) for c in USUAL_LEVEL_COLS if c in g} if planned else None)
            fc = [f["forecast_qty"] for f in
                  forecast_product(pid, hist, model, None if model is not None else model_name, feature_cols, plan)]
            base = {"start": str(pd.Timestamp(weeks[s]).date()), "product_id": pid, "band": bands[pid]}
            rows += [{**base, "kind": "week", "h": str(i + 1), "forecast": fc[i], "actual": float(sold[i])}
                     for i in range(HORIZON_WEEKS)]
            rows += [{**base, "kind": "total", "h": name, "forecast": sum(fc[:n]), "actual": float(sold[:n].sum())}
                     for name, n in HORIZONS.items()]
    return pd.DataFrame(rows)


def interval_quantiles(samples, level=INTERVAL_LEVEL):
    """{kind: {horizon: {band: [lo, hi]}}}: the middle `level` of log((actual + 1) / (forecast + 1))."""
    tail = (1 - level) / 2
    s = samples.assign(r=np.log((samples.actual + 1) / (samples.forecast + 1)))
    q = {}
    for (kind, h, band), g in s.groupby(["kind", "h", "band"]):
        q.setdefault(kind, {}).setdefault(h, {})[band] = [round(float(g.r.quantile(tail)), 4),
                                                          round(float(g.r.quantile(1 - tail)), 4)]
    return q


def interval_coverage(samples, level=INTERVAL_LEVEL):
    """Honest hit rate of the ranges: size them without one start week, test on that start week, repeat."""
    from generate_forecast import apply_range
    hits = {}
    for start in samples.start.unique():
        q = interval_quantiles(samples[samples.start != start], level)
        for row in samples[(samples.start == start) & (samples.kind == "total")].itertuples():
            lo, hi = apply_range(row.forecast, q["total"][row.h][row.band])
            hits.setdefault(row.h, []).append(lo <= row.actual <= hi)
    return {h: round(float(np.mean(v)), 3) for h, v in hits.items()}


def total_error(samples):
    """{horizon: average units the 7/30/90-day total missed by} over every product and start week."""
    tot = samples[samples.kind == "total"]
    return {h: round(float((g.forecast - g.actual).abs().mean()), 1) for h, g in tot.groupby("h", sort=False)}


def main():
    df = load_features()
    feature_cols = get_feature_cols(df)
    print(f"Training on {len(feature_cols)} features, {df.product_id.nunique()} products, "
          f"{df.week_start.nunique()} weeks\n")

    results = {}

    print("Backtesting: Seasonal Naive (baseline)...")
    results["seasonal_naive"] = walk_forward_backtest(df, feature_cols, None, "seasonal_naive")

    print("Backtesting: Moving Average (baseline)...")
    results["moving_average"] = walk_forward_backtest(df, feature_cols, None, "moving_average")

    print("Backtesting: LightGBM...")
    results["lightgbm"] = walk_forward_backtest(df, feature_cols, MODEL_BUILDERS["lightgbm"], "lightgbm")

    print("Backtesting: XGBoost...")
    results["xgboost"] = walk_forward_backtest(df, feature_cols, MODEL_BUILDERS["xgboost"], "xgboost")

    print("\n=== Model Comparison (avg across backtest folds) ===")
    print(f"{'Model':<18}{'MAE':>10}{'RMSE':>10}{'MAPE %':>10}")
    for name, r in results.items():
        print(f"{name:<18}{r['avg_mae']:>10}{r['avg_rmse']:>10}{r['avg_mape_pct']:>10}")

    best_model_name = min(results, key=lambda k: results[k]["avg_mae"])
    print(f"\nBest model by MAE: {best_model_name}")

    # Likely ranges: re-run the 12-week forecast from past start weeks and measure its real error
    print(f"\nMeasuring likely ranges: the 12-week forecast re-run from {INTERVAL_ORIGINS} past start weeks...")
    samples = recursive_backtest(df, feature_cols, best_model_name)
    intervals = None
    if len(samples) and samples.start.nunique() >= 2:
        intervals = {"level": INTERVAL_LEVEL, "quantiles": interval_quantiles(samples),
                     "coverage": interval_coverage(samples), "total_error": total_error(samples),
                     "start_weeks": sorted(samples.start.unique()),
                     "products": int(samples.product_id.nunique()),
                     "method": "quantiles of log((actual + 1) / (forecast + 1)) from the recursive backtest, "
                               "per week ahead and per horizon total, slower and faster sellers separately"}
        print(f"  {len(samples):,} forecast-vs-actual cases from start weeks {', '.join(intervals['start_weeks'])}")
        print(f"  {INTERVAL_LEVEL:.0%} range hit rate on start weeks left out of the sizing: "
              + ", ".join(f"{h} {v:.0%}" for h, v in intervals["coverage"].items()))
        # ranges for a confirmed plan (Forecast page what-if): promotions and discount known ahead
        known = recursive_backtest(df, feature_cols, best_model_name, planned=True)
        intervals["quantiles_planned"] = interval_quantiles(known)
        intervals["coverage_planned"] = interval_coverage(known)
        intervals["total_error_planned"] = total_error(known)
        print("  with promotions and discount planned: hit rate "
              + ", ".join(f"{h} {v:.0%}" for h, v in intervals["coverage_planned"].items()))
    else:
        print("  Not enough history for at least two start weeks; forecasts will have no ranges.")

    # Save evaluation report
    import os
    os.makedirs("../../reports", exist_ok=True)
    with open(REPORT_PATH, "w") as f:
        json.dump({"results": results, "selected_model": best_model_name,
                   "intervals": {k: v for k, v in (intervals or {}).items() if not k.startswith("quantiles")} or None},
                  f, indent=2)
    print(f"Evaluation report saved to {REPORT_PATH}")

    # Train the selected model on ALL data and save it for forecasting
    if best_model_name in MODEL_BUILDERS:
        os.makedirs(MODEL_DIR, exist_ok=True)
        X_all, y_all = df[feature_cols], df[TARGET]
        final_model = MODEL_BUILDERS[best_model_name]()
        final_model.fit(X_all, y_all)
        joblib.dump({"model": final_model, "feature_cols": feature_cols, "intervals": intervals},
                    f"{MODEL_DIR}/demand_forecast_model.pkl")
        print(f"Final {best_model_name} model retrained on full history and saved to "
              f"{MODEL_DIR}/demand_forecast_model.pkl")
    else:
        # A baseline beat both ML models on this run. Still save a bundle
        # (model=None + which baseline method) so generate_forecast.py has
        # something current to load — otherwise it would silently fall back
        # to whatever stale .pkl (possibly trained on a completely different
        # dataset/feature set) happens to be sitting on disk from a previous
        # run, which is a worse failure mode than an honest baseline.
        os.makedirs(MODEL_DIR, exist_ok=True)
        joblib.dump(
            {"model": None, "baseline_method": best_model_name, "feature_cols": feature_cols,
             "intervals": intervals},
            f"{MODEL_DIR}/demand_forecast_model.pkl",
        )
        print(f"A baseline ({best_model_name}) outperformed both ML models — investigate "
              "feature set before deploying an ML model (this is expected/fine at the "
              "prototype stage; flagging per plan's 'select based on backtested performance, "
              "not complexity' principle). Saved a baseline-forecast bundle so "
              "generate_forecast.py still produces honest, non-stale forecasts.")


if __name__ == "__main__":
    main()
