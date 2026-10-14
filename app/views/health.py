import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c

checks, drift = c.table("model_health_checks"), c.table("model_input_drift")
fev = c.read_json(c.REPORTS / "demand_forecast_evaluation.json") or {}
cev = c.read_json(c.REPORTS / "churn_model_evaluation.json") or {}
HISTORY = c.REPORTS / "model_health_history.jsonl"
STATUS = {"GOOD": "Good", "WATCH": "Watch", "PROBLEM": "Problem", "INFO": "Note"}
BADGE = {"GOOD": ":green-badge[:material/check_circle: Healthy]", "WATCH": ":orange-badge[:material/visibility: Watch]",
         "PROBLEM": ":red-badge[:material/error: Problem]", "INFO": ":gray-badge[Not checked]"}
ORDER = {"PROBLEM": 0, "WATCH": 1, "GOOD": 2, "INFO": 3}
MODELS = (("Demand forecast", "trending", "forecast", "demand_forecast"),
          ("Churn", "users", "customers", "churn_prediction"))
NAMES = {"avg_unit_price": "Shelf price", "avg_discount_pct": "Discount %", "list_price": "Normal price",
         "estimated_max_unit_cost": "Estimated cost", "display_stores": "Stores with it on display",
         "mailer_stores": "Stores with it in the mailer", "week_index": "Week number", "month": "Month",
         "quarter": "Quarter", "year": "Year", "recency_days": "Days since last visit", "frequency": "Visits",
         "monetary_net": "Spend", "est_min_gross_profit": "Minimum profit", "est_cost_coverage_pct": "Spend with a cost estimate",
         "avg_order_value": "Average basket", "aov_trend_pct": "Basket size trend", "order_count_trend": "Visit trend",
         "purchase_consistency_std": "Regularity of visits", "n_categories_purchased": "Departments bought from",
         "tenure_days": "Days since first visit"}


def friendly(col):
    if col in NAMES:
        return NAMES[col]
    if col.startswith("lag_"):
        return f"Units sold {col[4:]} week{'s' if col[4:] != '1' else ''} ago"
    if col.startswith("roll_mean_"):
        return f"Average of last {col[10:]} weeks"
    if col.startswith("roll_std_"):
        return f"Ups and downs over {col[9:]} weeks"
    if col.startswith("seg_"):
        return f"Spend tier: {col[4:]}"
    return col.replace("_", " ")


def history():
    if not HISTORY.exists():
        return []
    runs = []
    for line in HISTORY.read_text(encoding="utf-8").splitlines():
        try:
            runs.append(json.loads(line))
        except ValueError:
            continue
    return runs


def overall(rows):
    statuses = [s for s in rows.status if s != "INFO"]
    return min(statuses, key=ORDER.get) if statuses else "INFO"


runs = history()
ran = [m for m, *_ in MODELS if checks is not None and m in set(checks.model)]
c.page_header(
    "health", "Model Health",
    "Can you trust the numbers? Each model against a <b>simple rule</b>, whether its <b>ranges and chances hold</b>, "
    "and whether <b>today's data looks like what it learned from</b>. Re-checked after every run.",
    icon="health", eyebrow="Checks · every run",
    chips=[f"{len(ran)} models checked" if ran else None,
           f"{(checks.status != 'INFO').sum()} checks" if checks is not None else None,
           f"Last run {pd.Timestamp(runs[-1]['run_at']):%d %b %Y, %H:%M}" if runs else None])
if checks is None or drift is None:
    st.info("**No health checks yet.** They are made at the end of every run: go to **Data & Run** and run the "
            "models.", icon=":material/info:")
    st.stop()

# --- one card per model ------------------------------------------------------------
c.section("At a glance", "Healthy = every check passed · Watch = worth a look · Problem = don't trust it yet",
          icon="health")
