"""
Tata Motors module — step 6: forecasts of Tata's monthly domestic wholesale (PV, CV) and EVs, 3/6/9/12
months ahead, with ranges sized from the method's own past errors.

Method (chosen by a back-test, see CLAUDE.md "Step 6"): the AVERAGE of three simple forecasts
  same month last year    y[t+k-12]
  exponential smoothing   Holt-Winters on log units from July 2021 (after COVID), damped trend, monthly seasons
  level x seasonality     the last 6 months' seasonally adjusted level x each month's seasonal factor (factors
                          from a 2x12 centred average, COVID months left out)
Back-test (start months Sep 2023 - Sep 2025, totals of the next 3/6/9/12 months): average error PV 7.6%, CV 7.2%,
EV 18.3%, vs 8.0 / 7.7 / 19.0% for 'same month last year' alone. Tested and REJECTED: a Diwali-timing driver
(no gain, festive months slightly worse), trend regressions (extrapolate past growth: 13-66% error).

Gaps (Jan 2017 and the 'incomplete' months) are filled by log-linear interpolation for FITTING only; they are
never scored.

Ranges (80%): forecast x/÷ exp(q), q = the 80th percentile of |log(actual / forecast)| over ALL back-test start
months, per horizon (totals) and per band of months ahead (single months). SYMMETRIC on purpose: the GST cut on
cars (22 Sep 2025) lifted PV from ~40k to 60k+ a month in one step and every method under-forecast the year after
(errors up to 30%); raw percentiles would tilt every future range upwards as if another cut were coming. Width
includes that experience (PV 12 months ±17% vs ±5% from normal years only). 'range_hit_pct' = share of later
start months (from Sep 2024) inside a range sized from earlier ones only: 25-60%, because the jump came after
them; kept as a reminder that one-off policy changes are not predictable.

Tables written to tata_market (rebuilt each run, after analysis.py):
  forecast_monthly    measure, month, forecast, low, high (80%), months_ahead, made_from (last actual month)
  forecast_totals     measure, horizon_months, first_month, last_month, forecast, low, high
  forecast_health     measure, month, forecast made one month earlier, low, high, actual, error_pct, inside_range,
                      source: 'live' (from forecast_log.csv, as first published) or 'replay' (the back-test start one
                      month earlier: the same method, run as if standing then; used until live months exist)
  forecast_health_summary  measure, status (on track / watch / problem), last month's error, average error of the
                      last 6 months against the method's usual one-month error (watch above 1.5x, problem above 2x),
                      months inside the range, one_way = 'too low' / 'too high' when all 6 errors point the same way
                      (also 'watch': a forecast that keeps missing in one direction needs a look)
  forecast_backtest   measure, method, horizon_months, start_months, avg_error_pct, bias_pct, worst_error_pct,
                      range_pct (± width of the 80% range), range_hit_pct (method 'average of three' only)
  forecast_track      every replayed forecast and what happened, both methods: measure, method, horizon_months
                      (1 = the next month alone; 3/6/9/12 = the total of the next months), made_from (last month
                      known), first_month, last_month, forecast, actual, error_pct (+ = too high)
  forecast_accuracy   from forecast_track, per measure, method, horizon and period ('All' or the financial year of
                      the first forecast month): forecasts, mape (average % miss), mae (average miss in vehicles),
                      rmse (root mean square miss: big misses count more), bias_pct (average signed % miss),
                      too_high (how many were above the actual)
"""

import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from statsmodels.tsa.holtwinters import ExponentialSmoothing  # noqa: E402

from common import RAW_DIR  # noqa: E402  (also puts business_agent on sys.path and loads .env)
from db import get_engine, read_sql  # noqa: E402

