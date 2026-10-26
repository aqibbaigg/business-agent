import importlib

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
built = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
              "AND table_name = 'analysis_financials'", {"s": t.SCHEMA})
if int(built.n.iloc[0]) == 0:
    st.info("**The financial figures have not been built yet.** From the `business_agent` folder run "
            "`python tata_motors/run_tata_pipeline.py`, then reload this page.", icon=":material/info:")
    st.stop()
fin = t.sql(f"SELECT * FROM {t.SCHEMA}.analysis_financials")
pres = t.sql(f"SELECT quarter, business, measure, value_crore, restated_crore FROM {t.SCHEMA}.financials_presentation")
fin["start"] = fin.quarter.map(t.quarter_start)
fin["mid"] = fin.start + pd.Timedelta(days=45)                 # bars sit in the middle of their quarter

BUSINESSES = {"pv": "Passenger vehicles (PV)", "cv": "Commercial vehicles (CV)", "jlr": "Jaguar Land Rover (JLR)"}
SERIES = {"pv": "Passenger vehicles", "cv": "CV business (segment)", "jlr": "Jaguar Land Rover",
          "cv_standalone": "TMCV standalone incl. Tata Cummins (new basis)"}
MEASURE = {"revenue": "Revenue", "ebitda": "EBITDA", "ebit": "EBIT", "pbt_bei": "PBT (bei)"}
SPLIT = pd.Timestamp("2025-10-01")              # Tata Motors became two companies: PV + JLR, and CV (TMCV)
CYBER = (pd.Timestamp("2025-07-01"), pd.Timestamp("2026-01-01"))   # JLR production stopped by a cyber incident

span = f"{fin.start.min():%b %Y} – {fin.start.max() + pd.DateOffset(months=2):%b %Y}"
c.page_header(
    "data", "Tata Motors: Financials",
    "Revenue and profit of each business, every quarter, from Tata's own investor presentations, <b>as first "
    "reported</b>. EBITDA = earnings before interest, tax, depreciation and amortisation; EBIT = earnings before "
    "interest and tax; margin = that profit as a share of revenue. Money in ₹ crore (1 crore = 10 million rupees).",
    icon="dollar", eyebrow="Tata Motors · quarterly results",
    chips=[span, f"{fin.quarter.nunique()} quarters", f"Data built {t.last_load():%d %b %Y, %H:%M}"])

biz = st.segmented_control("Business", list(BUSINESSES), default="pv", format_func=BUSINESSES.get,
                           key="tata_fin_business", label_visibility="collapsed") or "pv"
d = fin[fin.business == biz].sort_values("start")
alt = fin[fin.business == "cv_standalone"].sort_values("start") if biz == "cv" else fin.iloc[0:0]
if d.empty:
    st.info("No figures for this business yet.", icon=":material/info:")
    st.stop()


def year_before(quarter):
    return f"FY{int(quarter[2:4]) - 1:02d}{quarter[4:]}"


def crore(v):
    """-85 -> '−₹85 cr' (a loss), 17930 -> '₹17,930 cr'."""
    return "—" if pd.isna(v) else f"{'−' if v < 0 else ''}₹{c.fmt_int(abs(v))} cr"


# --- latest quarter -------------------------------------------------------------------------------------------
src = alt if len(alt) and alt.start.max() > d.start.max() else d        # CV: the newest quarter is on the new basis
now = src.iloc[-1]
before = src[src.quarter == year_before(now.quarter)]
before = before.iloc[0] if len(before) else None
c.section(f"Latest quarter: {t.quarter_text(now.quarter)}", f"{now.quarter}, compared with the same quarter a year "
          "earlier" + (" (both on TMCV's new basis)" if src is alt else ""), icon="calendar")
k = st.columns(4)
k[0].metric("Revenue", crore(now.revenue_crore), icon=":material/payments:",
            delta=f"{now.revenue_yoy_pct:+.1f}% vs a year earlier" if pd.notna(now.revenue_yoy_pct) else None,
            help="Revenue from operations, ₹ crore")
k[1].metric("EBITDA margin", t.pct(now.ebitda_margin_pct, signed=False), icon=":material/donut_large:",
            delta=f"{now.ebitda_margin_change_pts:+.1f} points" if pd.notna(now.ebitda_margin_change_pts) else None,
            help=f"EBITDA ₹{c.fmt_int(now.ebitda_crore)} crore ÷ revenue. EBITDA = earnings before interest, tax, "
                 "depreciation and amortisation")
ebit_change = now.ebit_margin_pct - before.ebit_margin_pct if before is not None else None
k[2].metric("EBIT margin", t.pct(now.ebit_margin_pct, signed=False), icon=":material/percent:",
            delta=f"{ebit_change:+.1f} points" if ebit_change is not None and pd.notna(ebit_change) else None,
            help="EBIT ÷ revenue. EBIT = earnings before interest and tax (after depreciation)")
