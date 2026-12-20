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
    "overview", "DriveSight: Sales & Trends",
    "Tata's monthly sales in India since April 2015, read from its own stock-exchange filings and "
    "<b>checked against a second document</b> wherever one exists. " + t.WHOLESALE_NOTE,
    icon="trending", eyebrow="Tata Motors case study · wholesale (factory → dealer)",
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

SOURCE = {"release": "Tata's own release", "release_ly": "the release a year later",
          "release_pm": "the next month's release", "siam": "Tata's SIAM report", "prose": "the release text",
          "siam_incomplete": "SIAM report (a row unreadable)"}


def readings_text(readings):
    """'release=17351; siam=18420' -> "Tata's own release 17,351 · Tata's SIAM report 18,420"."""
    parts = []
    for item in str(readings).split("; "):
        src, _, value = item.partition("=")
        try:
            parts.append(f"{SOURCE.get(src, src)} {float(value):,.0f}")
        except ValueError:
            parts.append(item)                                   # worked out: 'quarter FY21-Q1 printed ...'
    return " · ".join(parts)


def month_card(measure, month):
    """One month of one series: the figure, against a year earlier and the month before, and how it was checked."""
    s = d[d.measure == measure].set_index("month")
    if month not in s.index:
        st.caption("No figure for this month.")
        return
    row = s.loc[month]
    counted = d[(d.measure == measure) & d.counted].set_index("month").units
    now = counted.get(month)
    ago, prev = counted.get(month - pd.DateOffset(years=1)), counted.get(month - pd.DateOffset(months=1))
    year = counted[counted.index.map(t.fy_of) == t.fy_of(month)]
    k = st.columns(4)
    k[0].metric(f"{t.LABEL[measure]}, {month:%B %Y}", c.fmt_int(now) if now is not None else "—",
                icon=":material/calendar_month:")
    k[1].metric("Against a year earlier", t.pct(100 * (now / ago - 1)) if now and ago else "—",
                help=f"{month - pd.DateOffset(years=1):%B %Y}: {c.fmt_int(ago)}", icon=":material/history:")
    k[2].metric("Against the month before", t.pct(100 * (now / prev - 1)) if now and prev else "—",
                help=f"{month - pd.DateOffset(months=1):%B %Y}: {c.fmt_int(prev)}", icon=":material/arrow_back:")
    rank = int((year > now).sum()) + 1 if now is not None else None
    k[3].metric(f"Rank in {t.fy_of(month)}", f"{t.ordinal(rank)} of {len(year)}" if rank else "—",
                icon=":material/leaderboard:", help=f"Among the months of {t.fy_of(month)} read so far")
    st.caption(f"How it was checked: **{t.STATUS.get(row.status, row.status)}**. Readings: "
               f"{readings_text(row.readings) if pd.notna(row.readings) else 'none'}.")


# --- monthly history -------------------------------------------------------------------------------
c.section("Monthly sales since 2015", "Hover a point to see how it was checked; click it for the month's detail. "
          "Gaps = no readable document.", icon="activity")
choice = st.segmented_control("Series", ["pv_domestic", "cv_domestic", "ev_total", "total_domestic"],
                              default="pv_domestic", format_func=t.LABEL.get, key="tata_sales_series",
                              label_visibility="collapsed") or "pv_domestic"