SCHEMA = "tata_market"
MEASURES = ("pv_domestic", "cv_domestic", "ev_total")
COUNTS = ("verified", "single", "conflict", "derived")
HORIZONS = (3, 6, 9, 12)
FIRST_ORIGIN = pd.Period("2023-09", "M")          # first back-test start month
SPLIT_ORIGIN = pd.Period("2024-09", "M")          # range check: percentiles from earlier starts, tested on these
POST_COVID = pd.Period("2021-07", "M")
COVID = (pd.Period("2020-03", "M"), pd.Period("2021-06", "M"))
BANDS = {1: "1-3", 2: "1-3", 3: "1-3", 4: "4-6", 5: "4-6", 6: "4-6", 7: "7-9", 8: "7-9", 9: "7-9"}
COVERAGE = 0.80
LOG = RAW_DIR / "extracted" / "forecast_log.csv"     # every forecast as first published (survives database rebuilds)
RECENT = 6                                          # months the health check looks at
WATCH, PROBLEM = 1.5, 2.0                           # x the usual one-month error


def series(measure):
    d = read_sql(f"SELECT month, units, status FROM {SCHEMA}.wholesale_monthly WHERE symbol = 'TATA' "
                 "AND measure = :m ORDER BY month", params={"m": measure}, parse_dates=["month"]).set_index("month")
    s = d.units.where(d.status.isin(COUNTS)).astype(float)
    s.index = s.index.to_period("M")
    return s[s.first_valid_index():s.last_valid_index()]


def fill(s):
    """Training copy: gaps filled by log-linear interpolation."""
    return np.exp(np.log(s.clip(lower=1)).interpolate(limit_direction="both"))


def same_month_last_year(train, h):
    return np.array([train[train.index[-1] + k - 12] for k in range(1, h + 1)])


def exp_smoothing(train, h):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = ExponentialSmoothing(np.log(train[POST_COVID:]).values, trend="add", damped_trend=True,
                                   seasonal="add", seasonal_periods=12).fit()
    return np.exp(fit.forecast(h))


def seasonal_factors(train):
    trend = train.rolling(12, center=True).mean().rolling(2).mean().shift(-1)
    ratio = (train / trend).dropna()
    ratio = ratio[(ratio.index < COVID[0]) | (ratio.index > COVID[1])]
    f = ratio.groupby(ratio.index.month).mean()
    return f / f.mean()


def level_x_seasonality(train, h, k=6):
    f = seasonal_factors(train)
    level = (train[-k:] / f.reindex(train.index[-k:].month).values).mean()
    future = pd.period_range(train.index[-1] + 1, periods=h, freq="M")
    return level * f.reindex(future.month).values


def average_of_three(train, h):
    return (same_month_last_year(train, h) + exp_smoothing(train, h) + level_x_seasonality(train, h)) / 3


METHODS = {"average of three": average_of_three, "same month last year": same_month_last_year}


def backtest(s):
    """One row per method, start month and horizon (totals), plus single-month rows (horizon_months 0)."""
    filled, rows = fill(s), []
    for origin in pd.period_range(FIRST_ORIGIN, s.index[-1] - 1, freq="M"):   # totals only where all their months exist
        train = filled[:origin]
        for name, method in METHODS.items():
            pred = method(train, 12)
            for h in HORIZONS:
                actual = s[origin + 1:origin + h]
                if len(actual) == h and actual.notna().all():
                    rows.append({"method": name, "origin": origin, "horizon_months": h,
                                 "actual": actual.sum(), "forecast": pred[:h].sum()})
            for k in range(1, 13):
                a = s.get(origin + k)
                if a is not None and pd.notna(a) and a > 0:
                    rows.append({"method": name, "origin": origin, "horizon_months": 0, "months_ahead": k,
                                 "actual": a, "forecast": pred[k - 1]})
    b = pd.DataFrame(rows)
    b["log_ratio"] = np.log(b.actual / b.forecast)
    b["error_pct"] = 100 * (b.forecast - b.actual) / b.actual
    b["band"] = b.months_ahead.map(BANDS).fillna("10-12")
    return b


def ranges(b):
    """{key: (low, high) multipliers}, symmetric in log terms, per horizon (totals) and per band (single months)."""
    out = {}
    for key, g in list(b[b.horizon_months > 0].groupby("horizon_months")) + list(b[b.horizon_months == 0].groupby("band")):
        q = g.log_ratio.abs().quantile(COVERAGE)
        out[key] = (np.exp(-q), np.exp(q))
    return out