k[3].metric("EBIT", crore(now.ebit_crore), icon=":material/account_balance:",
            delta=f"{now.ebit_crore - before.ebit_crore:+,.0f} cr vs a year earlier" if before is not None else None)
if src is alt:
    st.caption(f"After the October 2025 split the truck company (TMCV) reports on a new basis: its own business "
               f"in India including the Tata Cummins engine joint operation. The CV-segment figures used before stop "
               f"at {t.quarter_text(d.quarter.iloc[-1])}; both are drawn below so the change is visible.")


def marks(fig):
    """The company split (PV and CV) or JLR's cyber incident, on a quarterly chart."""
    if biz == "jlr":
        fig.add_vrect(x0=CYBER[0], x1=CYBER[1], fillcolor=c.GRID, opacity=0.55, line_width=0, layer="below",
                      annotation_text="Cyber incident", annotation_position="top left",
                      annotation_font=dict(size=12, color=c.INK2))
    else:
        fig.add_vline(x=SPLIT, line_dash="dot", line_color=c.MUTED, line_width=1.5)
        fig.add_annotation(x=SPLIT, y=1, yref="paper", text="Company split", showarrow=False, xanchor="left",
                           yanchor="top", xshift=4, font=dict(size=12, color=c.INK2))
    return fig


def hover_text(frame):
    return list(zip(frame.quarter.map(t.quarter_text), frame.revenue_yoy_pct.map(t.pct)))


# --- revenue --------------------------------------------------------------------------------------------------
c.section("Revenue every quarter", "₹ crore. Hover a bar for the change on the same quarter a year earlier",
          icon="bar")
fig = go.Figure(go.Bar(x=d.mid, y=d.revenue_crore, name=SERIES[biz], marker_color=c.BLUE, customdata=hover_text(d),
                       hovertemplate="%{customdata[0]}: <b>₹%{y:,.0f} crore</b><br>%{customdata[1]} vs a year earlier"
                                     "<extra></extra>"))
if len(alt):
    fig.add_trace(go.Scatter(x=alt.mid, y=alt.revenue_crore, mode="lines+markers", name=SERIES["cv_standalone"],
                             line=dict(color=c.ORANGE, width=2, dash="dash"), marker=dict(size=8),
                             customdata=hover_text(alt),
                             hovertemplate="%{customdata[0]}: <b>₹%{y:,.0f} crore</b> (new basis)<br>"
                                           "%{customdata[1]} vs a year earlier<extra></extra>"))
fig = marks(c.style(fig, height=360, legend=bool(len(alt)), y_title="₹ crore"))
fig.update_yaxes(tickformat=",", range=[0, 1.15 * pd.concat([d.revenue_crore, alt.revenue_crore]).max()])  # room for the label
t.show(fig, key=f"tata_fin_revenue_{biz}")

# --- margins --------------------------------------------------------------------------------------------------
c.section("Profit margins", "Profit as a share of revenue: EBITDA before depreciation, EBIT after it (both before "
          "interest and tax)", icon="activity")
fig = go.Figure()
for frame, suffix, dash, symbol in ((d, "", "solid", "circle"), (alt, " (TMCV standalone)", "dash", "circle-open")):
    for col, name, color in (("ebitda_margin_pct", "EBITDA margin", c.BLUE), ("ebit_margin_pct", "EBIT margin", c.ORANGE)):
        if len(frame):
            fig.add_trace(go.Scatter(x=frame.mid, y=frame[col], mode="lines+markers", name=name + suffix,
                                     line=dict(color=color, width=2, dash=dash), marker=dict(size=8, symbol=symbol),
                                     customdata=frame.quarter.map(t.quarter_text),
                                     hovertemplate="%{customdata}: <b>%{y:.1f}%</b><extra>" + name + suffix + "</extra>"))
fig.add_hline(y=0, line_color=c.AXIS, line_width=1)
fig = marks(c.style(fig, height=360, legend=True, y_title="% of revenue"))
fig.update_yaxes(ticksuffix="%")
t.show(fig, key=f"tata_fin_margins_{biz}")
if biz == "jlr":
    st.caption("Tata's decks: \"Q2 performance impacted by cyber incident; production restarted from 8 October\" "
               "(Nov 2025) and \"All metrics recovered well in Q4 following the cyber incident\" (May 2026). JLR "
               "reports in pounds; these are Tata's rupee figures.")
elif biz == "pv":
    st.caption("Passenger vehicles include electric vehicles. Revenue per vehicle sold is on the Market Share page.")