cards = st.columns(len(MODELS))
for col, (model, icon, theme, module) in zip(cards, MODELS):
    rows = checks[checks.model == model]
    with col.container(key=f"card_health_{theme}"):
        c.card_head(model, icon, theme)
        if rows.empty:
            status, reasons = c.module_status(module)
            st.markdown(":gray-badge[Not run]")
            st.caption("The loaded dataset can't support this model." if status == "BLOCKED" else
                       "Not calculated yet: run the models on **Data & Run**.")
            continue
        state = overall(rows)
        worst = rows[rows.status == state]
        st.markdown(BADGE[state] + ("" if state == "GOOD" else f" &nbsp;{worst.check.iloc[0]}"))
        m = st.columns(3)
        if model == "Demand forecast" and fev.get("results"):
            res, chosen = fev["results"], fev["selected_model"]
            err, rule = res[chosen]["avg_mae"], res["seasonal_naive"]["avg_mae"]
            m[0].metric("Units off per week", f"{err:.1f}", delta=f"{(err - rule) / rule:.0%} vs rule",
                        delta_color="inverse", help="Average units off per product per week, tested on weeks the "
                                                    "model never saw. Rule = repeat last week's sales.")
            cov = (fev.get("intervals") or {}).get("coverage", {})
            if "30d" in cov:
                m[1].metric("30-day ranges caught", f"{cov['30d']:.0%}",
                            help=f"Target {fev['intervals']['level']:.0%}: share of real 30-day totals inside the "
                                 "likely range")
        if model == "Churn" and cev.get("results"):
            r, rate = cev["results"][cev["selected_model"]], cev["churn_rate"]
            m[0].metric("Better than random", f"{r['pr_auc'] / rate:.1f}x",
                        help=f"PR-AUC {r['pr_auc']:.2f} against {rate:.2f} for picking households at random")
            top = next((x for x in r.get("call_list", []) if x["top_share"] == 0.10), None)
            if top:
                m[1].metric("Riskiest 10% who left", f"{top['precision']:.0%}",
                            help=f"{rate:.0%} at random (training data, 5-fold cross-validation)")
        d = drift[drift.model == model]
        if len(d):
            same = int((d.difference == "Same").sum())
            m[2].metric("Inputs as in training", f"{same} of {len(d)}",
                        help="The rest differ; the table below says which, by how much, and whether it is expected")

# --- every check -------------------------------------------------------------------
c.section("Every check", "What was measured, the result, and what it should be", icon="list")
show = checks.assign(Status=checks.status.map(STATUS)).rename(columns={
    "model": "Model", "check": "Check", "value": "Result", "target": "Should be", "detail": "Why"})
st.table(show[["Status", "Model", "Check", "Result", "Should be", "Why"]], hide_index=True, border="horizontal")
st.caption("Note = information, not a pass or fail (for example when a model was trained).")

# --- accuracy over the test weeks ------------------------------------------------------
c.section("Better than a simple rule?", "Measured on data each model never saw", icon="stats")
a, b = st.columns(2)
if fev.get("results"):
    res, chosen = fev["results"], fev["selected_model"]
    fold = lambda name: sorted(res[name]["folds"], key=lambda f: f["test_weeks"][0])      # noqa: E731
    fig = go.Figure()
    for name, label, color in ((chosen, f"Model in use ({chosen.replace('_', ' ')})", c.BLUE),
                               ("seasonal_naive", "Repeat last week (rule)", c.ORANGE)):
        f = fold(name)
        fig.add_scatter(x=[pd.Timestamp(x["test_weeks"][0]) for x in f], y=[x["mae"] for x in f], name=label,
                        mode="lines+markers", line=dict(color=color, width=2), marker=dict(size=8),
                        hovertemplate="4 weeks from %{x|%d %b %Y}<br>%{y:.1f} units off per week · " + label.lower()
                                      + "<extra></extra>")
    c.style(fig, height=300, title="Forecast: units off per week, each test block", legend=True, y_title="Units off")
    fig.update_yaxes(rangemode="tozero")
    with a:
        c.show(fig)
        st.caption(f"Each point: the model was trained on the weeks before, then forecast "
                   f"{len(fold(chosen)[0]['test_weeks'])} weeks it never saw. Lower is better; the gap is what the "
                   "model adds over the rule.")
