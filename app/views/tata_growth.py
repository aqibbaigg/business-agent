import importlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import growth as g
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added since it started
importlib.reload(g)

t.require()
built = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
              "AND table_name IN ('analysis_growth_players', 'analysis_cost_shares')", {"s": t.SCHEMA})
if int(built.n.iloc[0]) < 2:
    st.info("**The growth figures have not been built yet.** From the `business_agent` folder run "
            "`python tata_motors/run_tata_pipeline.py`, then reload this page.", icon=":material/info:")
    st.stop()
players = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_growth_players")
supply_t = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_growth_supply")
value = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_growth_value")
costs = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_cost_shares")
dealer = t.sql(f"SELECT segment, month, added_3m, usual_low, usual_high, status FROM {t.SCHEMA}.analysis_dealer_stock "
               "WHERE status NOT IN ('covid', 'too few years') ORDER BY month")
mix = t.sql(f"SELECT segment, family, period, units FROM {t.SCHEMA}.analysis_model_mix "
            "WHERE period_type = 'fy' AND complete")
BADGE = {"beating": "green", "pace": "orange", "losing": "red", "shrinking": "orange", "own": "gray", "none": "gray"}

c.page_header(
    "health", "DriveSight: Growth Opportunities",
    "Where Tata is losing or winning sales, <b>to whom</b>, <b>what it is worth</b>, and <b>why profit moved</b>. "
    "Built from the same checked numbers as the other pages. The data shows where and how much; it has no prices, "
    "discounts or dealer counts, so for the why it lists what to check.",
    icon="trending", eyebrow="Tata Motors case study · where to grow",
    chips=["Where", "To whom", "How much", "Why profit moved"])

years = sorted(players.fy.unique())
cars_years = sorted(players[players.segment == "cars"].fy.unique())
last = cars_years[-1] if cars_years else years[-1]
start = f"FY{int(last[2:]) - 3:02d}"
fy0, fy1 = st.select_slider("Compare two financial years (April to March)", options=years,
                            value=(start if start in years else years[0], last), key="tata_growth_years")
if fy0 == fy1:
    st.warning("Pick two different years.", icon=":material/warning:")
    st.stop()
st.caption(f"{fy0} = {t.fy_range(fy0)} · {fy1} = {t.fy_range(fy1)}. Full years only: the running year is left out.")


def families(seg_code):
    """Tata's model families in a segment: vehicles in fy0 and fy1, and the change."""
    m = mix[mix.segment == seg_code].pivot(index="family", columns="period", values="units")
    if fy0 not in m or fy1 not in m:
        return None
    f = pd.DataFrame({"family": m.index, "before": m[fy0].values, "now": m[fy1].values})
    f["change_pct"] = 100 * (f.now / f.before - 1)
    return f.dropna(subset=["before", "now"]).sort_values("now", ascending=False)


def value_row(business):
    v = value[(value.business == business) & (value.fy == fy1)] if business else value.iloc[0:0]
    return v.iloc[0] if len(v) else None


def three_months(month):
    m = pd.Timestamp(month)
    return f"{m - pd.DateOffset(months=2):%b}–{m:%b %Y}"


def supply_check(dealer_seg):
    """(dealer row, registered per 100 in fy1, in fy0, verdict) for 'pv' / 'cv'."""
    d = dealer[dealer.segment == dealer_seg]
    s = supply_t[supply_t.segment == dealer_seg].set_index("fy").registered_per_100
    if d.empty or fy1 not in s.index:
        return None
    now, before = float(s[fy1]), float(s[fy0]) if fy0 in s.index else None
    row = d.iloc[-1]
    return row, now, before, g.supply(row.status, now, before)


# --- 1. scorecard ------------------------------------------------------------------------------------------------
c.section("Scorecard: every segment", f"{fy0} → {fy1}. Verdict = Tata's growth against its group's growth: 5 points "
          "faster or slower counts", icon="list")
