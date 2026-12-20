import importlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
share = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_market_share")
rpv = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_revenue_per_vehicle")
SETS = {"pv_tata_maruti_mm": "Passenger vehicles (PV): Tata, Maruti Suzuki, Mahindra",
        "pv_incl_hyundai": "PV with Hyundai too (from Oct 2024, when it listed)",
        "cv_tata_al_vecv": "Commercial vehicles (CV): Tata, Ashok Leyland, VECV",
        "cv_tata_al_vecv_mm": "CV with Mahindra too (until Jul 2025)"}

c.page_header(
    "profit", "DriveSight: Market Share",
    "Tata against the competitors whose monthly sales are filed with the stock exchange. Shares are of "
    "<b>these companies' combined sales</b>, not the whole market: Kia, Toyota, MG (Morris Garages), Honda and "
    "others don't file monthly numbers. For the whole market, see the registrations from VAHAN (government "
    "vehicle registration database) further down.",
    icon="pie", eyebrow="Tata Motors case study · wholesale (factory → dealer)",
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
    k[2].metric(f"Largest, {latest}: {t.COMPANY[leader.symbol]}", f"{leader.share_pct:.1f}%",
                icon=":material/emoji_events:")                      # the name in the label: it never gets cut off
    picked = (t.drill_path(f"peers_{peer}") or ["TATA"])[0]
    picked = picked if picked in set(y.symbol) else "TATA"
    t.breadcrumb(f"peers_{peer}", ["Tata Motors"] + ([t.COMPANY[picked]] if picked != "TATA" else []))
    cols = st.columns([1, 1.4])
    fig = go.Figure(go.Bar(x=y.share_pct, y=y.symbol.map(t.COMPANY), orientation="h",
                           marker_color=[c.BLUE if s_ == "TATA" else c.ORANGE if s_ == picked else c.AXIS
                                         for s_ in y.symbol],
                           text=[f"{v:.1f}%" for v in y.share_pct], textposition="outside",
                           customdata=list(zip(y.symbol, [c.fmt_int(u) for u in y.units])),
                           hovertemplate="%{y}: <b>%{x:.1f}%</b> (%{customdata[1]} vehicles)<extra></extra>"))
    with cols[0]:
        hit = t.drill_chart(c.label_room(c.style(fig, height=300, title=f"{latest} ({t.fy_range(latest)})"),
                                         y.share_pct, pad=0.4), f"peers_{peer}", f"tata_share_bars_{peer}")
    if hit:
        t.drill_to(f"peers_{peer}", [] if hit[0] == "TATA" else [hit[0]])
    fig = go.Figure()
    for symbol, color in [("TATA", c.BLUE)] + ([(picked, c.ORANGE)] if picked != "TATA" else []):
        tm = months[months.symbol == symbol].sort_values("month")
        name = t.COMPANY[symbol]
        fig.add_trace(go.Scatter(x=tm.month, y=tm.share_pct, mode="lines", line=dict(color=color, width=1.5),
                                 name=f"{name}, each month",
                                 hovertemplate="%{x|%b %Y}: <b>%{y:.1f}%</b><extra>" + name + "</extra>"))
        ty = years[years.symbol == symbol]
        fig.add_trace(go.Scatter(x=pd.to_datetime([f"{2000 + int(p[2:4]) - 1}-10-01" for p in ty.period]),
                                 y=ty.share_pct, mode="markers+text", name=f"{name}, financial year",
                                 text=[f"{v:.1f}%" for v in ty.share_pct], textposition="top center",
                                 marker=dict(color=c.INK if symbol == "TATA" else color, size=9),
                                 customdata=ty.period,
                                 hovertemplate="%{customdata}: <b>%{y:.1f}%</b><extra>" + name + "</extra>"))
    title = "Tata's share over time" if picked == "TATA" else f"{t.COMPANY[picked]} and Tata: share over time"
    with cols[1]:
        t.show(c.style(fig, height=300, title=title, legend=True, y_title="% of these companies"),
               key=f"tata_share_trend_{peer}_{picked}")
    st.caption("Click a company's bar to follow its share over time next to Tata's.")
    table = years.pivot(index="period", columns="symbol", values="share_pct")
    table = table[[x for x in ["TATA", "MARUTI", "M&M", "HYUNDAI", "ASHOKLEY", "EICHERMOT"] if x in table]]
    shown = table.map(lambda v: f"{v:.1f}%").rename(columns=t.COMPANY)
    shown.insert(0, "Financial year", [f"{p} ({t.fy_range(p)})" for p in shown.index])
    st.dataframe(shown, hide_index=True, width="stretch")
st.caption("Measures compared: Tata, Maruti, Mahindra, Hyundai = passenger vehicles sold in India. Tata, Ashok "
           "Leyland, VECV, Mahindra = commercial vehicles sold in India (VECV: Eicher trucks and buses; Mahindra: "
           "light commercial vehicles plus heavier trucks, a row it stopped printing in August 2025). "
           "Maruti's cars built for Toyota are left out.")

# --- whole market: VAHAN registrations ------------------------------------------------------------------
GROUPS = {"Four Wheeler": "Cars, SUVs and vans (Four Wheeler)", "Goods Vehicle": "Trucks and pickups (Goods Vehicle)",
          "Bus": "Buses (Bus)"}
reg = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_registration_share")
c.section("Whole market: registrations by customers",
          "From VAHAN (government vehicle registration database): every maker, including Kia, Toyota, MG and Honda. "
          "Registrations come days to weeks after the dealer's wholesale.", icon="users")
if reg.empty:
    st.info("**No VAHAN reports loaded yet.** Export them from the VAHAN report site (Maker × Month wise, one financial "
            "year and category group each), save them in the `vahan` folder and run the Tata pipeline.",
            icon=":material/info:")
else:
    groups = [g for g in GROUPS if g in set(reg.category_group)] + sorted(set(reg.category_group) - set(GROUPS))
    group = st.segmented_control("Vehicles", groups, default=groups[0], format_func=lambda g: GROUPS.get(g, g),
                                 key="tata_vahan_group", label_visibility="collapsed") or groups[0]
    r = reg[(reg.category_group == group) & (reg.period_type == "month")]
    rm = r.assign(month=pd.to_datetime(r.period))
    rm["fy"] = [f"FY{(m.year + (m.month >= 4)) % 100:02d}" for m in rm.month]     # April-March
    span = rm.groupby("fy").month.agg(["min", "max", "nunique"])                   # FY labels sort in time order

    def year_label(fy):
        x = span.loc[fy]
        return fy if x["nunique"] == 12 else f"{fy} so far ({x['min']:%b}–{x['max']:%b %Y})"

    years = list(span.index)
    full = [fy for fy in years if span.at[fy, "nunique"] == 12]
    year = st.select_slider("Financial year", options=years, value=(full or years)[-1], format_func=year_label,
                            key=f"tata_vahan_year_{group}", help="FY = financial year, April to March. The current "
                            "year is shown so far and compared with the same months a year earlier.")
    partial = span.at[year, "nunique"] < 12
    months = list(pd.DatetimeIndex(rm[rm.fy == year].month.unique()).sort_values())
    y = rm[rm.fy == year].groupby("company", as_index=False).units.sum().sort_values("units", ascending=False)
    y["share_pct"] = 100 * y.units / y.units.sum()
    # the year before, over the same months (a part-year is compared with the same part of the year before)
    before = rm[rm.month.isin([m - pd.DateOffset(years=1) for m in months])]
    prev_share, prev_label = None, None
    if before.month.nunique() == len(months):
        pt = before.groupby("company").units.sum()
        prev_share = 100 * pt.get("Tata Motors", 0) / pt.sum()
        prev_fy = before.fy.iloc[0]
        prev_label = f"same months of {prev_fy}" if partial else prev_fy
    period_text = (f"{months[0]:%b %Y} – {months[-1]:%b %Y}, so far" if partial else t.fy_range(year))
    rank = list(y.company).index("Tata Motors") + 1 if "Tata Motors" in set(y.company) else None
    tata_y = y[y.company == "Tata Motors"]
    k = st.columns(3)
    k[0].metric(f"Tata's share, {year}", f"{tata_y.share_pct.iloc[0]:.1f}%" if len(tata_y) else "—",
                icon=":material/pie_chart:", help=f"{year}: {period_text}",
                delta=f"{tata_y.share_pct.iloc[0] - prev_share:+.1f} points vs {prev_label}"
                if len(tata_y) and prev_share is not None else None)
    k[1].metric(f"Tata's rank, {year}", f"#{rank}" if rank else "—", icon=":material/emoji_events:")
    k[2].metric(f"All registrations, {year}", c.fmt_int(y.units.sum()), icon=":material/how_to_reg:",
                help=period_text)
    top = y.head(10)
    bars = pd.concat([top, pd.DataFrame([{"company": "All others", "units": y.units.iloc[10:].sum(),
                                          "share_pct": y.share_pct.iloc[10:].sum()}])]).iloc[::-1]
    picked = (t.drill_path(f"vahan_{group}") or ["Tata Motors"])[0]
    picked = picked if picked in set(bars.company) else "Tata Motors"
    t.breadcrumb(f"vahan_{group}", ["Tata Motors"] + ([picked] if picked != "Tata Motors" else []))
    cols = st.columns([1, 1.3])
    fig = go.Figure(go.Bar(x=bars.share_pct, y=bars.company, orientation="h",
                           marker_color=[c.BLUE if x == "Tata Motors" else c.ORANGE if x == picked else c.AXIS
                                         for x in bars.company],
                           text=[f"{v:.1f}%" for v in bars.share_pct], textposition="outside",
                           customdata=list(zip(bars.company, [c.fmt_int(u) for u in bars.units])),
                           hovertemplate="%{y}: <b>%{x:.1f}%</b> (%{customdata[1]} registered)<extra></extra>"))
    with cols[0]:
        hit = t.drill_chart(c.label_room(c.style(fig, height=420, title=f"{year} ({period_text})"), bars.share_pct,
                                         pad=0.3), f"vahan_{group}", f"tata_vahan_bars_{group}")
    if hit:
        t.drill_to(f"vahan_{group}", [] if hit[0] == "Tata Motors" else [hit[0]])
    tm = rm[rm.company == "Tata Motors"].sort_values("month")
    fig = go.Figure(go.Scatter(x=tm.month, y=tm.share_pct, mode="lines+markers", line=dict(color=c.BLUE, width=2),
                               marker=dict(size=5), name="Tata Motors",
                               hovertemplate="%{x|%b %Y}: <b>%{y:.1f}%</b><extra>Tata Motors</extra>"))
    if picked != "Tata Motors":
        if picked == "All others":                   # every maker outside this year's top 10
            pm = rm[~rm.company.isin(set(top.company))].groupby("month", as_index=False).share_pct.sum()
        else:
            pm = rm[rm.company == picked].sort_values("month")
        fig.add_trace(go.Scatter(x=pm.month, y=pm.share_pct, mode="lines+markers", name=picked,
                                 line=dict(color=c.ORANGE, width=2), marker=dict(size=5),
                                 hovertemplate="%{x|%b %Y}: <b>%{y:.1f}%</b><extra>" + picked + "</extra>"))
    fig.add_vrect(x0=months[0] - pd.Timedelta(days=15), x1=months[-1] + pd.Timedelta(days=15), fillcolor=c.BLUE,
                  opacity=0.08, line_width=0, annotation_text=year, annotation_position="top left",
                  annotation_font_color=c.INK2)                  # the chosen year
    with cols[1]:
        fig = c.style(fig, height=420, legend=picked != "Tata Motors", y_title="% of all registrations",
                      title="Tata's share of registrations, month by month" if picked == "Tata Motors"
                      else f"{picked} and Tata: share of registrations, month by month")
        fig.update_layout(margin_r=36)                      # room for the last month's label
        t.show(fig, key=f"tata_vahan_trend_{group}_{picked}")
    st.caption("Click a company's bar to follow its share month by month next to Tata's.")
    loaded = t.sql(f"SELECT financial_year FROM {t.SCHEMA}.vahan_files WHERE category_group = :g "
                   "AND status IN ('ok', 'check: rows don''t add up') ORDER BY 1", {"g": group})
    st.caption(f"Loaded for this group: {', '.join(loaded.financial_year) or '—'}. Tata = Tata Motors Passenger "
               "Vehicles + Tata Passenger Electric Mobility (its electric vehicle company) + Tata Motors Ltd (the name "
               "before the 2025 split). Jaguar Land Rover is counted separately.")

    vs = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_registrations_vs_wholesale")
    if len(vs):
        c.section("Sent to dealers vs registered by customers",
                  "Tata only. When wholesale is above registrations, dealers are adding vehicles to their stock; "
                  "below, they are selling from it.", icon="activity")
        seg = st.segmented_control("Segment", list(dict.fromkeys(vs.segment)), default=vs.segment.iloc[0],
                                   format_func={"pv": "Passenger vehicles (PV)", "cv": "Commercial vehicles (CV)"}.get,
                                   key="tata_vahan_vs", label_visibility="collapsed") or vs.segment.iloc[0]
        v = vs[vs.segment == seg].assign(month=lambda x: pd.to_datetime(x.month)).sort_values("month")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=v.month, y=v.wholesale, mode="lines+markers", name="Wholesale (to dealers)",
                                 line=dict(color=c.BLUE, width=2), hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><extra>Wholesale</extra>"))
        fig.add_trace(go.Scatter(x=v.month, y=v.registrations, mode="lines+markers", name="Registrations (customers)",
                                 line=dict(color=c.ORANGE, width=2),
                                 hovertemplate="%{x|%b %Y}: <b>%{y:,}</b><extra>Registrations</extra>"))
        t.show(c.style(fig, height=360, legend=True, y_title="Vehicles per month"), key=f"tata_vahan_vs_{seg}")
        added = v.wholesale_minus_registrations.sum()
        st.caption(f"Over these {len(v)} months wholesale was {c.fmt_int(abs(added))} vehicles "
                   f"{'above' if added >= 0 else 'below'} registrations ({100 * added / v.registrations.sum():+.1f}%). "
                   "Commercial vehicles compare Goods Vehicle (+ Bus once exported) with Tata's commercial vehicle "
                   "wholesale, which also includes passenger carriers.")

        # dealer stock tracker: the last 3 months against the same 3 months of every other year
        ds = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_dealer_stock WHERE segment = :s ORDER BY month", {"s": seg})
        ds["month"] = pd.to_datetime(ds.month)
        judged = ds[ds.usual_median.notna()]
        if len(judged):
            now = judged.iloc[-1]
            start = now.month - pd.DateOffset(months=2)
            window = f"{start:%b}–{now.month:%b %Y}"
            same = ds[(ds.month.dt.month == now.month.month) & ds.status.ne("covid")]
            badge = {"highest on record": ":red-badge[:material/warning: Highest on record]",
                     "above usual": ":orange-badge[:material/trending_up: Above usual]",
                     "usual": ":green-badge[:material/check_circle: Usual]",
                     "below usual": ":blue-badge[:material/trending_down: Below usual]",
                     "lowest on record": ":violet-badge[:material/trending_down: Lowest on record]"}[now.status]
            n_years = int(now.years_compared) + 1
            st.markdown(f"**Dealer stock, {window}** &nbsp; {badge} &nbsp; "
                        f"{t.ordinal(int(now.rank_highest))} highest of {n_years} years for these months")
            k = st.columns(3)
            k[0].metric(f"Added to dealer stock, {window}", f"{int(now.added_3m):+,}", icon=":material/warehouse:",
                        help="Sent to dealers minus registered by customers over the 3 months. Negative = dealers "
                             "sold more than they received.")
            k[1].metric("Usual for these months", f"{now.usual_low:+,.0f} to {now.usual_high:+,.0f}",
                        icon=":material/straighten:", help=f"Middle half of the {int(now.years_compared)} other years "
                        f"(median {now.usual_median:+,.0f}); COVID months left out")
            k[2].metric("Last month alone", f"{int(now.net_added):+,}", icon=":material/calendar_month:",
                        help=f"{now.month:%B %Y}")
            fig = go.Figure(go.Bar(x=same.month.dt.year.astype(str), y=same.added_3m,
                                   marker_color=[c.BLUE if m == now.month else c.AXIS for m in same.month],
                                   text=[f"{v:+,}" for v in same.added_3m], textposition="outside",
                                   hovertemplate="%{x}: <b>%{y:+,}</b> added<extra></extra>"))
            fig.add_hline(y=now.usual_median, line_dash="dot", line_color=c.INK2)
            t.show(c.label_room(c.style(fig, height=320, title=f"Stock added in {start:%b}–{now.month:%b}, every year "
                                                                 "(dotted line = usual)",
                                        y_title="Vehicles"), same.added_3m, axis="y", pad=0.15),
                   key=f"tata_dealer_stock_{seg}")
            st.caption("Dealers always stock up before the festive season (Jul–Sep) and sell down in December, so each "
                       "year is compared only with the same months of other years."
                       + (" Commercial vehicles: Tata's figure also includes buses and passenger carriers, which "
                          "VAHAN counts separately, so compare the bars with each other rather than reading them as "
                          "real stock." if seg == "cv" else ""))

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