if cev.get("results"):
    r, rate = cev["results"][cev["selected_model"]], cev["churn_rate"]
    cl = r.get("call_list", [])
    if cl:
        fig = go.Figure(go.Bar(x=[f"Riskiest {x['top_share']:.0%}" for x in cl], y=[x["precision"] * 100 for x in cl],
                               marker_color=c.BLUE, text=[f"{x['precision']:.0%}" for x in cl], textposition="outside",
                               cliponaxis=False, name="Share who really left",
                               hovertemplate="%{x}: %{y:.0f}% really stopped buying<extra></extra>"))
        fig.add_scatter(x=[f"Riskiest {x['top_share']:.0%}" for x in cl], y=[rate * 100] * len(cl), mode="lines",
                        line=dict(color=c.INK2, width=2, dash="dash"), name=f"Random pick ({rate:.0%})",
                        hovertemplate=f"A random list catches {rate:.0%}<extra></extra>")
        c.label_room(fig, [x["precision"] * 100 for x in cl], axis="y", pad=0.18)
        c.style(fig, height=300, title="Churn: share of each call list that really stopped", y_title="% who left",
                legend=True)
        with b:
            c.show(fig)
            st.caption("Households ranked by their score, riskiest first (training period, cross-validated). The "
                       "dashed line is what a random list of the same size would catch.")

# --- drift ---------------------------------------------------------------------------
c.section("Is today's data like what it learned from?", "Every input the models use, compared with their "
          "training data", icon="activity")
st.caption("**How different** compares the two distributions (PSI: under 0.10 the same, over 0.25 very different) "
           "and counts values outside anything seen in training. **Relies on it** is the input's share of the "
           "model's decisions. A difference marked *Expected* comes from how the model is built, and the model's "
           "measured error already includes it; an input outside its training range is a problem unless it is "
           "the calendar.")
tabs = st.tabs([m for m in ran if len(drift[drift.model == m])] or ["No inputs"])
for tab, model in zip(tabs, [m for m in ran if len(drift[drift.model == m])]):
    d = drift[drift.model == model].sort_values(["psi"], ascending=False)
    table = pd.DataFrame({
        "Status": d.status.map({**STATUS, "INFO": "Expected"}), "Input": [friendly(x) for x in d.input],
        "How different": d.difference, "PSI": [f"{v:.2f}" for v in d.psi],
        "Outside training range": [f"{v:.0%}" for v in d.outside_range_share],
        "Relies on it": [f"{v:.0%}" for v in d.importance_share], "Why expected": d.note})
    with tab:
        st.table(table, hide_index=True, border="horizontal")
        if model == "Demand forecast":
            st.caption("Future weeks come after every week the forecast learned from; with one year of data it has "
                       "never seen these months, so it cannot know their seasonal pattern.")

# --- history -----------------------------------------------------------------------
c.section("Runs so far", "Headline numbers of every run since health tracking started", icon="calendar")
if runs:
    rows = []
    for run in runs[::-1]:
        f, ch = run.get("forecast") or {}, run.get("churn") or {}
        hit = (f.get("range_hit_rate") or {}).get("30d")
        num = lambda v, fmt: format(v, fmt) if v is not None else ""      # noqa: E731
        status = run.get("status") or {}
        rows.append({"Run": pd.Timestamp(run["run_at"]).strftime("%d %b %Y, %H:%M"), "Dataset": run.get("dataset"),
                     "Forecast: units off / week": num(f.get("units_off_per_week"), ".2f"),
                     "Rule": num(f.get("rule_units_off_per_week"), ".2f"),
                     "30-day ranges caught": num(hit, ".0%"),
                     "Churn PR-AUC": num(ch.get("pr_auc"), ".3f"),
                     "Expected leavers": num(ch.get("expected_churners"), ".0f"),
                     "Status": " · ".join(f"{m.split()[0]}: {STATUS.get(v, v)}" for m, v in status.items())})
    st.table(pd.DataFrame(rows), hide_index=True, border="horizontal")
    if len(runs) == 1:
        st.caption("Health tracking started with this run. Each later run adds a row, so you can see whether a change "
                   "made a model better or worse.")
else:
    st.caption("No runs recorded yet.")

with st.expander("How were these checks tested?"):
    st.markdown(
        "- **Quiet on noise:** 20 random halves of the same training data were compared with each other; none was "
        "flagged (largest PSI 0.04).\n"
        "- **Loud on a real fault:** the tenure bug fixed earlier (households looking older than anyone in training) "
        "was planted back in: 88% of households came out *outside what it learned* and the check showed a "
        "**Problem**. Both tests run with every test run.\n"
        "- **Why there is no \"effect on the score\" number:** re-scoring with one input changed was tried; on yes/no "
        "inputs it moved even when nothing had changed, so it is not shown.")
