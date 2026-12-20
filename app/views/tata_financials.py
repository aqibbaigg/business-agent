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
    "data", "DriveSight: Financials",
    "Revenue and profit of each business, every quarter, from Tata's own investor presentations, <b>as first "
    "reported</b>. EBITDA = earnings before interest, tax, depreciation and amortisation; EBIT = earnings before "
    "interest and tax; margin = that profit as a share of revenue. Money in ₹ crore (1 crore = 10 million rupees).",
    icon="dollar", eyebrow="Tata Motors case study · quarterly results",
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


def quarter_before(quarter):
    """'FY27-Q1' -> 'FY26-Q4', 'FY27-Q3' -> 'FY27-Q2'."""
    n = int(quarter[-1])
    return f"FY{int(quarter[2:4]) - 1:02d}-Q4" if n == 1 else f"{quarter[:-1]}{n - 1}"


def crore(v):
    """-85 -> '−₹85 cr' (a loss), 17930 -> '₹17,930 cr'."""
    return "—" if pd.isna(v) else f"{'−' if v < 0 else ''}₹{c.fmt_int(abs(v))} cr"


def change(a, b, margin=False):
    """From a to b: points for a margin, ₹ crore (and % when both are profits or revenue above 0) for an amount."""
    if a is None or pd.isna(a) or pd.isna(b):
        return "—"
    if margin:
        return f"{b - a:+.1f} points"
    text = f"{'+' if b >= a else '-'}₹{c.fmt_int(abs(b - a))} cr"       # ASCII minus: st.metric reads it as down
    return text + (f" ({100 * (b / a - 1):+.1f}%)" if a > 0 and b > 0 else "")


def label(quarter):
    return f"{t.quarter_text(quarter)} ({quarter})"


FIGURES = [("revenue_crore", "Revenue", False), ("ebitda_crore", "EBITDA", False),
           ("ebitda_margin_pct", "EBITDA margin", True), ("ebit_crore", "EBIT", False),
           ("ebit_margin_pct", "EBIT margin", True), ("pbt_bei_crore", "PBT (bei)", False)]

# --- one quarter ----------------------------------------------------------------------------------------------
c.section("Pick a quarter", "Its revenue and profit, compared with the quarter before and the same quarter a year "
          "earlier", icon="calendar")
quarters = sorted(set(d.quarter) | set(alt.quarter), key=t.quarter_start, reverse=True)   # newest first
labels = [label(q) for q in quarters]
pending = st.session_state.pop(f"tata_fin_pick_{biz}", None)       # a quarter clicked on a chart below
if pending and pending[0] in quarters:
    st.session_state[f"tata_fin_quarter_{biz}"] = label(pending[0])
    if biz == "cv":
        st.session_state["tata_fin_cv_basis"] = ("TMCV standalone (new basis)" if pending[1] == "cv_standalone"
                                                 else "CV segment")
    st.toast(f"Showing {label(pending[0])} in “Pick a quarter”", icon=":material/touch_app:")
k = st.columns([2, 3])
picked = k[0].selectbox("Quarter", labels, index=0, key=f"tata_fin_quarter_{biz}",
                        help="Every figure in this section is for the quarter picked here")
q = quarters[labels.index(picked)]
if q in set(d.quarter) and q in set(alt.quarter):            # CV, Jan–Mar 2025 to Oct–Dec 2025: both bases printed
    basis = k[1].segmented_control("Basis", ["CV segment", "TMCV standalone (new basis)"], default="CV segment",
                                   key="tata_fin_cv_basis", help="This quarter was printed on both bases") or "CV segment"
    src = alt if basis.startswith("TMCV") else d
else:
    src = d if q in set(d.quarter) else alt
pick = lambda quarter: src[src.quarter == quarter].iloc[0] if (src.quarter == quarter).any() else None  # noqa: E731
now, prev, ago = pick(q), pick(quarter_before(q)), pick(year_before(q))

st.caption(f"**{t.quarter_text(q)}** ({q}). The small line under each figure is the change on the same quarter a "
           "year earlier" + (" (both on TMCV's new basis)." if src is alt else "."))
TILES = [("revenue_crore", "payments", "Revenue from operations, ₹ crore"),
         ("ebitda_margin_pct", "donut_large", "EBITDA ÷ revenue. EBITDA = earnings before interest, tax, depreciation "
                                              "and amortisation"),
         ("ebit_margin_pct", "percent", "EBIT ÷ revenue. EBIT = earnings before interest and tax (after depreciation)"),
         ("ebit_crore", "account_balance", "Earnings before interest and tax, ₹ crore")]
