import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c

sc, seg = c.table("customer_scorecard"), c.table("customer_segments")
feats, feats_now = c.table("customer_features"), c.table("customer_features_current")   # training / today
reasons = c.table("customer_churn_reasons")
cur = c.currency()
cs = c.SETTINGS["customer_scoring"]
cutoff, scored_on = c.scoring_cutoff(), c.scoring_date()
days = cs["label_window_days"]
ev = c.read_json(c.REPORTS / "churn_model_evaluation.json") or {}
_best = ev.get("results", {}).get(ev.get("selected_model"), {})

c.page_header(
    "customers", "Customers",
    f"Which customers are likely to <b>stop buying in the next {days} days</b>, how <b>valuable</b> each one "
    f"is, why, and which <b>groups</b> they fall into.",
    icon="users", eyebrow="Churn · segments · lifetime value",
    chips=[f"{c.fmt_int(len(sc))} customers scored" if sc is not None else None,
           f"Scored as of {c.friendly_date(scored_on)} · next {days} days",
           f"Churn model ROC-AUC {_best['roc_auc']:.2f}" if "roc_auc" in _best else None])

SEGMENT_MEANING = {
    "Champions": "Bought very recently, buy often and spend the most",
    "Loyal Customers": "Buy often and recently",
    "At-Risk High Value": "Big spenders who have started to drift away",
    "Needs Attention": "Average customers who are slowing down",
    "Regular": "Steady, middle-of-the-road customers",
    "New / Promising": "Bought recently but only a few times so far",
    "Lost / Dormant": "Have not bought for a long time and rarely did",
}

if sc is None:
    c.not_available("churn_prediction", "Customer scoring")
    if seg is None:
        st.stop()
