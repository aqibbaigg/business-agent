from collections import Counter

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c

ld = c.loaded_dataset()
s = c.warehouse_summary()
cur = c.currency()

c.page_header(
    "overview", "Business Agent",
    "Sales data in, answers out: <b>what will sell</b>, <b>which customers may leave</b>, and "
    "<b>where profit is won or lost</b>. Load data on <b>Data &amp; Run</b>, then explore the results.",
    icon="dashboard", eyebrow="AI sales intelligence",
    ticker=["What will sell next month?", "Which customers may stop buying?", "Where is profit won or lost?",
            "Do our discounts pay off?"], ticker_label="Ask it",
    chips=[ld["dataset"] if ld else "The Complete Journey",
           f"{c.friendly_date(s.date_from)} – {c.friendly_date(s.date_to)}",
           f"Loaded {pd.Timestamp(ld['loaded_at']):%d %b %Y}" if ld else None,
           "Real product cost" if ld and ld.get("real_cost") else "Profit = minimum estimate"])

# --- what is loaded ---------------------------------------------------
k = st.columns(3) + st.columns(3)
k[0].metric("Customers", c.fmt_int(s.customers), icon=":material/group:")
k[1].metric("Transactions", c.fmt_compact(s.transactions), icon=":material/receipt_long:", help=f"{c.fmt_int(s.transactions)} shopping trips")
k[2].metric("Items sold", c.fmt_compact(s.lines), icon=":material/shopping_cart:",
            help=f"{c.fmt_int(s.lines)} sales lines (one product in one transaction)")
k[3].metric("Net sales", c.fmt_money(s.revenue, cur), icon=":material/payments:", help=c.fmt_money(s.revenue, cur, short=False))
k[4].metric("Products", c.fmt_compact(s.products), icon=":material/inventory_2:")
k[5].metric("Stores", c.fmt_int(s.stores) if s.stores else "—", icon=":material/storefront:")

# --- headline results -------------------------------------------------
c.section("Headline results", "The most important number from each model", icon="target")
h = st.columns(4)

fc = c.table("demand_forecast_output")
with h[0].container(key="card_demand"):
    c.card_head("Demand", "trending", "forecast")
    st.metric("Units forecast, next 30 days", c.fmt_int(fc.forecast_30d.sum()) if fc is not None else "—",
              help=f"Sum over the {len(fc)} forecast products" if fc is not None else None)
    st.page_link("views/forecast.py", label="Open forecast", icon=":material/arrow_forward:")

sc = c.table("customer_scorecard")
with h[1].container(key="card_risk"):
    c.card_head("Customers at risk", "users", "customers")
    st.metric("High churn risk", c.fmt_int((sc.risk_tier == "High").sum()) if sc is not None else "—",
              help="Top 10% of customers by predicted churn risk")
    st.page_link("views/customers.py", label="Open customers", icon=":material/arrow_forward:")

pc = c.table("profit_by_category")
with h[2].container(key="card_profit"):
    c.card_head("Profit", "dollar", "profit")
    margin = (pc.est_min_gross_profit.sum() / pc.covered_revenue.sum() * 100
              if pc is not None and pc.covered_revenue.sum() > 0 else None)
    st.metric("Estimated minimum margin", f"{margin:.1f}%" if margin is not None else "—",
              help="Minimum gross profit ÷ the revenue that has a cost estimate")
    st.page_link("views/profit.py", label="Open profit", icon=":material/arrow_forward:")

ml = c.table("margin_leakage_report")
with h[3].container(key="card_leak"):
    c.card_head("Margin leakage", "trending_down", "quality")
    st.metric("Products losing margin", c.fmt_int(len(ml)) if ml is not None else "—",
              help="Products with a statistically significant margin decline (normal ups and downs ruled out)")
    st.page_link("views/profit.py", label="See which products", icon=":material/arrow_forward:")

