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
    "forecast", "Tata Motors: Forecast",
    "The next <b>3, 6, 9 and 12 months</b> of Tata's sales in India, with an <b>80% range</b>: the real number "
    "should land inside it about 4 times out of 5. The method was chosen by replaying the past. "
    + t.WHOLESALE_NOTE,
    icon="target", eyebrow="Tata Motors · forecast",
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
c.section("How accurate is this?", "Tested by replaying the past: from each month since Sep 2023, forecast the "
          "next months and compare with what really happened", icon="stats")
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
