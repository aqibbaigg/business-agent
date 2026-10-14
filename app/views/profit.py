import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c

pc = c.table("profit_by_category")
cur = c.currency()
ld = c.loaded_dataset() or {}
_ml = c.table("margin_leakage_report")
c.page_header(
    "profit", "Profit & Pricing",
    "Where profit comes from, how customers react to <b>price</b>, whether <b>discounts</b> pay off, and "
    "which products are <b>losing margin</b>.",
    icon="dollar", eyebrow="Margins · prices · discounts",
    chips=[f"{c.fmt_money(pc.revenue.sum(), cur)} net sales" if pc is not None else None,
           "Real product cost" if ld.get("real_cost") else "Profit = minimum estimate",
           f"{len(_ml)} products losing margin" if _ml is not None else None])
if pc is None:
    c.not_available("profit_intelligence", "Profit analysis")
    st.stop()
c.limited_note("profit_intelligence", skip=("no real cost",))   # the cost note below covers that
st.info("Profit figures are an **estimated minimum**: this dataset has no real cost, so each product's cost is "
        "set at the low end of the prices it sold for. Real profit is at least this much."
        if not ld.get("real_cost") else
        "This dataset has real cost; the charts below still use the conservative minimum-profit estimate so "
        "results compare across datasets.", icon=":material/info:")

# --- headline ---------------------------------------------------------------
gross = pc.revenue.sum() + pc.discount_amount.sum()
k = st.columns(5)
k[0].metric("Net sales", c.fmt_money(pc.revenue.sum(), cur), icon=":material/payments:")
k[1].metric("Discounts given", c.fmt_money(pc.discount_amount.sum(), cur), icon=":material/sell:",
            help=f"{pc.discount_amount.sum() / gross * 100:.1f}% of shelf value" if gross else None)
k[2].metric("Minimum gross profit", c.fmt_money(pc.est_min_gross_profit.sum(), cur),
            icon=":material/account_balance_wallet:")
cov = pc.covered_revenue.sum()
k[3].metric("Minimum margin", f"{pc.est_min_gross_profit.sum() / cov * 100:.1f}%" if cov else "—", icon=":material/percent:",
            help="On the revenue that has a cost estimate")
k[4].metric("Revenue with a cost estimate", f"{cov / pc.revenue.sum() * 100:.1f}%", icon=":material/fact_check:")

# --- by category ---------------------------------------------------------------
c.section("By category", "Sales and minimum margin, side by side", icon="bar")
top = pc.sort_values("revenue", ascending=False).head(10).iloc[::-1]
a, b = st.columns(2)
fig = go.Figure(go.Bar(x=top.revenue, y=top.category, orientation="h", marker_color=c.BLUE,
                       text=[c.fmt_money(v, cur) for v in top.revenue], textposition="outside", cliponaxis=False,
                       hovertemplate="%{y}<br>" + cur + "%{x:,.0f} net sales<extra></extra>"))
c.label_room(fig, top.revenue, pad=0.25)
with a:
    c.show(c.style(fig, height=380, title="Net sales (top 10 categories)"))
fig = go.Figure(go.Bar(x=top.est_min_margin_pct, y=top.category, orientation="h", marker_color=c.BLUE,
                       text=[f"{v:.0f}%" if pd.notna(v) else "n/a" for v in top.est_min_margin_pct],
                       textposition="outside", cliponaxis=False,
                       hovertemplate="%{y}<br>%{x:.1f}% minimum margin<extra></extra>"))
c.label_room(fig, top.est_min_margin_pct)
with b:
    c.show(c.style(fig, height=380, title="Minimum margin, same categories"))
st.caption("Read across: a category with big sales but a thin margin brings revenue, a high-margin one brings profit.")

# --- discount simulator ------------------------------------------------------------
c.section("Discount what-if", "Try a smaller discount and see what happens to price, units, revenue and profit",
          icon="sliders")
dr = c.table("discount_optimization_recommendations")
if dr is None:
    c.not_available("discount_optimization", "Discount advice")