findings, rows = {}, []
for seg, spec in g.SEGMENTS.items():
    cmp = g.compare(players, seg, fy0, fy1)
    v = g.verdict(cmp)
    fam = families(spec["families"]) if spec["families"] else None
    sc = supply_check(spec["dealer"]) if seg in ("cars", "trucks") else None     # one stock check per business
    findings[seg] = {"cmp": cmp, "verdict": v, "families": fam, "supply": sc[3] if sc else None}
    if "tata1" not in cmp:
        continue
    emoji, words = g.VERDICT[v[0]]
    point = ""
    if cmp.get("group1") and not cmp["solo"]:
        vr = value_row(spec["business"])
        p = g.prize(1, cmp["group1"], vr.revenue_per_vehicle_crore if vr is not None else None)
        point = f"{p['vehicles']:,.0f} {spec['unit']}" + (f" · ₹{p['revenue_crore']:,.0f} cr"
                                                          if p["revenue_crore"] else "")
    rows.append({"Segment": g.TABLE_NAME[seg], f"Tata, {fy1}": c.fmt_int(cmp["tata1"]),
                 "Tata change": t.pct(cmp.get("tata_growth")),
                 "Group change": t.pct(cmp.get("group_growth")) if not cmp["solo"] else "—",
                 "Tata's share": (f"{cmp['share0']:.1f}% → {cmp['share1']:.1f}%" if cmp.get("ok") else "—"),
                 "Verdict": f"{emoji} {g.SHORT_VERDICT[v[0]]}", "1 share point =": point or "—"})
st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=35 * (len(rows) + 1) + 3)
st.caption("Group: for cars and all trucks, every maker in India (registrations by customers); for the other segments, "
           "the companies that publish monthly figures (vehicles sent to dealers). '1 share point =' is vehicles a year "
           "and, where known, ₹ crore of revenue. Pick a segment below for its checks.")

# --- 2. the four checks --------------------------------------------------------------------------------------------
default_seg = next((s for s, f in findings.items() if f["verdict"][0] == "losing"), "cars")
seg = st.segmented_control("Segment", list(g.SEGMENTS), default=default_seg, key="tata_growth_segment",
                           format_func=lambda s: g.SEGMENTS[s]["short"], label_visibility="collapsed") or default_seg
spec, cmp = g.SEGMENTS[seg], findings[seg]["cmp"]
vkey, gap = findings[seg]["verdict"]
c.section(f"{spec['label']}: the four checks", f"Compared with {spec['group']}" if spec["group"]
          else "Tata's own sales: no market figures yet", icon="search")
if "tata1" not in cmp:
    st.info(f"No full-year figures for {fy1} in this segment.", icon=":material/info:")
    st.stop()
d = players[players.segment == seg]
span = [y for y in years if fy0 <= y <= fy1]

st.markdown("##### 1. Is the market shrinking, or only Tata?")
tata_s = d[d.player == "Tata Motors"].set_index("fy").units.reindex(span)
grp_s = d.groupby("fy").group_units.first().reindex(span)
fig = go.Figure()
if "tata0" in cmp and not cmp["solo"] and cmp.get("ok"):
    for s_, name, color in ((grp_s, "The group (market)", c.MUTED), (tata_s, "Tata Motors", c.BLUE)):
        fig.add_trace(go.Scatter(x=s_.index, y=100 * s_ / s_[fy0], mode="lines+markers", name=name,
                                 line=dict(color=color, width=2.5), marker=dict(size=8), customdata=s_.values,
                                 hovertemplate="%{x}: <b>%{y:.0f}</b> (%{customdata:,.0f} vehicles)<extra>" + name + "</extra>"))
    fig.add_hline(y=100, line_dash="dot", line_color=c.AXIS)
    fig = c.style(fig, height=300, legend=True, y_title=f"{fy0} = 100")
else:
    fig.add_trace(go.Bar(x=tata_s.index, y=tata_s.values, marker_color=c.BLUE, name="Tata Motors",
                         hovertemplate="%{x}: <b>%{y:,.0f}</b><extra></extra>"))
    fig = c.style(fig, height=300, y_title="Vehicles")
