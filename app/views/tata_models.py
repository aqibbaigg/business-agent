import importlib
import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
mix = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_model_mix")
SEGMENTS = {"PV": "Passenger vehicles (PV)", "CV": "Commercial vehicles (CV)"}

c.page_header(
    "customers", "DriveSight: Model Mix",
    "Which kinds of vehicles Tata actually sells, and how that has changed since 2015. From Tata's own SIAM (Society of "
    "Indian Automobile Manufacturers) reports: <b>monthly until March 2020, quarterly since</b>, sold in India. "
    "Every period is checked against Tata's verified total.",
    icon="layers", eyebrow="Tata Motors case study · model families",
    chips=["Nexon & Punch", "Tiago, Tigor, Altroz", "Safari & Harrier", "Ace & Intra", "Heavy trucks"])
if mix.empty:
    st.info("No model data yet: run the Tata pipeline.", icon=":material/info:")
    st.stop()

seg = st.segmented_control("Segment", list(SEGMENTS), default="PV", format_func=SEGMENTS.get, key="tata_mix_segment",
                           label_visibility="collapsed") or "PV"
m = mix[mix.segment == seg]
q = m[(m.period_type == "quarter") & m.complete].copy()
y = m[m.period_type == "fy"].copy()
quarter_text = t.quarter_text

# --- latest quarter ---------------------------------------------------------------------------------------
latest = q.period.max()
lq = q[q.period == latest].sort_values("units", ascending=False)
year_before = f"FY{int(latest[2:4]) - 1:02d}{latest[4:]}"
lb = q[q.period == year_before].set_index("family")
c.section(f"Latest quarter: {quarter_text(latest)}", f"{latest}, compared with the same quarter a year earlier",
          icon="calendar")
k = st.columns(3)
top = lq.iloc[0]
k[0].metric("Biggest family", f"{top.share_pct:.0f}%", icon=":material/workspace_premium:",
            help=f"{top.family}: {c.fmt_int(top.units)} vehicles")
k[0].caption(top.family)
change = lq.set_index("family").share_pct.sub(lb.share_pct).dropna()
if len(change):
    gainer = change.idxmax()
    k[1].metric("Biggest gain in share", f"{change.max():+.1f} points", icon=":material/trending_up:",
                help=f"{gainer}, against {quarter_text(year_before)}")
    k[1].caption(gainer)
total_before = lb.units.sum() if len(lb) else None
k[2].metric(f"{SEGMENTS[seg].split(' (')[0]} sold in India", c.fmt_int(lq.units.sum()), icon=":material/inventory:",
            delta=f"{100 * (lq.units.sum() / total_before - 1):+.1f}% vs a year earlier" if total_before else None)

bars = lq.iloc[::-1]
opened = (t.drill_path(f"mix_{seg}") or [None])[0]
opened = opened if opened in set(bars.family) else None
fig = go.Figure(go.Bar(x=bars.units, y=bars.family, orientation="h",
                       marker_color=[c.ORANGE if f == opened else c.BLUE for f in bars.family],
                       text=[f"{c.fmt_int(u)} ({s:.0f}%)" for u, s in zip(bars.units, bars.share_pct)],
                       textposition="outside", customdata=bars.family,
                       hovertemplate="%{y}: <b>%{x:,}</b><extra></extra>"))
fig = c.label_room(c.style(fig, height=60 + 52 * len(bars), title=f"{quarter_text(latest)}: vehicles by family"),
                   bars.units, pad=0.35)
fig.update_layout(margin_r=30)                          # room for the last axis label
hit = t.drill_chart(fig, f"mix_{seg}", f"tata_mix_latest_{seg}")
if hit:
    t.drill_to(f"mix_{seg}", [hit[0]])
