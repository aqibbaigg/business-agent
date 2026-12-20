import importlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
fm = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_monthly")
ft = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_totals")
bt = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_backtest")
fm["month"] = pd.to_datetime(fm.month)
made_from = pd.Timestamp(fm.made_from.iloc[0])

c.page_header(
    "forecast", "DriveSight: Forecast",
    "The next <b>3, 6, 9 and 12 months</b> of Tata's sales in India, with an <b>80% range</b>: the real number "
    "should land inside it about 4 times out of 5. The method was chosen by replaying the past. "
    + t.WHOLESALE_NOTE,
    icon="target", eyebrow="Tata Motors case study · forecast",
    chips=[f"From {made_from:%b %Y} data", f"{fm.month.min():%b %Y} – {fm.month.max():%b %Y}",
           "Method: average of three"])

choice = st.segmented_control("Series", ["pv_domestic", "cv_domestic", "ev_total"], default="pv_domestic",
                              format_func=t.LABEL.get, key="tata_fc_series",
                              label_visibility="collapsed") or "pv_domestic"
f = fm[fm.measure == choice].sort_values("month")
tot = ft[ft.measure == choice].set_index("horizon_months")
hist = t.monthly("TATA", [choice])
hist = hist[hist.counted].set_index("month").units

# --- totals --------------------------------------------------------------------------------------------
c.section("Next months in total", "Each figure: the forecast, its 80% range, and the change against the same "
          "months a year earlier", icon="target")
k = st.columns(4)
for col, h in zip(k, (3, 6, 9, 12)):
    x = tot.loc[h]
    a, b = pd.Timestamp(x.first_month), pd.Timestamp(x.last_month)
    before = hist[(hist.index >= a - pd.DateOffset(years=1)) & (hist.index <= b - pd.DateOffset(years=1))]
    change = 100 * (x.forecast / before.sum() - 1) if len(before) == h else None
    col.metric(f"Next {h} months", c.fmt_int(x.forecast), icon=":material/insights:",
               delta=t.pct(change) + " vs a year earlier" if change is not None else None,
               help=f"{a:%b %Y} – {b:%b %Y}. 80% range {c.fmt_int(x.low)} – {c.fmt_int(x.high)}.")
    col.caption(f"Range {c.fmt_int(x.low)} – {c.fmt_int(x.high)}")

# --- chart -----------------------------------------------------------------------------------------------
c.section("Month by month", "Blue = actual sales, orange = forecast, shaded = 80% range", icon="trending")
recent = hist[hist.index >= made_from - pd.DateOffset(months=35)]
fig = go.Figure()
fig.add_trace(go.Scatter(x=list(f.month) + list(f.month[::-1]), y=list(f.high) + list(f.low[::-1]), fill="toself",
                         fillcolor="rgba(235, 104, 52, 0.15)", line=dict(width=0), name="80% range", hoverinfo="skip"))