else:
    dopt = c.load_module("ml/profit_optimization/discount_optimization.py", "discount_optimization")
    dr = dr.sort_values("revenue", ascending=False)
    a, b = st.columns([1, 2])
    cat = a.selectbox("Category", dr.category)
    row = dr[dr.category == cat].iloc[0]
    max_cut = min(10.0, math.floor(row.avg_discount_pct * 2) / 2)
    if max_cut < 0.5:
        b.info(f"**{cat}** has almost no discount today ({row.avg_discount_pct:.1f}% on average): nothing to cut.")
    else:
        cut = a.slider("Reduce the average discount by (percentage points)", 0.5, max_cut,
                       value=min(dopt.TEST_CUT_PP, max_cut), step=0.5)
        price_pct, vol_pct = dopt.estimate_margin_upside(row, row.avg_discount_pct, cut)
        net_pct = ((1 + price_pct / 100) * (1 + vol_pct / 100) - 1) * 100
        usable = pd.notna(row.elasticity) and row.significant_at_5pct == True and row.elasticity <= 0  # noqa: E712
        with b.container(key="card_whatif"):
            st.markdown(f"**{cat}**: discount from **{row.avg_discount_pct:.1f}%** to "
                        f"**{row.avg_discount_pct - cut:.1f}%**")
            m = st.columns(4)
            m[0].metric("Price paid", f"{price_pct:+.1f}%")
            m[1].metric("Units sold", f"{vol_pct:+.1f}%")
            m[2].metric("Net revenue", f"{net_pct:+.1f}%")
            m[3].metric("≈ per year", c.fmt_money(row.revenue * net_pct / 100, cur),
                        help="Net revenue change × this category's sales over the data period")
            if "margin_pct" in row and pd.notna(row.margin_pct):        # profit view (older runs: revenue only)
                real = bool(row.margin_is_real)
                *_, dgp, be = dopt.profit_scenario(row.avg_discount_pct, row.elasticity if usable else 0.0,
                                                   row.margin_pct / 100, cut)
                gain = row.revenue_with_cost * dgp
                p = st.columns(4)
                p[0].metric("Profit ≈ per year" if real else "Profit ≈ per year (at most)", c.fmt_money(gain, cur),
                            help="Revenue change minus the cost of the units sold, over the data period. "
                                 + ("" if real else "Uses our lowest margin estimate, so this is the most the cut "
                                                    "could add; the gain shrinks as the real margin rises."))
                p[1].metric("Margin" if real else "Margin (lowest estimate)", f"{row.margin_pct:.0f}%",
                            help="Real gross margin" if real else
                                 "Our cost is the highest plausible cost, so the real margin is at least this")
                p[2].metric("Break-even margin", "any" if be == float("inf") else f"{be:.0%}",
                            help="The cut raises profit when the margin is below this. 'any': revenue rises too, so "
                                 "profit rises whatever the margin")
                if be == float("inf"):
                    word, verdict = "Rises", ("Profit rises at any margin: the cut raises revenue and saves cost."
                                              if usable else "If units stay the same, the cut is pure margin gain.")
                elif row.margin_pct / 100 >= be:
                    word, verdict = "Falls", (f"Profit falls: {'the' if real else 'even the lowest'} margin is above "
                                              "the break-even, so the revenue lost outweighs the cost saved.")
                elif real:
                    word, verdict = "Rises", ("Profit rises: the margin is below the break-even, so the cost saved "
                                              "outweighs the revenue lost.")
                else:
                    word, verdict = "Depends", (f"Profit rises if your real margin is below {be:.0%}: the "
                                                        "cut loses some revenue but saves more in cost.")
                p[3].metric("Profit", word, help="Judged with the margin shown")
                st.markdown(f":material/payments: **{verdict}**")
            if usable:
                kind = "very price-sensitive" if row.elasticity <= -1 else "not very price-sensitive"
                st.markdown(f"Customers here are **{kind}** (elasticity {row.elasticity:.2f}: a 1% price rise "
                            f"changes units sold by about {row.elasticity:.1f}%).")
            else:
                st.markdown("There is **no reliable evidence** of how customers here react to price, so units are "
                            "assumed to stay the same. Test the change in a few stores before rolling it out.")
            st.caption(c.esc(f"Model advice (judged by profit): **{row.recommendation}**. A planning estimate that "
                             "assumes the cost per unit stays the same, not a guarantee."))

    if "break_even_margin_pct" in dr:                          # every category's advice, judged by profit
        act = dr[~dr.recommendation.str.startswith("No action")]
        real = bool(act.margin_is_real.any())
        table = pd.DataFrame({
            "Category": act.category,
            "Advice": act.recommendation.str.split(" [(]").str[0],
            "Before (revenue only)": act.revenue_only_recommendation,
            "Break-even margin": ["—" if r.startswith("Test") else "any" if pd.isna(v) else f"{v:.0f}%"
                                  for v, r in zip(act.break_even_margin_pct, act.recommendation)],
            "Margin" if real else "Margin (lowest est.)": ["" if pd.isna(v) else f"{v:.0f}%" for v in act.margin_pct],
            "Revenue, 2-pt cut": [f"{v:+.1f}%" for v in act.scenario_net_revenue_change_pct],
            "Profit, 2-pt cut" if real else "Profit, 2-pt cut (at most)":
                ["" if pd.isna(v) else c.fmt_money(v, cur) for v in act.scenario_profit_change]})
        with st.expander(f"Advice for every category ({len(act)} with a discount to cut)", expanded=True):
            st.table(table, hide_index=True, border="horizontal")
            st.caption("Break-even margin: a cut raises profit when the margin is below it ('any': revenue rises "
                       "too; '—': no reliable price-sensitivity estimate, so units are assumed to stay the same). " + ("" if real else "Our margin is the lowest estimate, so the real one is at least "
                                                   "that: where it is below the break-even, the advice depends on "
                                                   "your real cost. ")
                       + "Test categories have no reliable price-sensitivity estimate: try a cut in a few stores "
                         "first.")