s = d[d.measure == choice]
s = s[s.month >= s[s.counted].month.min()]
units = s.units.where(s.counted)                                      # not counted -> a gap in the line
fig = go.Figure(go.Scatter(x=s.month, y=units, mode="lines+markers", name=t.LABEL[choice],
                           line=dict(color=c.BLUE, width=2), marker=dict(size=4, color=c.BLUE),
                           customdata=list(zip(s.status.map(t.STATUS), s.month.dt.strftime("%Y-%m"))),
                           connectgaps=False,
                           hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><br>%{customdata[0]}<extra></extra>"))
bad = s[s.status == "incomplete"]
if len(bad):
    fig.add_trace(go.Scatter(x=bad.month, y=bad.units, mode="markers", name="Incomplete reading (too low)",
                             marker=dict(color="white", size=9, line=dict(color=c.ORANGE, width=2)),
                             customdata=list(zip(["Incomplete reading"] * len(bad), bad.month.dt.strftime("%Y-%m"))),
                             hovertemplate="%{x|%b %Y}: %{y:,}<br>Incomplete reading: too low, not used<extra></extra>"))
fig.add_vrect(x0="2020-03-01", x1="2021-06-30", fillcolor=c.GRID, opacity=0.35, line_width=0,
              annotation_text="COVID", annotation_position="top left", annotation_font_color=c.MUTED)
hit = t.drill_chart(c.style(fig, height=380, legend=len(bad) > 0, y_title="Vehicles per month"), "line",
                    f"tata_monthly_{choice}")
if hit:
    t.drill_to("line", [choice, hit[1]])
st.caption(t.LONG.get(choice, ""))
path = t.drill_path("line")
if len(path) == 2 and path[0] == choice:
    month = pd.Timestamp(path[1] + "-01")
    t.breadcrumb("line", ["Close", f"{month:%B %Y}"])
    month_card(choice, month)

# --- financial years -------------------------------------------------------------------------------
c.section("Financial years", "FY = financial year, April to March (FY26 = Apr 2025 – Mar 2026). A year is "
          "totalled only when all 12 months were read. Click a bar to see its months, then a month for its detail.",
          icon="bar")
COLOR = {"pv_domestic": c.BLUE, "cv_domestic": c.ORANGE}
path = t.drill_path("fy")
if len(path) < 2:                                       # the top level (or a path that lost its series)
    y = fy[fy.measure.isin(["pv_domestic", "cv_domestic"]) & fy.complete].copy()
    y["n"] = y.fy.str[2:].astype(int)
    every = [f"FY{n:02d}" for n in range(y.n.min(), y.n.max() + 1)]       # years not fully read stay as gaps
    fig = go.Figure()
    for measure in ("pv_domestic", "cv_domestic"):
        g = y[y.measure == measure].set_index("fy").reindex(every)       # a gap year breaks the line
        data = list(zip(every, [measure] * len(every), [t.fy_range(f) for f in every],
                        [t.pct(v) for v in g.growth_pct]))
        fig.add_trace(go.Bar(x=every, y=g.units, name=t.LABEL[measure], marker_color=COLOR[measure],
                             offsetgroup=measure, customdata=data,
                             hovertemplate="%{x} (%{customdata[2]}): <b>%{y:,}</b><br>%{customdata[3]} on the year "
                                           "before<extra>" + t.LABEL[measure] + "</extra>"))
        growth = [t.pct(v) if pd.notna(v) else "" for v in g.growth_pct]
        fig.add_trace(go.Scatter(x=every, y=g.units, mode="lines", line=dict(color="white", width=6),
                                 offsetgroup=measure, showlegend=False, hoverinfo="skip", customdata=data,
                                 connectgaps=False))                    # a light edge keeps the line visible on bars
        fig.add_trace(go.Scatter(x=every, y=g.units, mode="lines+markers+text", offsetgroup=measure,
                                 name=t.LABEL[measure].split("(")[-1].rstrip(")") + " growth",
                                 line=dict(color=COLOR[measure], width=2.5), connectgaps=False,
                                 marker=dict(size=8, color=COLOR[measure], line=dict(color="white", width=2)),
                                 text=growth, cliponaxis=False, customdata=data,
                                 textfont=dict(size=11, color=c.INK2, shadow="0 0 3px white, 0 0 3px white"),
                                 # cars' labels lean left, trucks' right: the two never sit on top of each other
                                 textposition="top left" if measure == "pv_domestic" else "top right",
                                 hovertemplate="%{x}: <b>%{y:,}</b>, %{customdata[3]} on the year before<extra>"
                                               + t.LABEL[measure] + "</extra>"))
    fig = c.style(fig, height=380, legend=True, y_title="Vehicles per year")
    fig.update_layout(scattermode="group", barmode="group", margin_r=40)  # each line sits on its own bars
    fig.update_xaxes(categoryorder="array", categoryarray=every)
    fig.update_yaxes(range=[0, 1.15 * y.units.max()])                    # room for the growth labels
    hit = t.drill_chart(fig, "fy", "tata_fy")
    if hit and hit[0] in set(y.fy):
        t.drill_to("fy", hit[:2])
    st.caption("Bars = each year's total; the lines join them, and each label is the growth on the year before "
               "(only when both years were read in full). Gaps: years with a month that could not be read.")
else:
    year, measure = path[0], path[1]
    t.breadcrumb("fy", ["All years", f"{year} · {t.LABEL[measure]}"]
                 + ([f"{pd.Timestamp(path[2] + '-01'):%B %Y}"] if len(path) > 2 else []),
                 paths=[[], [year, measure]])                # the year level holds two values
    if len(path) == 2:
        months = d[(d.measure == measure) & d.counted & (d.month.map(t.fy_of) == year)].sort_values("month")
        fig = go.Figure(go.Bar(x=months.month.dt.strftime("%b %Y"), y=months.units, marker_color=COLOR[measure],
                               customdata=months.month.dt.strftime("%Y-%m"), text=months.units.map(c.fmt_int),
                               textposition="outside", hovertemplate="%{x}: <b>%{y:,}</b><extra></extra>"))
        fig = c.label_room(c.style(fig, height=340, y_title="Vehicles per month"), months.units, axis="y")
        hit = t.drill_chart(fig, "fy", f"tata_fy_{year}_{measure}")
        if hit:
            t.drill_to("fy", [year, measure, hit[0]])
        st.caption(f"{t.fy_range(year)}: {c.fmt_int(months.units.sum())} in {len(months)} months read. Click a month "
                   "for its detail.")
    else:
        month_card(measure, pd.Timestamp(path[2] + "-01"))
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
          "the festive season and companies push sales in March, the last month of the financial year. Click a "
          "month to see it in every year.", icon="calendar")
order = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
path = t.drill_path("season")
if len(path) != 2:
    cols = st.columns(2)
    for col, measure in zip(cols, ("pv_domestic", "cv_domestic")):
        g = season[season.measure == measure].set_index("month_name").reindex(order)
        idx = (100 * g["index"]).round()
        fig = go.Figure(go.Bar(x=order, y=idx, marker_color=[c.BLUE if v >= 100 else c.AXIS for v in idx],
                               text=idx.astype(int), textposition="outside",
                               customdata=list(zip([measure] * 12, order, g.years)),
                               hovertemplate="%{x}: <b>%{y}</b> (from %{customdata[2]} years)<extra></extra>"))
        fig.add_hline(y=100, line_color=c.INK2, line_dash="dot")
        with col:
            hit = t.drill_chart(c.label_room(c.style(fig, height=300, title=t.LABEL[measure]), idx, axis="y",
                                             pad=0.12), "season", f"tata_season_{measure}")
        if hit:
            t.drill_to("season", hit[:2])
else:
    measure, name = path
    t.breadcrumb("season", ["Average year", f"Every {name}: {t.LABEL[measure]}"])
    m = d[(d.measure == measure) & d.counted & (d.month.dt.strftime("%b") == name)].sort_values("month")
    covid = m.month.between("2020-03-01", "2021-06-30")
    fig = go.Figure(go.Bar(x=m.month.dt.strftime("%b %Y"), y=m.units, text=m.units.map(c.fmt_int),
                           textposition="outside", marker_color=[c.AXIS if v else c.BLUE for v in covid],
                           hovertemplate="%{x}: <b>%{y:,}</b><extra></extra>"))
    t.show(c.label_room(c.style(fig, height=320, y_title="Vehicles in the month"), m.units, axis="y"),
           key=f"tata_season_every_{measure}_{name}")
    st.caption(f"{t.LABEL[measure]} in every {name} read since 2015. Grey = COVID months, left out of the average "
               "year.")

# --- electric vehicles -----------------------------------------------------------------------------
c.section("Electric vehicles", "EV (electric vehicle) sales as a share of all Tata passenger vehicles (sold in India "
          "+ exported). Click a year to see its months, then a month for its detail", icon="spark")
m = d[d.counted].pivot(index="month", columns="measure", values="units")
ev = pd.DataFrame({"ev": m.get("ev_total"), "pv": m.pv_domestic + m.pv_exports}).dropna()
ev["fy"] = ev.index.map(t.fy_of)
ev["share"] = 100 * ev.ev / ev.pv
current = t.fy_of(ev.index.max()) if len(ev) else None
path = t.drill_path("ev")
if ev.empty:
    st.caption("No EV figures yet.")
elif not path:
    yr = ev.groupby("fy").agg(ev=("ev", "sum"), pv=("pv", "sum"), months=("ev", "size"))
    yr = yr[(yr.months == 12) | (yr.index == current)]
    yr["share"] = 100 * yr.ev / yr.pv
    label = [f"{f} so far" if f == current and n < 12 else f for f, n in zip(yr.index, yr.months)]
    fig = go.Figure(go.Bar(x=label, y=yr.share, marker_color=c.AQUA, text=[f"{v:.1f}%" for v in yr.share],
                           textposition="outside",
                           customdata=list(zip(yr.index, yr.ev.map(c.fmt_int), yr.months)),
                           hovertemplate="%{x}: <b>%{y:.1f}%</b> of PV (%{customdata[1]} EVs, %{customdata[2]} "
                                         "months)<extra></extra>"))
    hit = t.drill_chart(c.label_room(c.style(fig, height=280, y_title="% of passenger vehicles"), yr.share, axis="y"),
                        "ev", "tata_ev_share")
    if hit:
        t.drill_to("ev", hit[:1])
    st.caption("Full financial years, and the current one so far. Tata first printed EV numbers in October 2021; "
               "years with an unreadable month are left out here.")
else:
    year = path[0]
    t.breadcrumb("ev", ["All years", year] + ([f"{pd.Timestamp(path[1] + '-01'):%B %Y}"] if len(path) > 1 else []))
    if len(path) == 1:
        mm = ev[ev.fy == year].sort_index()
        fig = go.Figure(go.Bar(x=mm.index.strftime("%b %Y"), y=mm.share, marker_color=c.AQUA,
                               text=[f"{v:.1f}%" for v in mm.share], textposition="outside",
                               customdata=list(zip(mm.index.strftime("%Y-%m"), mm.ev.map(c.fmt_int),
                                                   mm.pv.map(c.fmt_int))),
                               hovertemplate="%{x}: <b>%{y:.1f}%</b> (%{customdata[1]} EVs of %{customdata[2]} "
                                             "passenger vehicles)<extra></extra>"))
        hit = t.drill_chart(c.label_room(c.style(fig, height=300, y_title="% of passenger vehicles"), mm.share,
                                         axis="y"), "ev", f"tata_ev_{year}")
        if hit:
            t.drill_to("ev", [year, hit[0]])
        st.caption(f"{t.fy_range(year)}: {c.fmt_int(mm.ev.sum())} EVs, {100 * mm.ev.sum() / mm.pv.sum():.1f}% of "
                   f"passenger vehicles in the {len(mm)} months read. Click a month for its detail.")
    else:
        month = pd.Timestamp(path[1] + "-01")
        r = ev.loc[month] if month in ev.index else None
        before = month - pd.DateOffset(years=1)
        ago = ev.loc[before] if before in ev.index else None
        k = st.columns(4)
        k[0].metric(f"EVs, {month:%B %Y}", c.fmt_int(r.ev) if r is not None else "—", icon=":material/ev_station:")
        k[1].metric("All passenger vehicles", c.fmt_int(r.pv) if r is not None else "—",
                    icon=":material/directions_car:", help="Sold in India + exported")
        both = r is not None and ago is not None
        k[2].metric("EV share", f"{r.share:.1f}%" if r is not None else "—", icon=":material/pie_chart:",
                    delta=f"{r.share - ago.share:+.1f} points" if both else None,
                    help=f"Change against {before:%B %Y}" + (f" ({ago.share:.1f}%)" if ago is not None else ""))
        k[3].metric("EVs against a year earlier", t.pct(100 * (r.ev / ago.ev - 1)) if both else "—",
                    icon=":material/history:",
                    help=f"{before:%B %Y}: {c.fmt_int(ago.ev) if ago is not None else '—'}")
        row = d[(d.measure == "ev_total") & (d.month == month)]
        if len(row):
            st.caption(f"How it was checked: **{t.STATUS.get(row.status.iloc[0], row.status.iloc[0])}**. Readings: "
                       f"{readings_text(row.readings.iloc[0])}. EVs are inside passenger vehicles; model-by-model EV "
                       "figures are not in Tata's filings.")
