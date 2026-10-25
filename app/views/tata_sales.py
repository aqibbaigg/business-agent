import importlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
d = t.monthly("TATA")
fy = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_fy_summary")
season = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_seasonality")
last = d[d.counted & (d.measure == "pv_domestic")].month.max()

c.page_header(
    "overview", "Tata Motors: Sales & Trends",
    "Tata's monthly sales in India since April 2015, read from its own stock-exchange filings and "
    "<b>checked against a second document</b> wherever one exists. " + t.WHOLESALE_NOTE,
    icon="trending", eyebrow="Tata Motors · wholesale (factory → dealer)",
    chips=[f"Latest month {last:%b %Y}", f"Apr 2015 – {last:%b %Y}", f"Data built {t.last_load():%d %b %Y}"])

# --- latest month ----------------------------------------------------------------------------------
c.section(f"Latest month: {last:%B %Y}", "Compared with the same month a year earlier", icon="calendar")
k = st.columns(4)
for col, measure, icon in zip(k, ("pv_domestic", "cv_domestic", "ev_total", "total_domestic"),
                              (":material/directions_car:", ":material/local_shipping:", ":material/ev_station:",
                               ":material/inventory:")):
    s = d[(d.measure == measure) & d.counted].set_index("month").units
    now, before = s.get(last), s.get(last - pd.DateOffset(years=1))
    col.metric(t.LABEL[measure], c.fmt_int(now), icon=icon,
               delta=t.pct(100 * (now / before - 1)) + " vs last year" if now and before else None,
               help=t.LONG.get(measure))

# --- monthly history -------------------------------------------------------------------------------
c.section("Monthly sales since 2015", "Hover a point to see how it was checked. Gaps = no readable document.",
          icon="activity")
choice = st.segmented_control("Series", ["pv_domestic", "cv_domestic", "ev_total", "total_domestic"],
                              default="pv_domestic", format_func=t.LABEL.get, key="tata_sales_series",
                              label_visibility="collapsed") or "pv_domestic"
s = d[d.measure == choice]
s = s[s.month >= s[s.counted].month.min()]
units = s.units.where(s.counted)                                      # not counted -> a gap in the line
fig = go.Figure(go.Scatter(x=s.month, y=units, mode="lines", name=t.LABEL[choice], line=dict(color=c.BLUE, width=2),
                           customdata=s.status.map(t.STATUS), connectgaps=False,
                           hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><br>%{customdata}<extra></extra>"))
bad = s[s.status == "incomplete"]
if len(bad):
    fig.add_trace(go.Scatter(x=bad.month, y=bad.units, mode="markers", name="Incomplete reading (too low)",
                             marker=dict(color="white", size=9, line=dict(color=c.ORANGE, width=2)),
                             hovertemplate="%{x|%b %Y}: %{y:,}<br>Incomplete reading: too low, not used<extra></extra>"))
fig.add_vrect(x0="2020-03-01", x1="2021-06-30", fillcolor=c.GRID, opacity=0.35, line_width=0,
              annotation_text="COVID", annotation_position="top left", annotation_font_color=c.MUTED)
t.show(c.style(fig, height=380, legend=len(bad) > 0, y_title="Vehicles per month"), key=f"tata_monthly_{choice}")
st.caption(t.LONG.get(choice, ""))

# --- financial years -------------------------------------------------------------------------------
c.section("Financial years", "FY = financial year, April to March (FY26 = Apr 2025 – Mar 2026). A year is "
          "totalled only when all 12 months were read.", icon="bar")
y = fy[fy.measure.isin(["pv_domestic", "cv_domestic"]) & fy.complete].copy()
fig = go.Figure()
for measure, color in (("pv_domestic", c.BLUE), ("cv_domestic", c.ORANGE)):
    g = y[y.measure == measure]
    fig.add_trace(go.Bar(x=g.fy, y=g.units, name=t.LABEL[measure], marker_color=color,
                         customdata=g.fy.map(t.fy_range),
                         hovertemplate="%{x} (%{customdata}): <b>%{y:,}</b><extra>" + t.LABEL[measure] + "</extra>"))
t.show(c.style(fig, height=340, legend=True, y_title="Vehicles per year"), key="tata_fy")
w = fy[fy.measure.isin(["pv_domestic", "cv_domestic", "total_domestic", "ev_total"])]
table = w.pivot(index="fy", columns="measure", values="units")
growth = w.pivot(index="fy", columns="measure", values="growth_pct")
counted = w.pivot(index="fy", columns="measure", values="months_counted")
rows = pd.DataFrame({"Financial year": [f"{f} ({t.fy_range(f)})" for f in table.index]})
for measure in ("pv_domestic", "cv_domestic", "ev_total", "total_domestic"):
    if measure in table:
        rows[t.LABEL[measure]] = [c.fmt_int(v) if pd.notna(v) else
                                  (f"{int(n)} of 12 months" if pd.notna(n) else "—")
                                  for v, n in zip(table[measure], counted[measure])]
        rows[f"{t.LABEL[measure]} growth"] = [t.pct(g) for g in growth[measure]]
st.dataframe(rows, hide_index=True, width="stretch", height=36 * (len(rows) + 1) + 3)   # every year, no inner scroll

# --- seasonality -----------------------------------------------------------------------------------
c.section("Which months are strong?", "100 = an average month (COVID months left out). Dealers stock up before "
          "the festive season and companies push sales in March, the last month of the financial year.",
          icon="calendar")
cols = st.columns(2)
order = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
for col, measure in zip(cols, ("pv_domestic", "cv_domestic")):
    g = season[season.measure == measure].set_index("month_name").reindex(order)
    idx = (100 * g["index"]).round()
    fig = go.Figure(go.Bar(x=order, y=idx, marker_color=[c.BLUE if v >= 100 else c.AXIS for v in idx],
                           text=idx.astype(int), textposition="outside",
                           customdata=g.years, hovertemplate="%{x}: <b>%{y}</b> (from %{customdata} years)<extra></extra>"))
    fig.add_hline(y=100, line_color=c.INK2, line_dash="dot")
    with col:
        t.show(c.label_room(c.style(fig, height=300, title=t.LABEL[measure]), idx, axis="y", pad=0.12),
               key=f"tata_season_{measure}")

# --- electric vehicles -----------------------------------------------------------------------------
c.section("Electric vehicles", "EV (electric vehicle) sales as a share of all Tata passenger vehicles "
          "(sold in India + exported)", icon="spark")
p = fy.pivot(index="fy", columns="measure", values="units")
share = (100 * p.ev_total / (p.pv_domestic + p.pv_exports)).dropna()
if len(share):
    fig = go.Figure(go.Bar(x=share.index, y=share.values, marker_color=c.AQUA, text=[f"{v:.1f}%" for v in share],
                           textposition="outside", customdata=[c.fmt_int(v) for v in p.ev_total[share.index]],
                           hovertemplate="%{x}: <b>%{y:.1f}%</b> of PV (%{customdata} EVs)<extra></extra>"))
    t.show(c.label_room(c.style(fig, height=280, y_title="% of passenger vehicles"), share.values, axis="y"),
           key="tata_ev_share")
    st.caption("Full financial years only. Tata first printed EV numbers in October 2021.")
