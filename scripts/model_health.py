"""
Business Agent — Model Health

Runs after the models (run_full_pipeline.py). For each learned model it answers four questions in plain terms:

  1. Is it better than a simple rule?      forecast: units off per week vs "repeat last week";
                                           churn: how much better than picking households at random
  2. Are its ranges / chances honest?      forecast: share of real totals inside the 80% ranges (target 80%);
                                           churn: expected leavers vs the rate seen in training
  3. Is today's data like what it learned from?
       Per input: PSI (population stability index, 10 bins cut on the training data) and the share of rows
       outside the training range. Tested before adding: 20 random halves of the churn training data never
       flagged (largest PSI 0.04); the Step 1 tenure bug (scoring tenure without its cap) was flagged at once
       (PSI 2.7, 88% of households outside the training range). Some differences are expected by design (the
       forecast's calendar moves past the weeks it learned from; future weeks use usual-level promotions and
       the forecast's own smoother history) and carry a note; an input outside the training range is still
       flagged unless it is a calendar input.
  4. How fresh is it?                      the data it was trained on and the date it scores from

Writes model_health_checks and model_input_drift (analytics schema) and appends the headline numbers to
reports/model_health_history.jsonl, so a later run can be compared with this one. A module the loaded dataset
can't support is left out. Nothing here changes a model or its results.
"""

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db import read_table, table_exists, write_table  # noqa: E402
from settings import SETTINGS  # noqa: E402

REPORTS, MODELS = ROOT / "reports", ROOT / "models"
HISTORY = REPORTS / "model_health_history.jsonl"
CHECKS_TABLE, DRIFT_TABLE = "model_health_checks", "model_input_drift"

BINS, EPS = 10, 1e-4
SOMEWHAT, VERY = 0.10, 0.25          # PSI rules of thumb: below 0.10 the same, above 0.25 very different
OUTSIDE = 0.05                       # more than 5% of rows outside the training range: outside what it learned
RANGE_OK, RANGE_WATCH = 0.05, 0.10   # range hit rate within 5 / 10 points of its level
STATUS_ORDER = {"PROBLEM": 0, "WATCH": 1, "GOOD": 2, "INFO": 3}

CALENDAR = {"year", "month", "quarter", "week_index"}
USUAL_NOTE = "future weeks use the product's usual level (its 12-week average), smoother than real weeks"
FORECAST_NOTES = {**{c: "the calendar moves past the weeks it learned from" for c in CALENDAR},
                  **{c: USUAL_NOTE for c in ("display_stores", "mailer_stores", "avg_discount_pct")}}
RECURSIVE_NOTE = "built from the forecast's own earlier weeks, which are smoother than real sales"
CHURN_NOTES = {"tenure_days": "capped at the longest tenure seen in training, so most households sit at the cap"}


# ------------------------------------------------------------------ drift
def psi(train, now):
    """Population stability index of `now` against `train`: 10 bins cut at the training deciles, or one bin per
    value (plus "anything else") when the input has 10 or fewer distinct values."""
    e = pd.Series(train, dtype=float).dropna()
    a = pd.Series(now, dtype=float).dropna()
    if e.empty or a.empty:
        return 0.0
    values = np.unique(e)
    if len(values) <= BINS:
        ep = np.array([(e == v).mean() for v in values] + [0.0])
        ap = np.array([(a == v).mean() for v in values] + [float((~a.isin(values)).mean())])
    else:
        edges = np.unique(np.quantile(e, np.linspace(0, 1, BINS + 1)))
        edges[0], edges[-1] = -np.inf, np.inf
        ep = np.histogram(e, edges)[0] / len(e)
        ap = np.histogram(a, edges)[0] / len(a)
    ep, ap = np.clip(ep, EPS, None), np.clip(ap, EPS, None)
    return float(np.sum((ap - ep) * np.log(ap / ep)))


def outside_share(train, now):
    """Share of `now` rows below the training minimum or above the training maximum."""
    e = pd.Series(train, dtype=float).dropna()
    a = pd.Series(now, dtype=float).dropna()
    if e.empty or a.empty:
        return 0.0
    return float(((a < e.min()) | (a > e.max())).mean())