# --- every quarter --------------------------------------------------------------------------------------------
c.section("Every quarter", "As first reported in the quarter's own presentation, newest first", icon="table")
rows = pd.concat([d.assign(basis="Segment"), alt.assign(basis="Standalone (new)")])
rows = rows.sort_values(["start", "basis"], ascending=[False, True])
table = pd.DataFrame({"Quarter": rows.quarter.map(t.quarter_text).values, "FY quarter": rows.quarter.values})
if biz == "cv":
    table["Basis"] = rows.basis.values
table["Revenue"] = rows.revenue_crore.map(c.fmt_int).values
table["Growth"] = rows.revenue_yoy_pct.map(t.pct).values
table["EBITDA"] = rows.ebitda_crore.map(c.fmt_int).values
table["EBITDA %"] = rows.ebitda_margin_pct.map(lambda v: t.pct(v, signed=False)).values
table["EBIT"] = rows.ebit_crore.map(c.fmt_int).values
table["EBIT %"] = rows.ebit_margin_pct.map(lambda v: t.pct(v, signed=False)).values
table["PBT (bei)"] = rows.pbt_bei_crore.map(c.fmt_int).values
table["Restated"] = rows.restated.map({True: "yes", False: ""}).values
st.dataframe(table, hide_index=True, width="stretch", height=35 * (len(table) + 1) + 3)   # no inner scrolling
st.caption("Revenue, EBITDA, EBIT and PBT (bei) in ₹ crore. Growth = revenue against the same quarter a year "
           "earlier; % = margin (that profit ÷ revenue); Restated = a later deck printed a different number (listed "
           "below). PBT (bei) = profit before exceptional items and tax, shown where the slide prints it. FY = "
           "financial year, April to March (FY26-Q1 = Apr–Jun 2025)."
           + (" Segment = the CV business as reported until Oct–Dec 2025; Standalone (new) = TMCV standalone "
              "including the Tata Cummins joint operation." if biz == "cv" else ""))

# --- sources and checks ---------------------------------------------------------------------------------------
with st.expander("Where these numbers come from, and how they were checked", icon=":material/fact_check:"):
    both = fin[fin.results_revenue_crore.notna()]
    diff = 100 * (both.revenue_crore / both.results_revenue_crore - 1)
    off = both[diff.abs() > 0.5]
    st.markdown(
        "- **Tata Motors decks** (all quarters): the *Group Financials* slide gives revenue, EBITDA, EBIT and PBT "
        "(bei) for JLR, commercial vehicles, passenger vehicles and the rest. On every slide the businesses must "
        "add up to the group total.\n"
        "- **TMCV decks** (the truck company after the October 2025 split): the *P&L Details* slides. The CV-segment "
        "table matches the old CV column (Apr–Jun 2025: revenue 17,008 vs 17,009). From 2026 the readable slides "
        "show only TMCV standalone (incl. the Tata Cummins joint operation) and consolidated figures. On these, "
        "EBITDA − depreciation (± associates) must equal EBIT.\n"
        f"- **Cross-check with the official results**: revenue agrees within 0.5% in **{len(both) - len(off)} of "
        f"{len(both)}** quarters where both exist."
        + ("" if off.empty else " Apart: " + "; ".join(
            f"{BUSINESSES.get(x.business, x.business)} {t.quarter_text(x.quarter)} "
            f"({c.fmt_int(x.revenue_crore)} vs {c.fmt_int(x.results_revenue_crore)})" for x in off.itertuples()) + ".")
        + (" For Apr–Jun 2021 the only readable deck is from a year later, on Tata's revised segments after the "
           "January 2022 reorganisation; the July 2021 results used the old segments."
           if "FY22-Q1" in set(off.quarter) else "")
    )
    changed = pres[pres.restated_crore.notna() & pres.business.isin([biz] + (["cv_standalone"] if biz == "cv" else []))]
    if len(changed):
        changed = changed.assign(start=changed.quarter.map(t.quarter_start)).sort_values(["start", "measure"])
        st.markdown(f"**Changed in a later deck** ({len(changed)} figures for this business). The page keeps the "
                    "first value, as the quarter's own deck printed it:")
        st.dataframe(pd.DataFrame({
            "Quarter": changed.quarter.map(t.quarter_text).values,
            "Figure": changed.measure.map(MEASURE).values,
            "First reported (₹ crore)": changed.value_crore.map(c.fmt_int).values,
            "Later deck (₹ crore)": changed.restated_crore.map(c.fmt_int).values,
            "Difference": (100 * (changed.restated_crore / changed.value_crore - 1)).map(t.pct).values}),
            hide_index=True, width="stretch", height=35 * (len(changed) + 1) + 3)
    else:
        st.caption("No figure of this business was changed in a later deck.")