else:
    c.limited_note("churn_prediction")
    # --- headline ---------------------------------------------------------
    k = st.columns(5)
    k[0].metric("Customers", c.fmt_int(len(sc)), icon=":material/group:", help="Customers scored by the churn model")
    if "churn_rate" in ev:
        k[1].metric(f"Stopped buying, last {days} days", f"{ev['churn_rate'] * 100:.1f}%",
                    icon=":material/person_remove:",
                    help=f"Share of customers with no purchase in the {days} days after {c.friendly_date(cutoff)}: "
                         f"the period the model learned from and was tested on")
    k[2].metric(f"Expected to stop, next {days} days", c.fmt_int(round(sc.churn_risk_score.sum())),
                icon=":material/trending_down:",
                help=f"Sum of every customer's chance of no purchase in the {days} days after "
                     f"{c.friendly_date(scored_on)} ({sc.churn_risk_score.mean():.1%} of customers)")
    k[3].metric("High risk", c.fmt_int((sc.risk_tier == "High").sum()), icon=":material/warning:",
                help=f"Top {cs['high_risk_share']:.0%} of customers by predicted risk: the call list")
    k[4].metric("Priority list", c.fmt_int(sc.priority_flag.astype(bool).sum()), icon=":material/flag:",
                help="Above-median spend AND high or medium churn risk")

    # --- risk filter ----------------------------------------------------------
    c.section("Filter by risk", "Show only high, medium or low-risk customers in the sections below", icon="sliders")
    sc = sc.sort_values("churn_risk_score", ascending=False).reset_index(drop=True)
    choice_t = st.segmented_control("Risk group", ["All customers", "High risk", "Medium risk", "Low risk"],
                                    default="All customers", required=True, key="risk_filter",
                                    label_visibility="collapsed")
    tier = None if choice_t == "All customers" else choice_t.split()[0]
    view = sc if tier is None else sc[sc.risk_tier == tier]
    group = "all customers" if tier is None else f"{tier.lower()}-risk customers"

    # --- the chosen group --------------------------------------------------------
    c.section("Customers in this group", f"{c.fmt_int(len(view))} {group}, highest value at risk first",
              icon="list")
    if view.empty:
        st.info("No customers in this group for the loaded dataset.", icon=":material/info:")
    else:
        g = st.columns(4)
        g[0].metric("Customers", c.fmt_int(len(view)), icon=":material/group:",
                    help=f"{len(view) / len(sc):.0%} of all scored customers")
        g[1].metric("Average chance of stopping", f"{view.churn_risk_score.mean():.0%}",
                    icon=":material/trending_down:")
        g[2].metric("Value at risk", c.fmt_money(view.value_at_risk.sum(), cur), icon=":material/money_off:",
                    help="Sum over the group of spend in the last "
                         f"{cs['history_window_days']} days × chance of stopping")
        g[3].metric("Median lifetime value", c.fmt_money(view.projected_min_clv.median(), cur),
                    icon=":material/savings:")
        lst = view.sort_values("value_at_risk", ascending=False)[
            ["customer_code", "risk_tier", "churn_risk_score", "rfm_segment", "projected_min_clv", "value_at_risk",
             "recency_days", "frequency", "monetary_net", "priority_flag"]].rename(columns={
                "customer_code": "Customer", "risk_tier": "Risk", "churn_risk_score": "Chance of stopping",
                "rfm_segment": "Segment", "projected_min_clv": "Lifetime value", "value_at_risk": "Value at risk",
                "recency_days": "Days since last purchase", "frequency": "Trips", "monetary_net": "Spend",
                "priority_flag": "Priority"})
        lst["Priority"] = lst.Priority.astype(bool)
        st.dataframe(lst, hide_index=True, height=360, column_config={
            "Chance of stopping": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
            "Lifetime value": st.column_config.NumberColumn(format="localized"),
            "Value at risk": st.column_config.NumberColumn(format="localized"),
            "Spend": st.column_config.NumberColumn(format="localized")})
        st.download_button(f"Download these {len(lst):,} customers (CSV)", lst.to_csv(index=False),
                           f"customers_{(tier or 'all').lower()}_risk.csv", mime="text/csv",
                           icon=":material/download:")

    if view.empty:
        st.stop()
    names = {r.customer_id: f"{r.customer_code} · {r.risk_tier} risk ({r.churn_risk_score:.0%})"
             for r in view.itertuples()}

    # --- risk map -------------------------------------------------------------
    c.section("Risk map", f"Each dot is a customer: chance of stopping (across) against spend in the last "
              f"{cs['history_window_days']} days (up). <b>Click a dot</b> to look that customer up below.",
              icon="target")
    pts = view.assign(x=view.churn_risk_score.clip(lower=0.001), y=view.monetary_net.clip(lower=1))
    fig = go.Figure()
    for t_ in ("Low", "Medium", "High"):                       # high risk drawn last, on top
        part = pts[pts.risk_tier == t_]
        if not len(part):
            continue
        fig.add_scatter(
            x=part.x, y=part.y, mode="markers", name=f"{t_} risk",
            marker=dict(size=8, color=c.RISK_COLORS[t_], opacity=0.85, line=dict(width=1.5, color="#ffffff")),
            selected=dict(marker=dict(size=14, opacity=1)), unselected=dict(marker=dict(opacity=0.22)),
            customdata=part[["customer_id", "customer_code", "churn_risk_score", "monetary_net",
                             "value_at_risk"]].values,
            hovertemplate=("<b>%{customdata[1]}</b> · " + t_ + " risk<br>Chance of stopping %{customdata[2]:.0%}"
                           f"<br>Spend, last {cs['history_window_days']} days {cur}" + "%{customdata[3]:,.0f}"
                           f"<br>Value at risk {cur}" + "%{customdata[4]:,.0f}<extra></extra>"))
    # the priority list = high or medium risk AND above-median spend: the top-right corner
    thr = sc.loc[sc.risk_tier.isin(["High", "Medium"]), "churn_risk_score"].min()
    med_spend, top = sc.monetary_net.median(), max(pts.y.max(), sc.monetary_net.median()) * 1.6
    if pd.notna(thr) and thr > 0:
        fig.add_shape(type="rect", x0=thr, x1=1, y0=med_spend, y1=top, line_width=0, layer="below",
                      fillcolor="rgba(109, 40, 217, 0.07)")
        n_pri = int(sc.priority_flag.astype(bool).sum())
        fig.add_annotation(x=math.log10(thr), y=math.log10(top), xanchor="left", yanchor="top", showarrow=False,
                           xshift=8, yshift=-6, align="left", font=dict(color=c.INK2, size=12),
                           text=f"<b>Priority zone</b> · {n_pri:,} customers<br>high or medium risk, above-median spend")
    c.style(fig, height=430, title="Chance of stopping vs spend", legend=True)
    fig.update_xaxes(type="log", range=[-3.08, 0.06], tickvals=[0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1],
                     ticktext=["0.1%", "0.3%", "1%", "3%", "10%", "30%", "100%"], title_text="Chance of stopping",
                     showgrid=True, gridcolor=c.GRID)
    fig.update_yaxes(type="log", range=[-0.25, math.log10(top) + 0.02], tickvals=[1, 10, 100, 1000, 10000],
                     ticktext=["under " + cur + "1", cur + "10", cur + "100", cur + "1K", cur + "10K"],
                     title_text=f"Spend, last {cs['history_window_days']} days")
    fig.update_layout(hovermode="closest", dragmode="zoom")
    ev_map = c.show(fig, key=f"riskmap_{(tier or 'all').lower()}", on_select="rerun", selection_mode="points")
    picked = ev_map.selection.points if ev_map and ev_map.selection else []
    if picked and picked[0].get("customdata"):
        pid = int(picked[0]["customdata"][0])
        token = (tier, pid)
        if pid in names and st.session_state.get("_risk_map_pick") != token:
            st.session_state["_risk_map_pick"] = token
            st.session_state["lookup_customer"] = names[pid]
            st.toast(f"Showing {names[pid].split(' · ')[0]} below", icon=":material/person_search:")
    st.caption("Both axes are on a log scale so every group is visible. Customers with no spend in the period sit "
               "on the bottom line. Double-click the chart to zoom out; click empty space to clear a selection.")

    # --- one customer -------------------------------------------------------
    c.section("Look up a customer", f"Riskiest first, from {group}: type a customer ID to search", icon="person")
    if st.session_state.get("lookup_customer") not in names.values():
        st.session_state.pop("lookup_customer", None)          # the filter changed: start from the riskiest
    choice = st.selectbox("Customer (riskiest first; type to search)", list(names.values()), key="lookup_customer")
    pick = {v: k_ for k_, v in names.items()}[choice]
    r = sc[sc.customer_id == pick].iloc[0]
    with st.container(key="card_customer"):
        tier_badge = {"High": ":red-badge[High risk]", "Medium": ":orange-badge[Medium risk]",
                      "Low": ":green-badge[Low risk]"}[r.risk_tier]
        st.markdown(f"#### {r.customer_code} &nbsp; {tier_badge}"
                    + (" &nbsp; :violet-badge[:material/flag: Priority follow-up]" if bool(r.priority_flag) else ""))
        m = st.columns(3)
        m[0].metric("Chance of stopping", f"{r.churn_risk_score:.0%}",
                    help=f"Probability of no purchase in the {days} days after {c.friendly_date(scored_on)}")
        m[1].metric("Lifetime value (min.)", c.fmt_money(r.projected_min_clv, cur),
                    help="Projected minimum profit over the customer's expected remaining lifetime")
        m[2].metric("Value at risk", c.fmt_money(r.value_at_risk, cur),
                    help=f"Spend in the last {cs['history_window_days']} days × chance of stopping: the spend "
                         f"expected to be lost if nothing is done. The call list is sorted by it.")
        st.markdown(f"**Segment:** {r.rfm_segment}"
                    + (f" — {SEGMENT_MEANING[r.rfm_segment].lower()}" if r.rfm_segment in SEGMENT_MEANING else "")
                    + f" &nbsp;·&nbsp; **Spend tier:** {r.customer_segment}")

        f = feats_now[feats_now.customer_id == pick] if feats_now is not None else pd.DataFrame()
        f = f.iloc[0] if len(f) else None
        rs = reasons[reasons.customer_id == pick] if reasons is not None else pd.DataFrame()
        if f is not None and len(rs):
            hist_days, half = cs["history_window_days"], cs["history_window_days"] // 2
            when = c.friendly_date(scored_on)
            since_start = (cutoff - pd.Timestamp(c.warehouse_summary().date_from)).days   # tenure cap (see pipeline)

            def detail(key):
                """The customer's own numbers behind a factor, in plain words."""
                if key == "activity":
                    trips = f"{f.frequency:.0f} trip{'' if f.frequency == 1 else 's'}"
                    return f"{trips} and {c.fmt_money(f.monetary_net, cur)} spent in the last {hist_days} days"
                if key == "trend":
                    return (f"{f.order_count_trend:+.0f} trips in the last {half} days compared with the {half} before; "
                            f"spend per trip {f.aov_trend_pct:+.0f}%")
                if key == "recency":
                    return f"last purchase {f.recency_days:.0f} days before {when}"
                if key == "tenure":
                    return ("a customer since the data begins" if f.tenure_days >= since_start
                            else f"first purchase {f.tenure_days:.0f} days ago")
                if key == "variety":
                    return f"{f.n_categories_purchased:.0f} departments shopped"
                if key == "discounts":
                    return f"average discount {f.avg_discount_pct:.1f}%"
                if key == "regularity":
                    return ("only one trip, so no visit pattern yet" if pd.isna(f.purchase_consistency_std)
                            else f"days between trips vary by about {f.purchase_consistency_std:.0f}")
                return "other inputs combined"

            st.markdown(f"**Why this score** · what pushes this customer's risk up or down compared with an "
                        f"average customer (behaviour in the {hist_days} days before {when})")
            a, b = st.columns([1.15, 1])
            ups = rs[rs.contribution > 0.05].sort_values("contribution", ascending=False).head(3)
            downs = rs[rs.contribution < -0.05].sort_values("contribution").head(2)
            lines = [f"- :orange-badge[:material/arrow_upward: raises risk] **{x.factor_label}**: {c.esc(detail(x.factor))}"
                     for x in ups.itertuples()]
            lines += [f"- :blue-badge[:material/arrow_downward: lowers risk] **{x.factor_label}**: "
                      f"{c.esc(detail(x.factor))}" for x in downs.itertuples()]
            a.markdown("\n".join(lines) if lines else "No single factor stands out: this customer looks like an "
                                                      "average customer.")
            order = rs.sort_values("contribution")
            fig = go.Figure(go.Bar(
                x=order.contribution, y=order.factor_label, orientation="h",
                marker_color=[c.ORANGE if v > 0 else c.BLUE for v in order.contribution],
                customdata=[detail(k_) for k_ in order.factor],
                hovertemplate="<b>%{y}</b><br>%{customdata}<extra></extra>"))
            c.style(fig, height=56 + 30 * len(order), title="What moves this customer's score")
            fig.update_xaxes(showticklabels=False, zeroline=True, zerolinecolor=c.AXIS, zerolinewidth=1,
                             title_text="← lowers risk          raises risk →", title_font=dict(size=12, color=c.MUTED))
            fig.update_layout(bargap=0.3, margin=dict(l=8, r=8, t=44, b=34))
            with b:
                c.show(fig, key="customer_reasons")
            st.caption("Orange pushes the chance of stopping up, blue pulls it down; the longer the bar, the stronger "
                       "the push. These are the model's own weights for this customer, not a rule of thumb.")

        if f is not None and feats is not None and "churned" in feats:
            with st.expander("Compare with typical customers"):
                measures = [("recency_days", "Days since last purchase", "{:.0f}"),
                            ("frequency", "Shopping trips", "{:.0f}"),
                            ("monetary_net", "Spend", cur + "{:,.0f}"),
                            ("avg_order_value", "Spend per trip", cur + "{:,.2f}"),
                            ("n_categories_purchased", "Departments shopped", "{:.0f}"),
                            ("order_count_trend", f"Trips: last {cs['history_window_days'] // 2} days minus the "
                                                  f"{cs['history_window_days'] // 2} before", "{:+.0f}")]
                stayed = feats[feats.churned == 0].median(numeric_only=True)
                left_ = feats[feats.churned == 1].median(numeric_only=True)
                rows = []
                for col, name, fmt in measures:
                    if col not in f:
                        continue
                    v, s_, l_ = f[col], stayed[col], left_[col]
                    like = "customers who left" if abs(v - l_) < abs(v - s_) else "customers who stayed"
                    rows.append({"Measure": name, "This customer, now": fmt.format(v), "Typical customer who stayed":
                                 fmt.format(s_), "Typical customer who left": fmt.format(l_), "Looks like": like})
                st.table(pd.DataFrame(rows), hide_index=True, border="horizontal")
                st.caption(f"This customer: the {cs['history_window_days']} days before {c.friendly_date(scored_on)}. "
                           f"Typical customers: the {cs['history_window_days']} days before "
                           f"{c.friendly_date(cutoff)}, split by whether they then bought again within {days} days.")

    # --- risk tiers ---------------------------------------------------------
    c.section("Risk tiers", "Who to contact first", icon="bar")
    a, b = st.columns([3, 2])
    tiers = sc.groupby("risk_tier").agg(n=("customer_id", "size"), avg=("churn_risk_score", "mean"),
                                        var=("value_at_risk", "sum")).reindex(["High", "Medium", "Low"]).dropna()
    fig = go.Figure(go.Bar(
        x=[f"{t} risk" for t in tiers.index], y=tiers.n, marker_color=[c.RISK_COLORS[t] for t in tiers.index],
        marker_opacity=[1 if tier in (None, t) else 0.3 for t in tiers.index],   # fade tiers outside the filter
        text=[f"{int(n):,} · avg {a_:.0%}" for n, a_ in zip(tiers.n, tiers.avg)], textposition="outside",
        cliponaxis=False, customdata=tiers["var"],
        hovertemplate="%{x}<br>%{y:,} customers<br>value at risk: " + cur + "%{customdata:,.0f}<extra></extra>"))
    c.label_room(fig, tiers.n, axis="y", pad=0.15)
    with a:
        c.show(c.style(fig, height=300, title="Customers per risk tier", y_title="Customers"))
    with b:
        st.markdown(f"- **High** = top {cs['high_risk_share']:.0%} by risk: call these first.\n"
                    f"- **Medium** = next {cs['medium_risk_share']:.0%}: worth a reminder or an offer.\n"
                    f"- **Low** = everyone else.\n\nThe percentage on each bar is the average chance of "
                    f"stopping in that tier.")
        call = sc[sc.risk_tier == "High"].sort_values("value_at_risk", ascending=False)[
            ["customer_code", "rfm_segment", "churn_risk_score", "projected_min_clv", "value_at_risk",
             "recency_days", "frequency", "monetary_net"]].rename(columns={
                "customer_code": "Customer", "rfm_segment": "Segment", "churn_risk_score": "Chance of stopping",
                "projected_min_clv": "Lifetime value", "value_at_risk": "Value at risk",
                "recency_days": "Days since last purchase", "frequency": "Trips", "monetary_net": "Spend"})
        st.download_button(f"Download the call list ({len(call):,} high-risk customers)", call.to_csv(index=False),
                           "call_list_high_risk.csv", mime="text/csv", icon=":material/download:")

    with st.expander("How good is the churn model?"):
        st.caption(f"How it was tested: the model saw behaviour up to {c.friendly_date(cutoff)} and predicted who "
                   f"would not buy again by {c.friendly_date(scored_on)}; every customer was predicted by a model that "
                   f"never saw them (cross-validation). The scores on this page apply that model to behaviour up to "
                   f"{c.friendly_date(scored_on)}, so they look {days} days ahead.")
        res = ev.get("results", {})
        names = {"logistic_regression": "Logistic regression", "random_forest": "Random forest", "xgboost": "XGBoost"}
        a, b = st.columns(2)
        if res:
            acc = pd.DataFrame([{"model": names.get(k_, k_), "pr": v["pr_auc"], "chosen": k_ == ev.get("selected_model")}
                                for k_, v in res.items()])
            acc.loc[len(acc)] = ["Random guess", ev.get("churn_rate", 0), False]
            acc = acc.sort_values("pr")
            fig = go.Figure(go.Bar(x=acc.model, y=acc.pr, marker_color=[c.BLUE if x else c.AXIS for x in acc.chosen],
                                   text=[f"{v:.2f}" for v in acc.pr], textposition="outside", cliponaxis=False,
                                   hovertemplate="%{x}<br>PR-AUC %{y:.3f}<extra></extra>"))
            c.label_room(fig, acc.pr, axis="y", pad=0.15)
            with a:
                c.show(c.style(fig, height=300, title="Finding real churners (PR-AUC, higher is better)"))
                st.caption("Blue = the model in use. Tested with cross-validation: every customer is scored by a "
                           "model that never saw them.")
            chosen = res.get(ev.get("selected_model"), {})
            cl = pd.DataFrame(chosen.get("call_list", []))
            if len(cl):
                x = [f"Top {s_:.0%}" for s_ in cl.top_share]
                fig = go.Figure()
                fig.add_bar(x=x, y=cl.precision * 100, name="Hit rate (really churned)", marker_color=c.BLUE,
                            text=[f"{v:.0f}%" for v in cl.precision * 100], textposition="outside", cliponaxis=False)
                fig.add_bar(x=x, y=cl.recall * 100, name="Churners caught", marker_color=c.ORANGE,
                            text=[f"{v:.0f}%" for v in cl.recall * 100], textposition="outside", cliponaxis=False)
                fig.update_layout(barmode="group", bargroupgap=0.08)
                c.label_room(fig, list(cl.precision * 100) + list(cl.recall * 100), axis="y", pad=0.15)
                with b:
                    c.show(c.style(fig, height=300, title="If we call the riskiest customers…", legend=True,
                                   y_title="%"))
                    st.caption("A bigger list catches more churners, but more of the calls reach customers who "
                               "would have stayed anyway.")
        fi = ev.get("feature_importance")
        if fi:
            nice = {"est_min_gross_profit": "Profit they bring", "frequency": "Shopping trips",
                    "order_count_trend": "Trips rising or falling", "recency_days": "Days since last purchase",
                    "tenure_days": "Days as a customer", "monetary_net": "Spend", "avg_discount_pct": "Discount use",
                    "aov_trend_pct": "Basket size trend", "est_cost_coverage_pct": "Cost-estimate coverage",
                    "n_categories_purchased": "Departments shopped", "purchase_consistency_std": "Visit regularity",
                    "avg_order_value": "Spend per trip"}
            top = pd.DataFrame(fi[:10], columns=["f", "v"]).iloc[::-1]
            fig = go.Figure(go.Bar(x=top.v, y=[nice.get(f, f.replace("seg_", "Spend tier: ")) for f in top.f],
                                   orientation="h", marker_color=c.BLUE, text=[f"{v:.2f}" for v in top.v],
                                   textposition="outside", cliponaxis=False,
                                   hovertemplate="%{y}<br>importance %{x:.2f}<extra></extra>"))
            c.label_room(fig, top.v)
            c.show(c.style(fig, height=340, title="What the churn model relies on most"))