def verdict(p, out, note, calendar=False):
    """(how different, status) for one input. A note (expected by design) softens a different distribution;
    being outside the training range is only expected for calendar inputs."""
    if out > OUTSIDE:
        return "Outside what it learned", "INFO" if calendar else "PROBLEM"
    label = "Very different" if p > VERY else "Somewhat different" if p > SOMEWHAT else "Same"
    if label == "Same":
        return label, "GOOD"
    if note:
        return label, "INFO"
    return label, "WATCH" if label == "Very different" else "GOOD"


def drift(model, train, now, cols, importance, notes):
    rows = []
    for col in cols:
        p, out = psi(train[col], now[col]), outside_share(train[col], now[col])
        note = notes.get(col, "")
        label, status = verdict(p, out, note, calendar=col in CALENDAR and model == "Demand forecast")
        rows.append({"model": model, "input": col, "psi": round(p, 3), "outside_range_share": round(out, 4),
                     "importance_share": round(float(importance.get(col, 0.0)), 4), "difference": label,
                     "status": status, "note": note if status == "INFO" else ""})
    return pd.DataFrame(rows)


def inputs_check(model, d):
    problem = d[d.status == "PROBLEM"]
    watch = d[d.status == "WATCH"]
    expected = d[d.status == "INFO"]
    if len(problem):
        status = "PROBLEM"
        detail = (f"outside what it learned: {', '.join(problem.input)}. Scores for these inputs are guesses; "
                  "check how they are built before trusting the results")
    elif len(watch):
        status = "WATCH"
        detail = f"very different from training: {', '.join(watch.input)}"
    else:
        status = "GOOD"
        detail = "no unexpected differences" + (f"; {len(expected)} expected by design (see the notes)"
                                                  if len(expected) else "")
    same = int((d.difference == "Same").sum())
    return check(model, "Today's data", "Inputs look like what it learned from", f"{same} of {len(d)} the same",
                 "no unexpected differences", status, detail)


# ------------------------------------------------------------------ helpers
def check(model, area, name, value, target, status, detail=""):
    return {"model": model, "area": area, "check": name, "value": value, "target": target, "status": status,
            "detail": detail}


def read_json(name):
    path = REPORTS / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def module_blocked(module):
    rep = read_json("loaded_dataset.json") or {}
    v = rep.get("modules", {}).get(module)
    status = v if isinstance(v, str) else (v or {}).get("status")
    return status == "BLOCKED"