t.show(fig, key=f"tata_growth_market_{seg}")
said = {
    "losing": lambda: (f"Tata {cmp['tata_growth']:+.0f}% while the group {g.moved(cmp['group_growth'])}: Tata's share "
                       f"fell from {cmp['share0']:.1f}% to {cmp['share1']:.1f}%. "
                       + ("**Partly the market (it shrank), partly Tata (it fell faster).**" if cmp["group_growth"] <= -2
                          else "**The market grew, so the shortfall is specific to Tata.** These figures show "
                               "where, not why: the checks below narrow it down.")),
    "pace": lambda: f"Tata {cmp['tata_growth']:+.0f}%, the group {cmp['group_growth']:+.0f}%: Tata grew about as fast as "
                    f"the market (share {cmp['share0']:.1f}% → {cmp['share1']:.1f}%).",
    "beating": lambda: f"Tata {cmp['tata_growth']:+.0f}%, the group {cmp['group_growth']:+.0f}%: **Tata grew faster than "
                       f"the market** (share {cmp['share0']:.1f}% → {cmp['share1']:.1f}%).",
    "shrinking": lambda: f"The whole market shrank ({cmp['group_growth']:+.0f}%) and Tata held on (share "
                         f"{cmp['share0']:.1f}% → {cmp['share1']:.1f}%): **the fall comes from the market, "
                         "not from Tata losing share.**",
    "own": lambda: f"Tata's own sales: {cmp['tata0']:,.0f} → {cmp['tata1']:,.0f} ({cmp['tata_growth']:+.0f}%). No market "
                   "figures to compare with yet.",
    "none": lambda: (f"No full-year figure for Tata in {fy0} (a month could not be read): pick a later first year."
                     if cmp["solo"] else f"Not comparable for {fy0} → {fy1}: a company in the group has no full-year "
                     "figures for one of them."),
}
st.markdown(f":{BADGE[vkey]}-badge[{g.VERDICT[vkey][1]}] " + said[vkey]())

st.markdown("##### 2. Who took the sales?")
if cmp.get("ok"):
    ch = cmp["changes"]
    shown = ch[(ch.abs() >= 0.3) | (ch.index == "Tata Motors")]
    shown = shown.reindex(shown.abs().sort_values(ascending=False).index[:9]).sort_values()
    colors = [c.BLUE if p == "Tata Motors" else c.ORANGE if v > 0 else c.AXIS for p, v in shown.items()]
    names = ["Other makers (VAHAN)" if p == "OTHERS" else p for p in shown.index]   # VAHAN's own catch-all row
    fig = go.Figure(go.Bar(x=shown.values, y=names, orientation="h", marker_color=colors,
                           text=[f"{v:+.1f}" for v in shown.values], textposition="outside",
                           customdata=list(shown.index),
                           hovertemplate="%{y}: <b>%{x:+.1f} points</b><extra></extra>"))
    fig = c.label_room(c.style(fig, height=70 + 34 * len(shown), x_title=f"Change in share, {fy0} → {fy1} (points)"),
                       shown.values, pad=0.25)
    fig.update_layout(margin_r=28)                     # room for the last axis label
    hit = t.drill_chart(fig, f"who_{seg}", f"tata_growth_who_{seg}")
    if hit:
        t.drill_to(f"who_{seg}", [hit[0]])
    tg = cmp.get("top_gainer")
    st.markdown((f"**{tg[0]} gained most ({tg[1]:+.1f} points)**; " if tg else "No rival gained share; ")
                + f"Tata {cmp['share_change']:+.1f} points. Orange = gained, grey = lost, blue = Tata. Click a company "
                "to see its sales and share every year.")
    who = (t.drill_path(f"who_{seg}") or [None])[0]
    if who in set(d.player):
        t.breadcrumb(f"who_{seg}", ["Close", "Other makers (VAHAN)" if who == "OTHERS" else who])
        who_years = d[d.player.isin({who, "Tata Motors"})].pivot(index="fy", columns="player",
                                                                  values=["units", "share_pct"])
        who_cols = st.columns(2)
        for who_col, field, chart_title, y_axis in ((who_cols[0], "units", "Vehicles a year", "Vehicles"),
                                                    (who_cols[1], "share_pct", "Share of the group", "% of the group")):
            fig = go.Figure()
            for player in dict.fromkeys(["Tata Motors", who]):
                if player in who_years[field]:
                    shown_as = "Other makers (VAHAN)" if player == "OTHERS" else player
                    fig.add_trace(go.Scatter(x=who_years.index, y=who_years[field][player], mode="lines+markers",
                                             name=shown_as, line=dict(color=c.BLUE if player == "Tata Motors"
                                                                      else c.ORANGE, width=2),
                                             hovertemplate="%{x}: <b>%{y:,.1f}</b><extra>" + shown_as + "</extra>"))
            fig = c.style(fig, height=280, legend=True, title=chart_title, y_title=y_axis)
            with who_col:
                t.show(fig, key=f"tata_growth_who_{seg}_{who}_{field}")
else:
    st.caption("Needs the group's figures for both years.")