# --- segments ----------------------------------------------------------------
tier = locals().get("tier")          # set by the risk filter when customer scoring exists
if seg is not None and tier is not None:
    seg = seg[seg.customer_id.isin(view.customer_id)]
if seg is not None and len(seg):
    c.section("Customer segments", "Groups by how recently, how often and how much they buy"
              + (f" · {tier.lower()}-risk customers only" if tier else ""), icon="pie")
    st.caption(f"Customers grouped by how recently, how often and how much they bought (RFM), in the "
               f"{cs['history_window_days']} days before {c.friendly_date(scored_on)}.")
    s = seg.groupby("rfm_segment").agg(customers=("customer_id", "size"), recency=("recency_days", "mean"),
                                       trips=("frequency", "mean"), spend=("monetary_net", "mean"))
    s = s.sort_values("spend", ascending=False)
    a, b = st.columns([2, 3])
    order = s.iloc[::-1]
    fig = go.Figure(go.Bar(x=order.customers, y=order.index, orientation="h", marker_color=c.BLUE,
                           text=[c.fmt_int(v) for v in order.customers], textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}<br>%{x:,} customers<extra></extra>"))
    c.label_room(fig, order.customers)
    with a:
        c.show(c.style(fig, height=max(260, 40 * len(order) + 60), title="Customers per segment"))
    with b:
        t = pd.DataFrame({"Segment": s.index, "What it means": s.index.map(SEGMENT_MEANING).fillna(""),
                          "Customers": [c.fmt_int(v) for v in s.customers],
                          "Days since last purchase": [f"{v:.1f}" for v in s.recency],
                          "Trips": [f"{v:.1f}" for v in s.trips],
                          "Average spend": [c.fmt_money(v, cur, short=False) for v in s.spend]})
        st.table(t, hide_index=True, border="horizontal")