NAME = {field: (name, margin) for field, name, margin in FIGURES}
for col, (field, icon, help_text) in zip(st.columns(4), TILES):
    name, margin = NAME[field]
    if ago is None:
        delta = "—"
    elif field == "revenue_crore":                          # a % fits the narrow tile
        delta = t.pct(100 * (now[field] / ago[field] - 1))
    else:
        delta = change(ago[field], now[field], margin)
    col.metric(name, t.pct(now[field], signed=False) if margin else crore(now[field]),
               delta=None if delta == "—" else delta, icon=f":material/{icon}:", help=help_text)


def cell(row, field, margin):
    if row is None or pd.isna(row[field]):
        return "—"
    return t.pct(row[field], signed=False) if margin else c.fmt_int(row[field])


st.dataframe(pd.DataFrame({
    "Figure": [name for _, name, _ in FIGURES],
    t.quarter_text(q): [cell(now, f, m) for f, _, m in FIGURES],
    t.quarter_text(quarter_before(q)): [cell(prev, f, m) for f, _, m in FIGURES],
    t.quarter_text(year_before(q)): [cell(ago, f, m) for f, _, m in FIGURES],
    "vs quarter before": [change(prev[f], now[f], m) if prev is not None else "—" for f, _, m in FIGURES],
    "vs a year earlier": [change(ago[f], now[f], m) if ago is not None else "—" for f, _, m in FIGURES]}),
    hide_index=True, width="stretch", height=35 * (len(FIGURES) + 1) + 3)
note = (f"₹ crore; margin = that profit ÷ revenue. PBT (bei) = profit before exceptional items and tax. From Tata's "
        f"investor presentation for this quarter (file {now.source_file.replace(chr(92), '/').split('/')[-1]}), "
        "as first reported.")
if now.restated:
    note += " A later deck printed a different number for this quarter: see the list at the bottom of the page."
if prev is None or ago is None:
    note += (" No comparison where the quarter before or a year earlier wasn't printed on the same basis."
             if biz == "cv" else " No comparison where the earlier quarter isn't in the presentations read.")
st.caption(note)
if biz == "cv":
    st.caption(f"After the October 2025 split the truck company (TMCV) reports on a new basis: its own business in "
               f"India including the Tata Cummins engine joint operation. The CV-segment figures used before stop at "
               f"{t.quarter_text(d.quarter.iloc[-1])}; both are drawn below so the change is visible.")


def marks(fig):
    """The picked quarter (shaded), and the company split (PV and CV) or JLR's cyber incident, on a quarterly chart."""
    start = t.quarter_start(q)
    fig.add_vrect(x0=start, x1=start + pd.DateOffset(months=3), fillcolor=c.BLUE, opacity=0.1, line_width=0,
                  layer="below")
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
    """Per point: quarter text, growth, and the quarter + business a click picks."""
    return list(zip(frame.quarter.map(t.quarter_text), frame.revenue_yoy_pct.map(t.pct), frame.quarter, frame.business))


def pick_quarter(hit):
    """A bar or point was clicked: show that quarter in 'Pick a quarter' at the top of the page."""
    if hit:
        st.session_state[f"tata_fin_pick_{biz}"] = hit[2:4]
        t.drill_to(f"fin_{biz}", [])


# --- revenue --------------------------------------------------------------------------------------------------
c.section("Revenue every quarter", "₹ crore. Hover a bar for the change on the same quarter a year earlier; click "
          "it to show that quarter at the top of the page (shaded here)", icon="bar")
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
pick_quarter(t.drill_chart(fig, f"fin_{biz}", f"tata_fin_revenue_{biz}"))

# --- margins --------------------------------------------------------------------------------------------------
c.section("Profit margins", "Profit as a share of revenue: EBITDA before depreciation, EBIT after it (both before "
          "interest and tax). Click a point to show that quarter at the top of the page", icon="activity")
fig = go.Figure()
for frame, suffix, dash, symbol in ((d, "", "solid", "circle"), (alt, " (TMCV standalone)", "dash", "circle-open")):
    for col, name, color in (("ebitda_margin_pct", "EBITDA margin", c.BLUE), ("ebit_margin_pct", "EBIT margin", c.ORANGE)):
        if len(frame):
            fig.add_trace(go.Scatter(x=frame.mid, y=frame[col], mode="lines+markers", name=name + suffix,
                                     line=dict(color=color, width=2, dash=dash), marker=dict(size=8, symbol=symbol),
                                     customdata=hover_text(frame),
                                     hovertemplate="%{customdata[0]}: <b>%{y:.1f}%</b><extra>" + name + suffix
                                                   + "</extra>"))
fig.add_hline(y=0, line_color=c.AXIS, line_width=1)
fig = marks(c.style(fig, height=360, legend=True, y_title="% of revenue"))
fig.update_yaxes(ticksuffix="%")
pick_quarter(t.drill_chart(fig, f"fin_{biz}", f"tata_fin_margins_{biz}"))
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