st.markdown("##### 3. Which Tata models are falling?")
fam = findings[seg]["families"]
if fam is not None and len(fam):
    show = fam.sort_values("change_pct")
    fig = go.Figure(go.Bar(x=show.change_pct, y=show.family, orientation="h",
                           marker_color=[c.ORANGE if v < 0 else c.BLUE for v in show.change_pct],
                           text=[f"{v:+.0f}%" for v in show.change_pct], textposition="outside",
                           customdata=list(zip(show.before, show.now)),
                           hovertemplate="%{y}: %{customdata[0]:,.0f} → %{customdata[1]:,.0f} (<b>%{x:+.0f}%</b>)<extra></extra>"))
    fig.update_traces(customdata=list(zip(show.before, show.now, show.family)))
    fig = c.label_room(c.style(fig, height=70 + 40 * len(show), x_title=f"Change in vehicles sold, {fy0} → {fy1} (%)"),
                       show.change_pct, pad=0.3)
    hit = t.drill_chart(fig, f"fam_{seg}", f"tata_growth_models_{seg}")
    if hit:
        t.drill_to(f"fam_{seg}", [hit[2]])
    opened = (t.drill_path(f"fam_{seg}") or [None])[0]
    if opened in set(show.family):
        t.breadcrumb(f"fam_{seg}", ["Close", opened])
        fq = t.sql(f"SELECT period, units FROM {t.SCHEMA}.analysis_model_mix WHERE period_type = 'quarter' "
                   "AND complete AND family = :f", {"f": opened})
        fq["start"] = fq.period.map(t.quarter_start)
        fq = fq.sort_values("start")
        fig = go.Figure(go.Bar(x=fq.start + pd.Timedelta(days=45), y=fq.units, marker_color=c.ORANGE,
                               customdata=fq.period.map(t.quarter_text),
                               hovertemplate="%{customdata}: <b>%{y:,}</b><extra></extra>"))
        t.show(c.style(fig, height=260, title=f"{opened}: vehicles every quarter", y_title="Vehicles"),
               key=f"tata_growth_family_{seg}_{opened}")
    worst = show.iloc[0]
    st.markdown(f"Falling most: **{worst.family}** ({worst.before:,.0f} → {worst.now:,.0f}, {worst.change_pct:+.0f}%). "
                "From Tata's own model reports (SIAM, the Society of Indian Automobile Manufacturers), sold in India.")
else:
    yrs = d[d.fy.isin(span)].pivot(index="fy", columns="player", values="units")
    rivals = iter([c.ORANGE, c.AQUA, c.MUTED, c.INK2])                 # Tata always blue, rivals in a fixed order
    fig = go.Figure()
    for p in ["Tata Motors"] + [x for x in yrs.columns if x != "Tata Motors"]:
        if p not in yrs:
            continue
        fig.add_trace(go.Scatter(x=yrs.index, y=yrs[p], mode="lines+markers", name=p,
                                 line=dict(color=c.BLUE if p == "Tata Motors" else next(rivals),
                                           width=3 if p == "Tata Motors" else 2),
                                 hovertemplate="%{x}: <b>%{y:,.0f}</b><extra>" + p + "</extra>"))
    t.show(c.style(fig, height=320, legend=True, y_title="Vehicles a year"), key=f"tata_growth_players_{seg}")
    st.caption("Vehicles per year for each company in the group" + ("" if seg != "electric_cars" else
               " (Tata only, until the electric VAHAN reports are exported)") + ".")

st.markdown("##### 4. Are customers not buying, or is Tata not supplying?")
sc = supply_check(spec["dealer"]) if spec["dealer"] else None
if sc:
    row, now, before, (sk, words) = sc
    k = st.columns(2)
    k[0].metric(f"Dealer stock, {three_months(row.month)}", row.status.capitalize(), icon=":material/warehouse:",
                help=f"Added {row.added_3m:+,.0f} vehicles; usual for these months {row.usual_low:+,.0f} to "
                     f"{row.usual_high:+,.0f} (Market Share page)")
    k[1].metric(f"Registered per 100 sent, {fy1}", f"{now:.0f}", icon=":material/how_to_reg:",
                delta=f"{now - before:+.1f} vs {fy0}" if before is not None else None,
                help="Of every 100 vehicles Tata sent to dealers, how many customers registered (VAHAN)")
    badge = {"demand": "red", "supply": "orange", "watch": "orange", "balanced": "green"}[sk]
    label = {"demand": "Points to demand", "supply": "Points to supply", "watch": "Watch", "balanced": "Balanced"}[sk]
    st.markdown(f":{badge}-badge[{label}] {words}")
    st.caption(("Trucks: Tata's figure also holds buses, vans and passenger carriers, which VAHAN counts outside goods "
                "vehicles, so those are taken out first. " if spec["dealer"] == "cv" else "")
               + ("VAHAN doesn't split trucks by weight, so this check uses all of Tata's trucks." if seg in
                  ("small_trucks", "medium_heavy_trucks") else "")
               + ("VAHAN doesn't split cars by type, so this check uses all of Tata's cars." if seg in
                  ("small_cars", "suvs") else ""))