fig.add_trace(go.Scatter(x=recent.index, y=recent.values, mode="lines", name="Actual", line=dict(color=c.BLUE, width=2),
                         hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><extra>Actual</extra>"))
fig.add_trace(go.Scatter(x=[recent.index[-1]] + list(f.month), y=[recent.iloc[-1]] + list(f.forecast), mode="lines+markers",
                         name="Forecast", line=dict(color=c.ORANGE, width=2, dash="dash"), marker=dict(size=6),
                         customdata=[["", ""]] + [[c.fmt_int(lo), c.fmt_int(hi)] for lo, hi in zip(f.low, f.high)],
                         hovertemplate="%{x|%b %Y}: <b>%{y:,.0f}</b><br>range %{customdata[0]} – %{customdata[1]}"
                                       "<extra>Forecast</extra>"))
t.show(c.style(fig, height=400, legend=True, y_title="Vehicles per month"), key=f"tata_fc_chart_{choice}")
table = pd.DataFrame({"Month": f.month.dt.strftime("%b %Y"), "Forecast": f.forecast.map(c.fmt_int),
                      "Low (80% range)": f.low.map(c.fmt_int), "High (80% range)": f.high.map(c.fmt_int),
                      "Same month last year": [c.fmt_int(hist.get(m - pd.DateOffset(years=1))) for m in f.month]})
with st.expander("Month-by-month table"):
    st.dataframe(table, hide_index=True, width="stretch")

# --- accuracy ---------------------------------------------------------------------------------------------
hs = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_health_summary WHERE measure = :m", {"m": choice})
hh = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_health WHERE measure = :m ORDER BY month", {"m": choice})
if len(hs) and len(hh):
    x = hs.iloc[0]
    hh["month"] = pd.to_datetime(hh.month)
    c.section("Is the forecast still on track?", "Every month, the forecast made one month earlier against what really "
              "happened, judged against the method's usual one-month error", icon="health")
    badge = {"on track": ":green-badge[:material/check_circle: On track]",
             "watch": ":orange-badge[:material/visibility: Watch]",
             "problem": ":red-badge[:material/error: Problem]"}[x.status]
    why = []
    if isinstance(x.one_way, str):                              # an empty value comes back as NaN
        why.append(f"the last {int(x.months_recent)} forecasts were all **{x.one_way}**")
    if x.avg_error_recent > 1.5 * x.typical_error:
        why.append(f"recent errors are {x.avg_error_recent / x.typical_error:.1f}× the usual")
    if x.inside_recent < x.months_recent / 2:
        why.append("most recent months fell outside the range")
    st.markdown(f"{badge} &nbsp; " + ("; ".join(why).capitalize() + "." if why else
                                       "Recent errors are within the usual size and in both directions."))
    last_m = pd.Timestamp(x.last_month)
    k = st.columns(3)
    k[0].metric(f"Error in {last_m:%B %Y}", f"{x.last_error_pct:+.1f}%", icon=":material/target:",
                help="Forecast made one month earlier, against what happened. Negative = the forecast was too low.")
    k[1].metric(f"Average error, last {int(x.months_recent)} months", f"{x.avg_error_recent:.1f}%",
                icon=":material/monitoring:",
                help="Average size of the miss, either direction. Usual = the method's one-month error since Sep 2023.")
    k[1].caption(f"Usual: {x.typical_error:.1f}%")
    k[2].metric("Inside the 80% range", f"{int(x.inside_recent)} of {int(x.months_recent)} months",
                icon=":material/fact_check:", help="About 4 in 5 months should land inside the range")
    recent = hh[hh.month >= hh.month.max() - pd.DateOffset(months=23)]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=list(recent.month) + list(recent.month[::-1]),
                             y=list(recent.high) + list(recent.low[::-1]), fill="toself",
                             fillcolor="rgba(235, 104, 52, 0.15)", line=dict(width=0), name="80% range", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=recent.month, y=recent.actual, mode="lines+markers", name="Actual",
                             line=dict(color=c.BLUE, width=2), hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><extra>Actual</extra>"))
    for source, symbol in (("replay", "circle-open"), ("live", "circle")):
        r = recent[recent.source == source]
        if len(r):
            fig.add_trace(go.Scatter(x=r.month, y=r.forecast, mode="markers", name=f"Forecast one month earlier ({source})",
                                     marker=dict(color=c.ORANGE, size=9, symbol=symbol, line=dict(width=2)),
                                     customdata=r.error_pct,
                                     hovertemplate="%{x|%b %Y}: <b>%{y:,.0f}</b> (%{customdata:+.1f}%)<extra>Forecast</extra>"))
    fig = c.style(fig, height=360, legend=True, y_title="Vehicles per month")
    fig.update_layout(margin_r=36)                          # room for the last month's label
    t.show(fig, key=f"tata_fc_health_{choice}")
    st.caption(f"Live = the forecast as the app published it (logged from now on: {int(x.live_months)} month(s) so far). "
               "Replay = the same method run as if standing one month earlier, used until enough live months exist; "
               "its range is sized from the same past errors, so it flatters the range a little. Status: watch when "
               "recent errors are over 1.5× the usual, or all in one direction, or mostly outside the range; problem "
               "over 2×.")

c.section("How accurate is this?", "Tested by replaying the past: from each month since Sep 2023, forecast the "
          "next months and compare with what really happened", icon="stats")
tr = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_track WHERE measure = :m", {"m": choice})
fa = t.sql(f"SELECT * FROM {t.SCHEMA}.forecast_accuracy WHERE measure = :m", {"m": choice})
OURS, RULE = "average of three", "same month last year"
WHAT = {1: "Next month", 3: "Next 3 months", 6: "Next 6 months", 9: "Next 9 months", 12: "Next 12 months"}
h = st.segmented_control("Forecast of", list(WHAT), default=1, format_func=WHAT.get, key="tata_fc_acc_horizon",
                         help="The next month alone, or the total of the next 3 to 12 months") or 1
acc_all = fa[(fa.horizon_months == h) & (fa.period == "All")].set_index("method")
if acc_all.empty:
    st.info("No replayed forecasts for this series yet.", icon=":material/info:")
else:
    o, r = acc_all.loc[OURS], acc_all.loc[RULE]
    k = st.columns(4)
    k[0].metric("Average error (MAPE)", f"{o.mape:.1f}%", delta=f"{o.mape - r.mape:+.1f} points vs simple rule",
                delta_color="inverse", icon=":material/percent:",
                help="Mean absolute percentage error: the average size of the miss, as a % of what really happened")
    k[1].metric("Average miss in vehicles (MAE)", c.fmt_int(o.mae), delta=f"{o.mae - r.mae:+,.0f} vs simple rule",
                delta_color="inverse", icon=":material/straighten:",
                help="Mean absolute error: the average size of the miss, in vehicles")
    k[2].metric("Big-miss measure in vehicles (RMSE)", c.fmt_int(o.rmse), delta=f"{o.rmse - r.rmse:+,.0f} vs simple rule",
                delta_color="inverse", icon=":material/warning:",
                help="Root mean square error: like the average miss, but large misses count more. Far above the "
                     "average miss = a few big misses")
    k[3].metric("Bias", f"{o.bias_pct:+.1f}%", icon=":material/balance:",
                help="The average miss with its sign: + = forecasts were too high on average, − = too low. Near 0 = "
                     "no lean either way")
    k[3].caption(f"{'Too high' if o.bias_pct > 0 else 'Too low'} on average; {int(o.too_high)} of {int(o.forecasts)} "
                 f"forecasts were above the actual. Simple rule: {r.bias_pct:+.1f}%")

    d = tr[tr.horizon_months == h].assign(first_month=lambda x: pd.to_datetime(x.first_month))
    ours_d, rule_d = d[d.method == OURS].sort_values("first_month"), d[d.method == RULE].sort_values("first_month")
    period = "month" if h == 1 else f"{h} months from"
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=ours_d.first_month, y=ours_d.actual, mode="lines+markers", name="Actual",
                             line=dict(color=c.BLUE, width=2), marker=dict(size=6),
                             hovertemplate="%{x|%b %Y}: <b>%{y:,.0f}</b><extra>Actual</extra>"))
    fig.add_trace(go.Scatter(x=ours_d.first_month, y=ours_d.forecast, mode="lines+markers", name="Our forecast",
                             line=dict(color=c.ORANGE, width=2, dash="dash"), marker=dict(size=6),
                             customdata=ours_d.error_pct,
                             hovertemplate="%{x|%b %Y}: <b>%{y:,.0f}</b> (%{customdata:+.1f}%)<extra>Our forecast</extra>"))
    fig.add_trace(go.Scatter(x=rule_d.first_month, y=rule_d.forecast, mode="lines", name="Simple rule",
                             line=dict(color=c.MUTED, width=1.5, dash="dot"), customdata=rule_d.error_pct,
                             hovertemplate="%{x|%b %Y}: <b>%{y:,.0f}</b> (%{customdata:+.1f}%)<extra>Simple rule</extra>"))
    st.markdown(f"##### Forecast against what happened ({WHAT[h].lower()})")
    t.show(c.style(fig, height=340, legend=True, y_title="Vehicles" + (" per month" if h == 1 else f", {h} months")),
           key=f"tata_fc_vs_actual_{choice}_{h}")
    st.caption("Each point: the forecast made just before " + ("that month" if h == 1 else "those months start")
               + ", using only the data known then. x = " + ("the month" if h == 1 else "the first month of the total")
               + ". Simple rule = the same month(s) last year.")

    fig = go.Figure(go.Bar(x=ours_d.first_month, y=ours_d.error_pct, name="Our forecast", marker_color=c.ORANGE,
                           hovertemplate="%{x|%b %Y}: <b>%{y:+.1f}%</b><extra></extra>"))
    fig.add_hline(y=0, line_color=c.AXIS, line_width=1)
    st.markdown("##### Miss each time (+ = too high, − = too low)")
    fig = c.style(fig, height=260, y_title="% of actual")
    fig.update_yaxes(ticksuffix="%")
    t.show(fig, key=f"tata_fc_misses_{choice}_{h}")

    by_year = fa[fa.horizon_months == h].pivot_table(index="period", columns="method",
                                                      values=["forecasts", "mape", "mae", "rmse", "bias_pct"])
    order = sorted([p for p in by_year.index if p != "All"]) + ["All"]
    by_year = by_year.reindex(order)
    span = {p: f"{p} · {2000 + int(p[2:]) - 1}–{p[2:]}" for p in order if p != "All"}
    st.markdown("##### By financial year")
    st.dataframe(pd.DataFrame({
        "Starting in": [span.get(p, "All years") for p in order],
        "Forecasts": by_year["forecasts"][OURS].astype(int).values,
        "Error (ours)": by_year["mape"][OURS].map(lambda v: f"{v:.1f}%").values,
        "Error (rule)": by_year["mape"][RULE].map(lambda v: f"{v:.1f}%").values,
        "Avg miss": by_year["mae"][OURS].map(c.fmt_int).values,
        "RMSE": by_year["rmse"][OURS].map(c.fmt_int).values,
        "Bias": by_year["bias_pct"][OURS].map(lambda v: f"{v:+.1f}%").values,
        "Ours better?": ["yes" if a < b - 0.05 else "level" if abs(a - b) <= 0.05 else "no"
                         for a, b in zip(by_year["mape"][OURS], by_year["mape"][RULE])]}),
        hide_index=True, width="stretch")
    st.caption("Starting in = the financial year (April to March) of the first forecast month. Error = MAPE; "
               "rule = the simple rule; Avg miss and RMSE in vehicles, for our method. Rows with few forecasts (the "
               "first and the current year) move a lot from one forecast to the next.")