def load_generate_forecast():
    path = ROOT / "ml" / "demand_forecast" / "generate_forecast.py"
    spec = importlib.util.spec_from_file_location("generate_forecast_for_health", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InputRecorder:
    """Wraps the forecast model and keeps every input row it is asked about (the real future inputs)."""
    def __init__(self, model):
        self.model, self.rows = model, []

    def predict(self, X):
        self.rows.append(X.iloc[0])
        return self.model.predict(X)


# ------------------------------------------------------------------ demand forecast
def forecast_health():
    model_name = "Demand forecast"
    ev = read_json("demand_forecast_evaluation.json")
    if module_blocked("demand_forecast") or ev is None or not table_exists("demand_features") \
            or not (MODELS / "demand_forecast_model.pkl").exists():
        return [], pd.DataFrame(), None
    res, chosen = ev["results"], ev["selected_model"]
    rule = "seasonal_naive"
    checks = []
    err, rule_err = res[chosen]["avg_mae"], res[rule]["avg_mae"]
    gain = (rule_err - err) / rule_err if rule_err else 0.0
    if chosen == rule or chosen not in ("lightgbm", "xgboost"):
        checks.append(check(model_name, "Accuracy", "Better than a simple rule", f"{err:.1f} units off per week",
                            f"below {rule_err:.1f} (repeat last week)", "WATCH",
                            "a simple rule was the most accurate this run, so it is used instead of a learned model"))
    else:
        checks.append(check(model_name, "Accuracy", "Better than a simple rule",
                            f"{err:.1f} units off per week", f"below {rule_err:.1f} (repeat last week)",
                            "GOOD" if gain >= 0.10 else "WATCH" if gain > 0 else "PROBLEM",
                            f"{gain:.0%} fewer units off than repeating last week's sales"))
    folds = sorted(res[chosen]["folds"], key=lambda f: f["test_weeks"][0])
    rule_folds = {f["test_weeks"][0]: f["mae"] for f in res[rule]["folds"]}
    latest = folds[-1]
    latest_gain = (rule_folds[latest["test_weeks"][0]] - latest["mae"]) / rule_folds[latest["test_weeks"][0]]
    checks.append(check(model_name, "Accuracy", "Still better in the latest test weeks",
                        f"{latest['mae']:.1f} vs {rule_folds[latest['test_weeks'][0]]:.1f} for the rule",
                        "at least half its usual gain", "GOOD" if latest_gain >= gain / 2 else "WATCH",
                        f"weeks from {latest['test_weeks'][0]}: {latest_gain:.0%} fewer units off than the rule "
                        f"(usual gain {gain:.0%})"))
    iv = ev.get("intervals") or {}
    cov, level = iv.get("coverage") or {}, iv.get("level", SETTINGS["demand_forecast"]["interval_level"])
    if cov:
        worst = max(abs(v - level) for v in cov.values())
        checks.append(check(model_name, "Ranges", "Likely ranges catch what they promise",
                            " · ".join(f"{h.replace('d', '-day')} {v:.0%}" for h, v in cov.items()),
                            f"about {level:.0%}",
                            "GOOD" if worst <= RANGE_OK else "WATCH" if worst <= RANGE_WATCH else "PROBLEM",
                            f"share of real totals inside the {level:.0%} range when the forecast was re-run from "
                            f"past weeks it never saw"))
    feats = read_table("demand_features", parse_dates=["week_start"]).sort_values(["product_id", "week_start"])
    if table_exists("demand_forecast_weekly"):
        wk = read_table("demand_forecast_weekly")
        best = feats.groupby("product_id").quantity.max()
        at_cap = float(((wk.forecast_qty - wk.product_id.map(best)).abs() < 0.11).mean()) if len(wk) else 0.0
        checks.append(check(model_name, "Ranges", "Forecasts held at the best week on record", f"{at_cap:.1%} of weeks",
                            "5% or less", "GOOD" if at_cap <= 0.05 else "WATCH",
                            "a forecast week is capped at the product's best week ever; many capped weeks would "
                            "mean the forecast keeps running into that limit"))

    bundle = joblib.load(MODELS / "demand_forecast_model.pkl")
    model, cols = bundle.get("model"), bundle["feature_cols"]
    d = pd.DataFrame()
    if model is not None:
        gf = load_generate_forecast()
        rec = InputRecorder(model)
        for pid, hist in feats.groupby("product_id"):
            if len(hist) >= 12:
                gf.forecast_product(pid, hist.reset_index(drop=True), rec, None, cols)
        future = pd.DataFrame(rec.rows)
        imp = pd.Series(getattr(model, "feature_importances_", np.zeros(len(cols))), index=cols, dtype=float)
        imp = imp / imp.sum() if imp.sum() else imp
        notes = {c: FORECAST_NOTES.get(c) or (RECURSIVE_NOTE if c.startswith(("lag_", "roll_")) else "")
                 for c in cols}
        inputs = [c for c in cols if not c.startswith("cat_")]           # categories never change
        if len(future):
            d = drift(model_name, feats, future, inputs, imp, notes)
            checks.append(inputs_check(model_name, d))
    checks.append(check(model_name, "Freshness", "Learned from",
                        f"{feats.week_start.min():%d %b %Y} to {feats.week_start.max():%d %b %Y}",
                        "", "INFO", f"{feats.week_start.nunique()} weeks x {feats.product_id.nunique()} products; "
                                    f"forecasts the {SETTINGS['demand_forecast']['horizon_weeks']} weeks after"))
    headline = {"model": chosen, "units_off_per_week": err, "rule_units_off_per_week": rule_err,
                "range_hit_rate": cov}
    return checks, d, headline


# ------------------------------------------------------------------ churn
def churn_health():
    model_name = "Churn"
    ev = read_json("churn_model_evaluation.json")
    if module_blocked("churn_prediction") or ev is None or not table_exists("customer_features") \
            or not table_exists("customer_features_current") or not (MODELS / "churn_model.pkl").exists():
        return [], pd.DataFrame(), None
    chosen = ev["selected_model"]
    r, rate = ev["results"][chosen], ev["churn_rate"]
    lift = r["pr_auc"] / rate if rate else 0.0
    checks = [check(model_name, "Accuracy", "Finds leavers better than chance",
                    f"PR-AUC {r['pr_auc']:.2f}", f"well above {rate:.2f} (random picking)",
                    "GOOD" if lift >= 2 else "WATCH" if lift >= 1.3 else "PROBLEM",
                    f"{lift:.1f}x better than picking households at random (5-fold cross-validation)")]
    top = next((c for c in r.get("call_list", []) if c["top_share"] == 0.10), None)
    if top:
        checks.append(check(model_name, "Accuracy", "Call list: riskiest 10%",
                            f"{top['precision']:.0%} really left", f"well above {rate:.0%} (random)",
                            "GOOD" if top["precision"] >= 2 * rate else "WATCH",
                            f"{top['churners_in_list']} of {top['households']} households in the riskiest 10% "
                            f"stopped buying (training data)"))
    if ev.get("expected_churners") is not None and ev.get("scored_households"):
        share = ev["expected_churners"] / ev["scored_households"]
        ratio = share / rate if rate else 1.0
        checks.append(check(model_name, "Ranges", "Chances add up",
                            f"{share:.1%} expected to stop", f"near {rate:.1%} (seen in training)",
                            "GOOD" if 0.7 <= ratio <= 1.3 else "WATCH",
                            f"the scores add up to {ev['expected_churners']:.0f} of {ev['scored_households']:,} "
                            f"households; {rate:.1%} really stopped in the training period"))

    bundle = joblib.load(MODELS / "churn_model.pkl")
    cols = bundle["feature_cols"]
    train, now = read_table("customer_features"), read_table("customer_features_current")
    imp = pd.Series(dict(ev.get("feature_importance", [])), dtype=float)
    imp = imp / imp.sum() if imp.sum() else imp
    cols = [c for c in cols if c in train and c in now]
    d = drift(model_name, train, now, cols, imp, CHURN_NOTES)
    checks.append(inputs_check(model_name, d))
    checks.append(check(model_name, "Freshness", "Learned from", f"behaviour up to {ev.get('trained_as_of', '?')}",
                        "", "INFO", f"{ev.get('households', len(train)):,} households; who stopped buying in the "
                                    f"{SETTINGS['customer_scoring']['label_window_days']} days after"))
    checks.append(check(model_name, "Freshness", "Scores from", f"behaviour up to {ev.get('scored_as_of', '?')}",
                        "", "INFO", ev.get("score_meaning", "")))
    headline = {"model": chosen, "pr_auc": r["pr_auc"], "random_pr_auc": rate,
                "expected_churners": ev.get("expected_churners")}
    return checks, d, headline


def overall(checks):
    statuses = [c["status"] for c in checks if c["status"] != "INFO"]
    return min(statuses, key=STATUS_ORDER.get) if statuses else "INFO"


def main():
    parts = {"Demand forecast": forecast_health(), "Churn": churn_health()}
    checks = [c for cs, _, _ in parts.values() for c in cs]
    drift_rows = [d for _, d, _ in parts.values() if len(d)]
    checks_df = pd.DataFrame(checks, columns=["model", "area", "check", "value", "target", "status", "detail"])
    drift_df = (pd.concat(drift_rows, ignore_index=True) if drift_rows else
                pd.DataFrame(columns=["model", "input", "psi", "outside_range_share", "importance_share",
                                      "difference", "status", "note"]))
    write_table(checks_df, CHECKS_TABLE)
    write_table(drift_df, DRIFT_TABLE)

    print("=== Model health ===")
    for model, (cs, d, _) in parts.items():
        if not cs:
            print(f"\n{model}: not run for this dataset")
            continue
        print(f"\n{model}: {overall(cs)}")
        for c in cs:
            print(f"  [{c['status']:<7}] {c['check']}: {c['value']}" + (f"  ({c['detail']})" if c["detail"] else ""))
        if len(d):
            notable = d[d.difference != "Same"]
            for row in notable.itertuples():
                print(f"      {row.input:<24} {row.difference:<24} PSI {row.psi:6.2f}  outside {row.outside_range_share:6.1%}"
                      f"  {row.status}")

    rep = read_json("loaded_dataset.json") or {}
    entry = {"run_at": datetime.now().isoformat(timespec="seconds"), "dataset": rep.get("dataset"),
             "status": {m: overall(cs) for m, (cs, _, _) in parts.items() if cs},
             **{("forecast" if m == "Demand forecast" else "churn"): h for m, (_, _, h) in parts.items() if h}}
    REPORTS.mkdir(exist_ok=True)
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")
    print(f"\nSaved business_agent_analytics.{CHECKS_TABLE} ({len(checks_df)} checks), {DRIFT_TABLE} "
          f"({len(drift_df)} inputs); run added to {HISTORY.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