st.caption("Click a family to open it: the models inside it and how it sold every quarter.")
if opened:
    t.breadcrumb(f"mix_{seg}", ["All families", opened])
    rows = t.sql(f"SELECT quarter, category, models, units FROM {t.SCHEMA}.analysis_model_rows "
                 "WHERE segment = :s AND family = :f AND quarter IN (:a, :b)",
                 {"s": seg, "f": opened, "a": latest, "b": year_before})
    detail = rows.pivot_table(index=["category", "models"], columns="quarter", values="units", aggfunc="sum")
    now = detail[latest] if latest in detail else pd.Series(0.0, index=detail.index)
    then = detail[year_before] if year_before in detail else pd.Series(float("nan"), index=detail.index)
    table = pd.DataFrame({"SIAM category": [k[0] for k in detail.index], "Models": [k[1] for k in detail.index],
                          quarter_text(latest): now.map(c.fmt_int).values,
                          quarter_text(year_before): then.map(c.fmt_int).values,
                          "Change": [t.pct(100 * (a / b - 1)) if pd.notna(a) and pd.notna(b) and b else "—"
                                     for a, b in zip(now, then)]})
    table = table.iloc[now.fillna(0).argsort()[::-1]]
    cols = st.columns([1.2, 1])
    with cols[0]:
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption("Rows as Tata's SIAM (Society of Indian Automobile Manufacturers) report prints them: a category "
                   "is a size or type class, with the models Tata lists in it.")
    fq = m[(m.period_type == "quarter") & (m.family == opened)].copy()
    fq["start"] = fq.period.map(t.quarter_start)
    fq = fq.sort_values("start")
    fig = go.Figure(go.Bar(x=fq.start + pd.Timedelta(days=45), y=fq.units, marker_color=c.ORANGE,
                           customdata=list(zip(fq.period.map(quarter_text), fq.share_pct)),
                           hovertemplate="%{customdata[0]}: <b>%{y:,}</b> (%{customdata[1]:.0f}% of the segment)"
                                         "<extra></extra>"))
    with cols[1]:
        t.show(c.style(fig, height=300, title=f"{opened}: vehicles every quarter", y_title="Vehicles"),
               key=f"tata_mix_family_{seg}")

# --- share over time: one small chart per family ------------------------------------------------------------
c.section("How the mix has changed", "Each family's share of Tata's sales, every quarter since April 2015 (quarters "
          "with a missing monthly report are left out)", icon="activity")
families = list(y.groupby("family").units.sum().sort_values(ascending=False).index)
shown = [f for f in families if y[y.family == f].share_pct.max() >= 2]   # a family never above 2% stays in the table
cols = 3
rows = math.ceil(len(shown) / cols)
fig = make_subplots(rows=rows, cols=cols, subplot_titles=shown, vertical_spacing=0.16, horizontal_spacing=0.05)
q["start"] = q.period.map(t.quarter_start)
for i, fam in enumerate(shown):
    f = q[q.family == fam].sort_values("start")
    fig.add_trace(go.Scatter(x=f.start, y=f.share_pct, mode="lines", line=dict(color=c.BLUE, width=2),
                             customdata=f.period, name=fam,
                             hovertemplate="%{customdata}: <b>%{y:.1f}%</b><extra>" + fam + "</extra>"),
                  row=i // cols + 1, col=i % cols + 1)
fig = c.style(fig, height=260 * rows)
# one timeline and one scale for every small chart, so they compare by eye
fig.update_xaxes(matches="x", range=[q.start.min() - pd.Timedelta(days=30), q.start.max() + pd.Timedelta(days=60)])
fig.update_yaxes(matches="y", ticksuffix="%", range=[0, max(5, q[q.family.isin(shown)].share_pct.max() * 1.08)])
fig.update_annotations(font=dict(size=13, color=c.INK))
t.show(fig, key=f"tata_mix_multiples_{seg}")

# --- every year ---------------------------------------------------------------------------------------------
c.section("Every financial year", "Share of Tata's sales by family. FY = April to March (FY26 = Apr 2025 – Mar 2026)",
          icon="table")
share = y.pivot(index="period", columns="family", values="share_pct").reindex(columns=families)
table = share.map(lambda v: f"{v:.1f}%" if pd.notna(v) else "—")
info = y.drop_duplicates("period").set_index("period")
table.insert(0, "Vehicles", info.segment_units.map(c.fmt_int))
table.insert(1, "Months read", info.parts.astype(int).astype(str) + " of 12")
table.insert(2, "Checked against Tata's total", [("✓ matches" if abs(v - 100) <= 0.5 else f"{v:.1f}% of it")
                                                 if pd.notna(v) else "not checkable" for v in info.vs_total_pct])
last_fy = y.period.max()                                   # the running year: say so, not 'Apr – Mar'
table.index = [f"{p} so far" if p == last_fy and info.at[p, "parts"] < 12 else f"{p} ({t.fy_range(p)})"
               for p in table.index]
st.dataframe(table.reset_index(names="Financial year"), hide_index=True, width="stretch",
             height=36 * (len(table) + 1) + 3)                 # every year, no inner scrolling
st.caption("Families are built from the model names Tata prints in each report (else its SIAM category). "
           + ("Nexon & Punch includes the Sumo in Sep 2017 – Mar 2020, when Tata reported the two together; "
              "Safari, Harrier & large SUVs also holds the Hexa, Aria and Sumo. " if seg == "PV" else
              "Truck families follow SIAM weight classes (gross vehicle weight). ")
           + "'Not checkable' = a month of that year is not verified in Tata's own totals; a match below 100% means a "
             "model row in a scanned report could not be read.")