st.markdown("##### Every horizon at a glance")
b = bt[bt.measure == choice]
ours, simple = b[b.method == "average of three"].set_index("horizon_months"), \
    b[b.method == "same month last year"].set_index("horizon_months")
acc = pd.DataFrame({
    "Months ahead (total)": ours.index,
    "Average error": [f"{v:.1f}%" for v in ours.avg_error_pct],
    "Simple rule (same month last year)": [f"{v:.1f}%" for v in simple.avg_error_pct.reindex(ours.index)],
    "Worst case": [f"{v:.1f}%" for v in ours.worst_error_pct],
    "80% range ±": [f"{v:.0f}%" for v in ours.range_pct],
    "Start months tested": ours.start_months.astype(int),
})
st.dataframe(acc, hide_index=True, width="stretch")
st.warning("**One-off jump in September 2025.** The GST (Goods and Services Tax) cut on cars lifted Tata's passenger "
           "vehicle sales from about 40,000 to more than 60,000 a month in one step. No method could see it coming, "
           "so forecasts made in the year before it were too low (by up to 30%). The ranges include that "
           "experience, which is why they are wider than normal years alone would suggest.",
           icon=":material/warning:")
with st.expander("How the forecast is made"):
    st.markdown(
        "- **Three simple methods, averaged:** *same month last year*; *exponential smoothing* (a standard "
        "trend-and-season method, fitted on data from July 2021, after COVID); *recent level × seasonal "
        "pattern* (the last 6 months' level, times each month's usual strength).\n"
        "- **Why the average:** it had the lowest error for passenger, commercial and electric vehicles, in both "
        "halves of the test period.\n"
        "- **Tried and rejected:** a Diwali-timing adjustment (no improvement) and trend lines (they stretch past "
        "growth too far).\n"
        "- **Ranges:** sized from the method's own past errors, the same width up and down.\n"
        "- **Electric vehicles** are a young, fast-changing market, so their ranges are much wider.")
with st.expander("What the accuracy measures mean"):
    st.markdown(
        "- **Average error (MAPE, mean absolute percentage error):** how far off the forecast was, as a % of what "
        "really happened, averaged. 8% = on average 8 vehicles off for every 100 sold.\n"
        "- **Average miss (MAE, mean absolute error):** the same in vehicles.\n"
        "- **RMSE (root mean square error):** also in vehicles, but big misses count more. When it is well above "
        "the average miss, a few months were missed badly (here: the months after the GST cut).\n"
        "- **Bias:** the average miss *with* its sign. A forecast can have a small bias and still miss a lot (misses "
        "both ways cancel out); a large bias means it keeps leaning one way.\n"
        "- **Simple rule:** next months = the same months last year. A forecast method is only worth using if it "
        "beats this.\n"
        "- All figures come from replaying the past with the data known at the time, so no forecast saw the "
        "numbers it is judged against.")