def range_hit(b):
    """Share of later start months whose actual total fell inside a range sized from earlier start months."""
    early, late = b[b.origin < SPLIT_ORIGIN], b[b.origin >= SPLIT_ORIGIN]
    hits = {}
    for h in HORIZONS:
        e, l_ = early[early.horizon_months == h], late[late.horizon_months == h]
        if len(e) < 5 or l_.empty:
            continue
        q = e.log_ratio.abs().quantile(COVERAGE)
        hits[h] = 100 * (l_.log_ratio.abs() <= q).mean()
    return hits


def update_log(monthly):
    """Add this run's forecasts to the log; a month already forecast from the same last month keeps its first value."""
    new = monthly.assign(logged_at=pd.Timestamp.now().floor("s"))
    for col in ("month", "made_from"):
        new[col] = pd.to_datetime(new[col]).dt.strftime("%Y-%m")
    log = pd.concat([pd.read_csv(LOG), new], ignore_index=True) if LOG.exists() else new
    log = log.drop_duplicates(["measure", "made_from", "month"], keep="first")
    log.to_csv(LOG, index=False)
    return log


def health(measure, s, b, mult, log):
    """One-month-ahead forecasts against what happened: live from the log, else replayed from the back-test."""
    one = b[(b.method == "average of three") & (b.horizon_months == 0) & (b.months_ahead == 1)]
    lo, hi = mult["1-3"]
    rows = {}
    for x in one.itertuples():
        m = x.origin + 1
        rows[m] = {"forecast": x.forecast, "low": x.forecast * lo, "high": x.forecast * hi, "source": "replay"}
    live = log[(log.measure == measure) & (log.months_ahead == 1)]
    for x in live.itertuples():
        rows[pd.Period(x.month, "M")] = {"forecast": x.forecast, "low": x.low, "high": x.high, "source": "live"}
    out = []
    for m, r in sorted(rows.items()):
        actual = s.get(m)
        if actual is None or pd.isna(actual) or actual <= 0:
            continue
        out.append({"measure": measure, "month": m.to_timestamp().date(), **r, "actual": actual,
                    "error_pct": 100 * (r["forecast"] - actual) / actual,
                    "inside_range": bool(r["low"] <= actual <= r["high"])})
    h = pd.DataFrame(out)
    typical = one.error_pct.abs().mean()
    recent = h.tail(RECENT)
    avg, inside = recent.error_pct.abs().mean(), int(recent.inside_range.sum())
    status = "on track" if avg <= WATCH * typical else ("watch" if avg <= PROBLEM * typical else "problem")
    signs = set(recent.error_pct.gt(0))
    one_way = ("too high" if True in signs else "too low") if len(signs) == 1 and len(recent) == RECENT else None
    if status == "on track" and (inside < len(recent) / 2 or one_way):
        status = "watch"                                   # fine on average, but often outside the range or one-sided
    last = h.iloc[-1]
    summary = pd.DataFrame([{"measure": measure, "status": status, "last_month": last.month,
                             "last_error_pct": last.error_pct, "avg_error_recent": avg, "typical_error": typical,
                             "inside_recent": inside, "months_recent": len(recent), "one_way": one_way,
                             "live_months": int((h.source == "live").sum())}])
    return h, summary


def fy_label(period):
    return f"FY{(period.year + (period.month >= 4)) % 100:02d}"


def track(measure, b):
    """Every replayed forecast with its outcome: the next month alone (horizon 1) and the 3/6/9/12-month totals."""
    one = b[(b.horizon_months == 0) & (b.months_ahead == 1)].assign(horizon_months=1)
    tot = b[b.horizon_months > 0]
    t = pd.concat([one, tot], ignore_index=True)
    first = t.origin + 1
    last = [o + h for o, h in zip(t.origin, t.horizon_months)]
    return pd.DataFrame({"measure": measure, "method": t.method, "horizon_months": t.horizon_months.astype(int),
                         "made_from": t.origin.dt.to_timestamp().dt.date, "first_month": first.dt.to_timestamp().dt.date,
                         "last_month": [p.to_timestamp().date() for p in last], "fy": first.map(fy_label),
                         "forecast": t.forecast.round(), "actual": t.actual, "error_pct": t.error_pct})