# --- price sensitivity -------------------------------------------------------------
el = c.table("price_elasticity_by_category")
c.section("Price sensitivity", "How much demand moves when price moves", icon="price")
if el is None:
    c.not_available("price_elasticity", "Price sensitivity")
else:
    sig = el[el.significant_at_5pct.astype(bool) & el.elasticity.notna()].sort_values("elasticity", ascending=False)
    if len(sig):
        group = ["Very sensitive (below −1)" if e <= -1 else "Less sensitive (−1 to 0)" if e <= 0
                 else "Unusual (positive)" for e in sig.elasticity]
        fig = go.Figure()
        for g, color in (("Very sensitive (below −1)", c.ORANGE), ("Less sensitive (−1 to 0)", c.BLUE),
                         ("Unusual (positive)", c.AXIS)):
            part = sig[[x == g for x in group]]
            if len(part):
                fig.add_bar(x=part.elasticity, y=part.category, orientation="h", name=g, marker_color=color,
                            text=[f"{v:.2f}" for v in part.elasticity], textposition="outside", cliponaxis=False,
                            hovertemplate="%{y}<br>elasticity %{x:.2f}<extra></extra>")
        fig.update_yaxes(categoryorder="array", categoryarray=list(sig.category))
        c.label_room(fig, sig.elasticity, pad=0.12)
        c.show(c.style(fig, height=max(260, 34 * len(sig) + 80), legend=True,
                       title="How much demand moves when price moves (statistically reliable categories)"))
        st.caption("−2.0 means: raise the price 1% and units drop about 2%. Discounts drive real volume in the "
                   "very sensitive categories; elsewhere they mostly give margin away.")
    rest = el[~el.category.isin(sig.category)] if len(sig) else el
    if len(rest):
        st.caption("No reliable estimate (too little price variation or data): " + ", ".join(rest.category))

# --- margin leakage -----------------------------------------------------------------
c.section("Margin leakage", "Products whose margin is really falling, and why", icon="trending_down")
ml = c.table("margin_leakage_report")
if ml is None:
    c.not_available("margin_leakage", "Margin leakage")
elif not len(ml):
    st.success("No product shows a margin decline strong enough to rule out normal ups and downs.",
               icon=":material/check_circle:")
else:
    st.caption(f"**{len(ml)} products** have a statistically significant margin decline (normal month-to-month "
               "noise is ruled out). Each decline is split into price, discount and cost effects.")
    a, b = st.columns([1, 2])
    drv = ml.likely_driver.str.replace(r" \(.*\)", "", regex=True).value_counts().iloc[::-1]
    fig = go.Figure(go.Bar(x=drv.values, y=drv.index, orientation="h", marker_color=c.BLUE,
                           text=drv.values, textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}<br>%{x} products<extra></extra>"))
    c.label_room(fig, drv.values)
    with a:
        c.show(c.style(fig, height=260, title="Main cause of the decline"))
    with b:
        t = ml.sort_values("margin_change_pts")[["product_name", "est_min_margin_pct_earlier",
                                                 "est_min_margin_pct_recent", "margin_change_pts", "likely_driver"]]
        t["likely_driver"] = t.likely_driver.str.replace(r" \(.*\)", "", regex=True)
        t = t.rename(columns={"product_name": "Product", "category": "Category",
                              "est_min_margin_pct_earlier": "Before", "est_min_margin_pct_recent": "Now",
                              "margin_change_pts": "Change", "likely_driver": "Main cause"})
        pct = lambda label: st.column_config.NumberColumn(label, format="%.1f", width="small")  # noqa: E731
        st.dataframe(t, hide_index=True, height=260, column_config={
            "Before": pct("Before (%)"), "Now": pct("Now (%)"), "Change": pct("Change (pts)")})
        st.download_button("Download the list (CSV)", t.to_csv(index=False), "margin_leakage.csv",
                           mime="text/csv", icon=":material/download:")

# --- monthly ---------------------------------------------------------------------------
wf = c.table("monthly_margin_waterfall")
if wf is not None and len(wf):
    c.section("Month by month", "Minimum gross profit per month", icon="calendar")
    fig = go.Figure(go.Scatter(x=wf.year_month.astype(str), y=wf.est_min_gross_profit, mode="lines+markers",
                               line=dict(color=c.BLUE, width=2), marker=dict(size=8),
                               hovertemplate="%{x}<br>" + cur + "%{y:,.0f} minimum gross profit<extra></extra>"))
    c.show(c.style(fig, height=300, title="Minimum gross profit per month (products with a cost estimate)"))