# --- sales pulse ------------------------------------------------------
wk = c.weekly_sales()
if len(wk) >= 4:
    c.section("Sales pulse", "Week by week across the data period. Hover any week; drag across the chart to "
              "zoom in, double-click to zoom out.", icon="activity")
    a, b, _ = st.columns([1.1, 1.25, 1])
    span = a.segmented_control("Period", ["Full period", "6 months", "3 months"], default="Full period",
                               required=True, key="pulse_span", label_visibility="collapsed")
    measure = b.segmented_control("Measure", ["Net sales", "Shopping trips", "Shoppers"], default="Net sales",
                                  required=True, key="pulse_measure", label_visibility="collapsed")
    col, unit = {"Net sales": ("revenue", "net sales"), "Shopping trips": ("trips", "shopping trips"),
                 "Shoppers": ("shoppers", "shoppers")}[measure]
    d = wk if span == "Full period" else wk.tail(26 if span == "6 months" else 13)
    show_v = (lambda v: c.fmt_money(v, cur)) if col == "revenue" else c.fmt_int
    peak, avg = d.loc[d[col].idxmax()], d[col].mean()

    fig = go.Figure(go.Scatter(
        x=d.week, y=d[col], mode="lines", name=measure, line=dict(color=c.BLUE, width=2),
        fill="tozeroy", fillcolor="rgba(42, 120, 214, 0.10)",
        customdata=[show_v(v) for v in d[col]],
        hovertemplate="<b>%{customdata}</b> " + unit + "<extra></extra>"))
    fig.add_scatter(x=[peak.week], y=[peak[col]], mode="markers", hoverinfo="skip", showlegend=False,
                    marker=dict(size=10, color=c.BLUE, line=dict(width=2, color="#ffffff")))
    fig.add_annotation(x=peak.week, y=peak[col], text=f"<b>Best week</b> · {show_v(peak[col])}", showarrow=False,
                       yshift=18, font=dict(color=c.INK, size=12),
                       xanchor="right" if peak.week > d.week.iloc[len(d) * 3 // 4] else "center")
    fig.add_hline(y=avg, line_width=1, line_color=c.AXIS)
    fig.add_annotation(xref="paper", x=1, y=avg, xanchor="left", xshift=8, showarrow=False, align="left",
                       text=f"Average<br><b>{show_v(avg)}</b>", font=dict(color=c.INK2, size=11))
    c.style(fig, height=330, title=f"{measure} per week", y_title=None)
    fig.update_layout(hovermode="x unified", margin_r=84)          # room for the average label on the right
    fig.update_xaxes(showspikes=True, spikemode="across", spikesnap="data", spikethickness=1, spikedash="solid",
                     spikecolor=c.AXIS, hoverformat="Week of %d %b %Y")
    fig.update_yaxes(rangemode="tozero", range=[0, d[col].max() * 1.2],
                     tickprefix=cur if col == "revenue" else "", tickformat="~s")
    c.show(fig, key="pulse")
    st.caption(c.esc(f"Busiest week: {peak.week:%d %b %Y} with {show_v(peak[col])} {unit}. "
                     f"Average week: {show_v(avg)}."))
    with st.expander("Show the numbers"):
        table_ = d[["week", "revenue", "trips", "shoppers"]].rename(columns={
            "week": "Week starting", "revenue": "Net sales", "trips": "Shopping trips", "shoppers": "Shoppers"})
        st.dataframe(table_, hide_index=True, height=280, column_config={
            "Week starting": st.column_config.DateColumn(format="DD MMM YYYY"),
            "Net sales": st.column_config.NumberColumn(format="localized")})
        st.download_button("Download weekly sales (CSV)", table_.to_csv(index=False), "weekly_sales.csv",
                           mime="text/csv", icon=":material/download:")

# --- what each model can do with this data ----------------------------
c.section("What each model can do with this data",
          "<b>Ready</b>: runs normally · <b>Limited</b>: runs, but some inputs are missing · "
          "<b>Blocked</b>: not enough data, so it is skipped", icon="cpu")
LOOK = {"demand_forecast": ("trending", "forecast"), "churn_prediction": ("users", "customers"),
        "segmentation": ("pie", "customers"), "customer_lifetime_value": ("dollar", "customers"),
        "profit_intelligence": ("dollar", "profit"), "price_elasticity": ("sliders", "profit"),
        "discount_optimization": ("tag", "profit"), "margin_leakage": ("trending_down", "quality"),
        "powerbi_export": ("layers", "data")}
mods = ld.get("modules", {}) if ld else {}
counts = Counter((c.module_status(k)[0] if mods else "READY") for k in c.MODULE_NAMES)
st.html(c.status_bar([("ready", counts["READY"], c.GOOD), ("limited", counts["LIMITED"], c.WARNING),
                      ("blocked", counts["BLOCKED"], c.CRITICAL)]))
cols = st.columns(3)
for i, (key, name) in enumerate(c.MODULE_NAMES.items()):
    status, reasons = c.module_status(key) if mods else ("READY", [])
    with cols[i % 3].container(key=f"card_mod_{key}"):
        c.card_head(name, *LOOK.get(key, ("layers", "data")))
        st.markdown(c.STATUS_BADGE[status])
        st.caption(reasons[0] if reasons else
                   "All needed inputs are present." if status == "READY" else "Some inputs are missing.")
        if key == "powerbi_export" and not c.SETTINGS.get("pipeline", {}).get("power_bi_export", True):
            st.caption(":material/pause_circle: Switched off for now (`power_bi_export` in "
                       "config/pipeline_settings.toml): runs skip it.")

# --- last checks --------------------------------------------------------
vr = c.read_json(c.REPORTS / "validation_report.json")
if vr:
    s_ = vr["summary"]
    good = vr["overall_status"].startswith("PASS")
    msg = (f"**Last data validation: {vr['overall_status']}** — {s_['passed']} of {s_['checks']} checks passed"
           + (f", {s_.get('skipped', 0)} skipped" if s_.get("skipped") else "")
           + f" ({pd.Timestamp(vr['generated_at']):%d %b %Y, %H:%M}). Details on **Data Quality**.")
    (st.success if good else st.error)(msg, icon=":material/verified:" if good else ":material/error:")

health = c.table("model_health_checks")
if health is not None and len(health):
    rank = {"PROBLEM": 0, "WATCH": 1, "GOOD": 2}
    words = {"PROBLEM": "problem", "WATCH": "worth a look", "GOOD": "healthy"}
    state = {m: min((s for s in g.status if s in rank), key=rank.get, default="GOOD") for m, g in health.groupby("model")}
    worst = min(state.values(), key=rank.get)
    msg = ("**Model health:** " + " · ".join(f"{m} {words[s]}" for m, s in state.items())
           + ". Details on **Model Health**.")
    {"GOOD": st.success, "WATCH": st.warning, "PROBLEM": st.error}[worst](
        msg, icon={"GOOD": ":material/health_and_safety:", "WATCH": ":material/visibility:",
                   "PROBLEM": ":material/error:"}[worst])