else:
    st.caption("Not available here: " + ("exports are not registered in India." if "exports" in seg
                                          else "needs the electric VAHAN reports."))

# --- 3. size of the prize ------------------------------------------------------------------------------------------
c.section("Size of the prize", f"What winning share back would be worth in a year like {fy1}", icon="target")
if cmp["solo"] or not cmp.get("group1"):
    st.info("Needs market figures for this segment.", icon=":material/info:")
else:
    lost = g.points_back(cmp)                        # the same rounding as the options below
    pts = st.slider("Share points to win", 0.1, 15.0, value=min(15.0, lost) if lost >= 0.1 else 1.0, step=0.1,
                    format="%.1f", key=f"tata_growth_points_{seg}",
                    help="Default: back to Tata's share in the first year you picked (1 point if it didn't fall)")
    vr = value_row(spec["business"])
    p = g.prize(pts, cmp["group1"], vr.revenue_per_vehicle_crore if vr is not None else None,
                vr.ebitda_margin_pct if vr is not None else None)
    k = st.columns(3)
    k[0].metric(f"{spec['unit'].capitalize()} a year", c.fmt_int(p["vehicles"]), icon=":material/directions_car:")
    k[1].metric("Revenue" + (", at most" if seg == "trucks" else ""), f"₹{p['revenue_crore']:,.0f} cr"
                if p["revenue_crore"] else "—", icon=":material/payments:")
    k[2].metric("EBITDA" + (", at most" if seg == "trucks" else ""), f"₹{p['ebitda_crore']:,.0f} cr"
                if p["ebitda_crore"] else "—", icon=":material/account_balance:")
    note = (f"{pts:g} points × {fy1} group of {cmp['group1']:,.0f} {spec['unit']}"
            + (f" × ₹{100 * vr.revenue_per_vehicle_crore:.1f} lakh revenue per vehicle × {vr.ebitda_margin_pct:.1f}% EBITDA "
               f"margin ({fy1}). EBITDA = earnings before interest, tax, depreciation and amortisation." if vr is not None
               else ". No ₹ value: revenue per vehicle isn't known for this size of vehicle."))
    if seg == "trucks":
        note += (" 'At most': Tata's lost trucks are mostly small, cheaper ones, but the revenue per vehicle is the "
                 "average over every truck and bus.")
    st.caption(note)

# --- 4. options to consider ------------------------------------------------------------------------------------------
c.section("Options to consider", "Built from the findings above, most urgent first. Evidence-based suggestions to "
          "investigate, not guaranteed results", icon="spark")
opts = g.options(findings, costs, value, quarter_text=t.quarter_text)
if not opts:
    st.caption("Nothing stands out for these years.")
for o in opts[:8]:
    with st.container(border=True):
        st.markdown(f"**{o['title']}**" + (f" · :blue-badge[{o['stake']}]" if o["stake"] else ""))
        st.markdown(f"**Why:** {o['why']}  \n**What to check:** {o['check']}")

# --- 5. why profit moved ---------------------------------------------------------------------------------------------
c.section("Why profit moved", "EBITDA margin between two quarters, line by line: a cost that takes a bigger share of "
          "revenue lowers the margin", icon="dollar")
BIZ = {"pv": "Cars (PV)", "cv": "Trucks, old basis", "cv_standalone": "Trucks, TMCV new basis", "jlr": "JLR"}
present = [b for b in BIZ if (costs.business == b).any()]
biz = st.segmented_control("Business", present, default="pv", format_func=BIZ.get, key="tata_growth_cost_business",
                           label_visibility="collapsed") or "pv"
cb = costs[costs.business == biz].copy()
cb["order"] = cb.quarter.str[2:4] + cb.quarter.str[-1]
cb = cb.sort_values("order")
qs = list(cb.quarter)
q1 = qs[-1]
q0_default = f"FY{int(q1[2:4]) - 1:02d}{q1[4:]}"
k = st.columns(2)
label = lambda q: f"{t.quarter_text(q)} ({q})"           # noqa: E731
q0 = k[0].selectbox("From quarter", qs, index=qs.index(q0_default) if q0_default in qs else 0, format_func=label,
                    key=f"tata_growth_q0_{biz}")