def accuracy(tr):
    """MAPE, MAE, RMSE and bias per method and horizon, over all forecasts and per financial year."""
    rows = []
    for period, part in [("All", tr)] + list(tr.groupby("fy")):
        for (measure, method, h), g in part.groupby(["measure", "method", "horizon_months"]):
            miss = g.forecast - g.actual
            rows.append({"measure": measure, "method": method, "horizon_months": h, "period": period,
                         "forecasts": len(g), "mape": g.error_pct.abs().mean(), "mae": miss.abs().mean(),
                         "rmse": float(np.sqrt((miss ** 2).mean())), "bias_pct": g.error_pct.mean(),
                         "too_high": int((miss > 0).sum())})
    return pd.DataFrame(rows)


def run(measure):
    s = series(measure)
    b = backtest(s)
    chosen = b[b.method == "average of three"]
    mult, hits = ranges(chosen), range_hit(chosen)
    last = s.index[-1]
    pred = average_of_three(fill(s), 12)
    months = pd.period_range(last + 1, periods=12, freq="M")
    monthly = pd.DataFrame({"measure": measure, "month": months.to_timestamp().date, "forecast": pred,
                            "months_ahead": range(1, 13), "made_from": last.to_timestamp().date()})
    monthly["band"] = monthly.months_ahead.map(BANDS).fillna("10-12")
    monthly["low"] = monthly.forecast * monthly.band.map(lambda x: mult[x][0])
    monthly["high"] = monthly.forecast * monthly.band.map(lambda x: mult[x][1])
    totals = pd.DataFrame([{"measure": measure, "horizon_months": h, "first_month": months[0].to_timestamp().date(),
                            "last_month": months[h - 1].to_timestamp().date(), "forecast": pred[:h].sum(),
                            "low": pred[:h].sum() * mult[h][0], "high": pred[:h].sum() * mult[h][1]}
                           for h in HORIZONS])
    summary = (b[b.horizon_months > 0].groupby(["method", "horizon_months"])
               .agg(start_months=("origin", "nunique"), avg_error_pct=("error_pct", lambda e: e.abs().mean()),
                    bias_pct=("error_pct", "mean"), worst_error_pct=("error_pct", lambda e: e.abs().max()))
               .reset_index())
    summary["range_hit_pct"] = [hits.get(h) if m == "average of three" else None
                                for m, h in zip(summary.method, summary.horizon_months)]
    summary["range_pct"] = [100 * (mult[h][1] - 1) if m == "average of three" else None
                            for m, h in zip(summary.method, summary.horizon_months)]
    summary.insert(0, "measure", measure)
    for col in ("forecast", "low", "high"):
        monthly[col] = monthly[col].round()
        totals[col] = totals[col].round()
    monthly = monthly.drop(columns="band")
    h, hs = health(measure, s, b, mult, update_log(monthly))
    return monthly, totals, summary, h, hs, track(measure, b)


def main():
    parts = [run(m) for m in MEASURES]
    out = {"forecast_monthly": pd.concat([p[0] for p in parts], ignore_index=True),
           "forecast_totals": pd.concat([p[1] for p in parts], ignore_index=True),
           "forecast_backtest": pd.concat([p[2] for p in parts], ignore_index=True),
           "forecast_health": pd.concat([p[3] for p in parts], ignore_index=True),
           "forecast_health_summary": pd.concat([p[4] for p in parts], ignore_index=True),
           "forecast_track": pd.concat([p[5] for p in parts], ignore_index=True)}
    out["forecast_accuracy"] = accuracy(out["forecast_track"])
    with get_engine().begin() as conn:
        for name, df in out.items():
            df.to_sql(name, conn, schema=SCHEMA, if_exists="replace", index=False)
    for name, df in out.items():
        print(f"  {SCHEMA}.{name}: {len(df):,} rows")
    bt = out["forecast_backtest"]
    print(bt[bt.method == "average of three"].round(1).to_string(index=False))
    print(out["forecast_totals"].to_string(index=False))


if __name__ == "__main__":
    main()
