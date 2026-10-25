import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import tata as t

t.require()
share = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_market_share")
rpv = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_revenue_per_vehicle")
SETS = {"pv_tata_maruti_mm": "Passenger vehicles (PV): Tata, Maruti Suzuki, Mahindra",
        "pv_incl_hyundai": "PV with Hyundai too (from Oct 2024, when it listed)",
        "cv_tata_al_vecv": "Commercial vehicles (CV): Tata, Ashok Leyland, VECV",
        "cv_tata_al_vecv_mm": "CV with Mahindra too (until Jul 2025)"}

c.page_header(
    "profit", "Tata Motors: Market Share",
    "Tata against the competitors whose monthly sales are filed with the stock exchange. Shares are of "
    "<b>these companies' combined sales</b>, not the whole market: Kia, Toyota, MG (Morris Garages), Honda and "
    "others don't file monthly numbers. Whole-market share comes with the VAHAN (government vehicle registration "
    "database) downloads.",
    icon="pie", eyebrow="Tata Motors · wholesale (factory → dealer)",
    chips=["Maruti Suzuki", "Mahindra (M&M)", "Hyundai", "Ashok Leyland", "VECV (Volvo Eicher)"])

c.section("Share among tracked makers", "Pick a comparison. A year counts only when every company in it has "
          "all 12 months.", icon="pie")
peer = st.segmented_control("Comparison", list(SETS), default="pv_tata_maruti_mm", format_func=SETS.get,
                            key="tata_peer_set", label_visibility="collapsed") or "pv_tata_maruti_mm"
s = share[share.peer_set == peer]
years = s[s.period_type == "fy"]
months = s[s.period_type == "month"].assign(month=lambda x: pd.to_datetime(x.period))

if years.empty:
    st.info("No full financial year yet for this comparison: the monthly shares are below.", icon=":material/info:")
else:
    latest = years.period.max()
    y = years[years.period == latest].sort_values("share_pct")
    tata_now = y[y.symbol == "TATA"].share_pct.iloc[0]
    prev = years[(years.symbol == "TATA") & (years.period < latest)].sort_values("period")
    k = st.columns(3)
    k[0].metric(f"Tata's share, {latest}", f"{tata_now:.1f}%", icon=":material/pie_chart:",
                delta=f"{tata_now - prev.share_pct.iloc[-1]:+.1f} points vs {prev.period.iloc[-1]}" if len(prev) else None,
                help=f"{latest} = financial year {t.fy_range(latest)}")
    k[1].metric(f"Tata's vehicles, {latest}", c.fmt_int(y[y.symbol == "TATA"].units.iloc[0]), icon=":material/inventory:")
    leader = y.iloc[-1]
    k[2].metric(f"Largest, {latest}", f"{t.COMPANY[leader.symbol]} {leader.share_pct:.1f}%", icon=":material/emoji_events:")
    cols = st.columns([1, 1.4])
    fig = go.Figure(go.Bar(x=y.share_pct, y=y.symbol.map(t.COMPANY), orientation="h",
                           marker_color=[c.BLUE if s_ == "TATA" else c.AXIS for s_ in y.symbol],
                           text=[f"{v:.1f}%" for v in y.share_pct], textposition="outside",
                           customdata=[c.fmt_int(u) for u in y.units],
                           hovertemplate="%{y}: <b>%{x:.1f}%</b> (%{customdata} vehicles)<extra></extra>"))
    with cols[0]:
        t.show(c.label_room(c.style(fig, height=300, title=f"{latest} ({t.fy_range(latest)})"), y.share_pct, pad=0.4),
               key=f"tata_share_bars_{peer}")
    tm = months[months.symbol == "TATA"].sort_values("month")
    fig = go.Figure(go.Scatter(x=tm.month, y=tm.share_pct, mode="lines", line=dict(color=c.BLUE, width=1.5),
                               name="Each month", hovertemplate="%{x|%b %Y}: <b>%{y:.1f}%</b><extra></extra>"))
    ty = years[years.symbol == "TATA"]
    fig.add_trace(go.Scatter(x=pd.to_datetime([f"{2000 + int(p[2:4]) - 1}-10-01" for p in ty.period]), y=ty.share_pct,
                             mode="markers+text", name="Financial year", text=[f"{v:.1f}%" for v in ty.share_pct],
                             textposition="top center", marker=dict(color=c.INK, size=9),
                             customdata=ty.period, hovertemplate="%{customdata}: <b>%{y:.1f}%</b><extra></extra>"))
    with cols[1]:
        t.show(c.style(fig, height=300, title="Tata's share over time", legend=True, y_title="% of these companies"),
               key=f"tata_share_trend_{peer}")
    table = years.pivot(index="period", columns="symbol", values="share_pct")
    table = table[[x for x in ["TATA", "MARUTI", "M&M", "HYUNDAI", "ASHOKLEY", "EICHERMOT"] if x in table]]
    shown = table.map(lambda v: f"{v:.1f}%").rename(columns=t.COMPANY)
    shown.insert(0, "Financial year", [f"{p} ({t.fy_range(p)})" for p in shown.index])
    st.dataframe(shown, hide_index=True, width="stretch")
st.caption("Measures compared: Tata, Maruti, Mahindra, Hyundai = passenger vehicles sold in India. Tata, Ashok "
           "Leyland, VECV, Mahindra = commercial vehicles sold in India (VECV: Eicher trucks and buses; Mahindra: "
           "light commercial vehicles plus heavier trucks, a row it stopped printing in August 2025). "
           "Maruti's cars built for Toyota are left out.")

# --- revenue per vehicle -----------------------------------------------------------------------------
c.section("Revenue per vehicle", "Quarterly revenue of each business ÷ vehicles sold (India + exports), "
          "in ₹ lakh (1 lakh = 100,000 rupees). Revenue also includes spare parts and services.", icon="dollar")
fig = go.Figure()
for business, color, name in (("pv", c.BLUE, "Passenger vehicles (PV)"), ("cv", c.ORANGE, "Commercial vehicles (CV)")):
    g = rpv[rpv.business == business].sort_values("quarter")
    fig.add_trace(go.Scatter(x=g.quarter, y=g.revenue_per_vehicle_lakh, mode="lines+markers", name=name,
                             line=dict(color=color, width=2), marker=dict(size=6),
                             customdata=list(zip([c.fmt_int(v) for v in g.revenue_crore], [c.fmt_int(u) for u in g.units])),
                             hovertemplate="%{x}: <b>₹%{y:.1f} lakh</b><br>₹%{customdata[0]} crore ÷ %{customdata[1]} "
                                           "vehicles<extra>" + name + "</extra>"))
quarters = sorted(rpv.quarter.unique())
fig.update_xaxes(categoryorder="array", categoryarray=quarters, tickvals=quarters[::2])   # one time order; every 2nd label
t.show(c.style(fig, height=340, legend=True, y_title="₹ lakh per vehicle"), key="tata_rev_per_vehicle")
st.caption("Q1 = April–June, so FY21-Q1 = April–June 2020 (lockdown: few vehicles, so revenue per vehicle looks high). "
           "Revenue from the quarterly results, else the investor presentation. 1 crore = 100 lakh.")