q1 = k[1].selectbox("To quarter", qs, index=len(qs) - 1, format_func=label, key=f"tata_growth_q1_{biz}")
a, b = cb.set_index("quarter").loc[q0], cb.set_index("quarter").loc[q1]
start_m, steps, end_m = g.bridge(a, b)
wrap = {"Product development": "Product<br>development", "Grants & incentives": "Grants &<br>incentives",
        "Exchange gain / loss": "Exchange<br>gain / loss", "Rounding on the slide": "Rounding"}
fig = go.Figure(go.Waterfall(
    x=[t.quarter_text(q0).replace(" ", "<br>")] + [wrap.get(s, s) for s, _ in steps]
      + [t.quarter_text(q1).replace(" ", "<br>")],
    measure=["absolute"] + ["relative"] * len(steps) + ["total"], y=[start_m] + [v for _, v in steps] + [end_m],
    text=[f"{start_m:.1f}%"] + [f"{v:+.1f}" for _, v in steps] + [f"{end_m:.1f}%"], textposition="outside",
    increasing=dict(marker_color=c.AQUA), decreasing=dict(marker_color=c.ORANGE), totals=dict(marker_color=c.BLUE),
    connector=dict(line=dict(color=c.AXIS, width=1)),
    hovertemplate="%{x}: <b>%{text}</b><extra></extra>"))
lo = min([start_m, end_m] + [start_m + sum(v for _, v in steps[:i + 1]) for i in range(len(steps))])
hi = max([start_m, end_m] + [start_m + sum(v for _, v in steps[:i + 1]) for i in range(len(steps))])
fig = c.style(fig, height=360, y_title="EBITDA margin, % of revenue")
fig.update_yaxes(range=[min(0, lo) - 1.5, hi + 2], ticksuffix="%")
fig.update_xaxes(tickangle=0)
t.show(fig, key=f"tata_growth_bridge_{biz}")


def one(v):
    return round(float(v), 1) + 0.0                     # + 0.0 turns -0.0 into 0.0


tbl = pd.DataFrame({"Line": [s for _, s, _ in g.LINES],
                    t.quarter_text(q0): [f"{one(a[col]):.1f}%" for col, _, _ in g.LINES],
                    t.quarter_text(q1): [f"{one(b[col]):.1f}%" for col, _, _ in g.LINES],
                    "Effect on the margin": [f"{one(sign * (b[col] - a[col])):+.1f} points" for col, _, sign in g.LINES]})
st.dataframe(tbl, hide_index=True, width="stretch")
st.caption("Costs and income as a share of revenue, from Tata's investor presentations (each quarter's own deck; every "
           "quarter's lines add up to the EBITDA printed). Materials taking a bigger share can mean dearer parts, a "
           "costlier model mix (for example electric-car batteries) or lower prices (discounts): the slides don't say "
           "which. Orange = lowered the margin, green = raised it.")
fig = go.Figure(go.Scatter(x=[t.quarter_start(q) + pd.Timedelta(days=45) for q in cb.quarter], y=cb.materials_pct,
                           mode="lines+markers", line=dict(color=c.ORANGE, width=2), marker=dict(size=7),
                           customdata=cb.quarter.map(t.quarter_text),
                           hovertemplate="%{customdata}: <b>%{y:.1f}%</b> of revenue<extra>Materials</extra>"))
t.show(c.style(fig, height=260, title="Materials as a share of revenue, every quarter", y_title="% of revenue"),
       key=f"tata_growth_materials_{biz}")

# --- 6. how sure ------------------------------------------------------------------------------------------------------
with st.expander("How sure are these findings?", icon=":material/info:"):
    st.markdown(
        "- **What the data shows well:** where Tata is losing or winning, to which company, how fast, what it is "
        "worth, and which cost lines moved the margin. Every figure is checked as on the other pages.\n"
        "- **What it can't show:** actual prices and discounts, dealer numbers, advertising, customer opinions. So the "
        "reasons are strong evidence, not proof; the options say what to check.\n"
        f"- **This segment:** {spec['sure']}\n"
        "- **Possible extra free sources later:** companies' press releases (launches, price increases: when a decline "
        "started and what happened then), rivals' quarterly results (price position), VAHAN by state (where in India).")
