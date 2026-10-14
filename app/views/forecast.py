import joblib
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import common as c

fc, feats = c.table("demand_forecast_output"), c.table("demand_features")
weekly = c.table("demand_forecast_weekly")
cfg = c.SETTINGS["demand_forecast"]
ev = c.read_json(c.REPORTS / "demand_forecast_evaluation.json") or {}
res, chosen = ev.get("results", {}), ev.get("selected_model")
iv = ev.get("intervals") or {}
has_ranges = fc is not None and "forecast_30d_low" in fc and fc.forecast_30d_low.notna().any()
level = f"{iv.get('level', cfg.get('interval_level', 0.8)):.0%}"
MODEL_NAMES = {"seasonal_naive": "Repeat last week", "moving_average": "Average of last 4 weeks",
               "lightgbm": "LightGBM", "xgboost": "XGBoost"}

c.page_header(
    "forecast", "Demand Forecast",
    "How many units each top-selling product is expected to sell in the <b>next 7, 30 and 90 days</b>, "
    "learned from its past weekly sales, prices and discounts.",
    icon="trending", eyebrow=f"Model · {MODEL_NAMES.get(chosen, 'forecast')}",
    chips=[f"{len(fc)} products" if fc is not None else None, f"{cfg['horizon_weeks']}-week horizon",
           f"Typical error {res[chosen]['avg_mae']:.1f} units / week" if chosen in res else None])
if fc is None or feats is None:
    c.not_available("demand_forecast", "The demand forecast")
    st.stop()
c.limited_note("demand_forecast")

# --- headline -----------------------------------------------------------
k = st.columns(5)
k[0].metric("Products forecast", c.fmt_int(len(fc)), icon=":material/inventory_2:", help=f"The top {cfg['top_n_products']} products by sales")
k[1].metric("Units, next 7 days", c.fmt_int(fc.forecast_7d.sum()), icon=":material/today:")
k[2].metric("Units, next 30 days", c.fmt_int(fc.forecast_30d.sum()), icon=":material/date_range:")
k[3].metric("Units, next 90 days", c.fmt_int(fc.forecast_90d.sum()), icon=":material/calendar_month:")
if chosen in res and "seasonal_naive" in res:
    err, base = res[chosen]["avg_mae"], res["seasonal_naive"]["avg_mae"]
    k[4].metric("Weekly error (units)", f"{err:.1f}", icon=":material/query_stats:",
                delta=f"{(err - base) / base * 100:.0f}% vs rule", delta_color="inverse",
                help=f"Average units off per product per week. {MODEL_NAMES.get(chosen, chosen)}, tested on "
                     f"the last {cfg['backtest_folds']} × "
                     f"{cfg['fold_size_weeks']} weeks it never saw. Simple rule = repeat last week's sales.")

# --- one product ----------------------------------------------------------
c.section("Explore a product", "Pick any forecast product to see its sales history next to its forecast", icon="search")
fc = fc.sort_values("forecast_90d", ascending=False).reset_index(drop=True)
label = {r.product_id: f"{r.product_name if pd.notna(r.product_name) else 'Product'} · {r.category} · SKU {r.sku}"
         for r in fc.itertuples()}
choice = st.selectbox("Product (sorted by 90-day forecast; type to search)", list(label.values()))
pid = {v: k_ for k_, v in label.items()}[choice]
row = fc[fc.product_id == pid].iloc[0]
hist = feats[feats.product_id == pid].sort_values("week_start")

last = pd.Timestamp(hist.week_start.max())
wk = weekly[weekly.product_id == pid].sort_values("step_week") if weekly is not None else pd.DataFrame()
if len(wk):                                       # the forecast week by week, with its likely range
    weeks, per_week = list(pd.to_datetime(wk.week_start)), list(wk.forecast_qty)
else:                                             # older run: spread the 7/30/90-day totals over their weeks
    weeks = [last + pd.Timedelta(weeks=i) for i in range(1, 13)]
    per_week = [row.forecast_7d] + [(row.forecast_30d - row.forecast_7d) / 3] * 3 + \
               [(row.forecast_90d - row.forecast_30d) / 8] * 8

m = st.columns(4)
m[0].metric("Next 7 days", c.fmt_int(row.forecast_7d), icon=":material/today:")
m[1].metric("Next 30 days", c.fmt_int(row.forecast_30d), icon=":material/date_range:")
m[2].metric("Next 90 days", c.fmt_int(row.forecast_90d), icon=":material/calendar_month:")
m[3].metric("Average week, last 12 weeks", c.fmt_int(hist.quantity.tail(12).mean()), icon=":material/history:")
if has_ranges:
    st.caption(f":material/swap_vert: **Likely range ({level})** · "
               + " · ".join(f"{name} {c.fmt_int(row[f'forecast_{k}_low'])}–{c.fmt_int(row[f'forecast_{k}_high'])}"
                            for k, name in (("7d", "7 days"), ("30d", "30 days"), ("90d", "90 days"))))

fig = go.Figure()
fig.add_scatter(x=hist.week_start, y=hist.quantity, name="Units sold", mode="lines+markers",
                line=dict(color=c.BLUE, width=2), marker=dict(size=7),
                hovertemplate="Week of %{x|%d %b %Y}<br>%{y:,.0f} units<extra></extra>")
if len(wk) and wk.forecast_low.notna().any():     # band first, so the forecast line draws on top of it
    fig.add_scatter(x=weeks, y=list(wk.forecast_high), mode="lines", line=dict(width=0), hoverinfo="skip",
                    showlegend=False)
    fig.add_scatter(x=weeks, y=list(wk.forecast_low), mode="lines", line=dict(width=0), fill="tonexty",
                    fillcolor="rgba(235, 104, 52, 0.13)", name=f"Likely range ({level})", hoverinfo="skip")
fig.add_scatter(x=[last, weeks[0]], y=[hist.quantity.iloc[-1], per_week[0]], mode="lines", hoverinfo="skip",
                showlegend=False, line=dict(color=c.ORANGE, width=2, dash="dash"))      # joins history to forecast
ranged = len(wk) and wk.forecast_low.notna().any()
fig.add_scatter(x=weeks, y=per_week, name="Forecast", mode="lines+markers",
                line=dict(color=c.ORANGE, width=2, dash="dash"), marker=dict(size=7),
                customdata=[[c.fmt_int(lo), c.fmt_int(hi)] for lo, hi in zip(wk.forecast_low, wk.forecast_high)]
                if ranged else None,
                hovertemplate="Week of %{x|%d %b %Y}<br>%{y:,.0f} units (forecast)"
                              + ("<br>likely %{customdata[0]}–%{customdata[1]}" if ranged else "") + "<extra></extra>")
fig.add_vline(x=last, line_width=1, line_color=c.AXIS)
c.style(fig, height=360, title="Units per week: history and forecast", legend=True, y_title="Units")
fig.update_layout(legend_traceorder="normal")       # a filled band would otherwise reverse the legend
c.show(fig)
st.caption((f"Shaded: the likely range. When this forecast was re-run from past weeks, {level} of real weeks landed "
            f"inside it. " if len(wk) and wk.forecast_low.notna().any() else
            "The forecast gives 7-, 30- and 90-day totals; here they are spread evenly across the weeks they cover. ")
           + "A week is never forecast above the product's best week on record.")

fig = go.Figure(go.Bar(x=hist.week_start, y=hist.avg_discount_pct, marker_color=c.BLUE,
                       hovertemplate="Week of %{x|%d %b %Y}<br>%{y:.1f}% average discount<extra></extra>"))
c.show(c.style(fig, height=220, title="Average discount on this product, per week", y_title="% off"))
st.caption("Deeper discounts usually mean more units.")

if {"display_stores", "mailer_stores"} <= set(hist.columns) and hist[["display_stores", "mailer_stores"]].to_numpy().sum():
    fig = go.Figure()
    for col, name, color in (("display_stores", "On display", c.BLUE), ("mailer_stores", "In the mailer", c.ORANGE)):
        fig.add_scatter(x=hist.week_start, y=hist[col], name=name, mode="lines+markers", line=dict(color=color, width=2),
                        marker=dict(size=7), hovertemplate="Week of %{x|%d %b %Y}<br>%{y:,.0f} stores · " + name.lower()
                                                            + "<extra></extra>")
    c.style(fig, height=260, title="Promotions on this product: stores per week", legend=True, y_title="Stores")
    fig.update_yaxes(rangemode="tozero")
    c.show(fig)
    st.caption("Promotions are planned ahead, so the forecast uses them: weeks when more stores put the product on "
               "display or in the weekly mailer sell more. For future weeks it assumes the product's usual promotion "
               "level (its average over the last 12 weeks).")

# --- all products -----------------------------------------------------------
c.section("All forecast products", "Totals by category, and the full list to download", icon="table")
cat = fc.groupby("category", as_index=False).forecast_30d.sum().sort_values("forecast_30d")
fig = go.Figure(go.Bar(x=cat.forecast_30d, y=cat.category, orientation="h", marker_color=c.BLUE,
                       text=[c.fmt_int(v) for v in cat.forecast_30d], textposition="outside", cliponaxis=False,
                       hovertemplate="%{y}<br>%{x:,.0f} units in the next 30 days<extra></extra>"))
c.label_room(fig, cat.forecast_30d)
c.show(c.style(fig, height=max(240, 34 * len(cat) + 60), title="Next 30 days, by category"))

# every forecast next to its likely range (full width: nine columns)
horizons = (("7d", "7 days", "7-day range"), ("30d", "30 days", "30-day range"), ("90d", "90 days", "90-day range"))
show = fc[["product_name", "category", "sku"]].rename(columns={"product_name": "Product", "category": "Category",
                                                               "sku": "SKU"})
export = show.copy()
for k_, name, rng in horizons:
    show[f"Next {name}"] = export[f"Next {name}"] = fc[f"forecast_{k_}"]
    if has_ranges:
        show[rng] = [f"{lo:,.0f}–{hi:,.0f}" for lo, hi in zip(fc[f"forecast_{k_}_low"], fc[f"forecast_{k_}_high"])]
        export[f"{name} low"], export[f"{name} high"] = fc[f"forecast_{k_}_low"], fc[f"forecast_{k_}_high"]
config = {"Product": st.column_config.TextColumn(width=250),
          "Category": st.column_config.TextColumn(width=110),
          "SKU": st.column_config.TextColumn(width=85)}
for _, name, rng in horizons:
    config[f"Next {name}"] = st.column_config.NumberColumn(name, format="%.0f", width=75)
    config[rng] = st.column_config.TextColumn(rng, width=105, help=f"Likely range ({level}) of the {name} forecast")
st.dataframe(show, hide_index=True, height=420, column_config=config)
if has_ranges:
    st.caption(f"Each range: in testing, {level} of real sales landed inside it.")
st.download_button("Download the forecast (CSV)", export.to_csv(index=False), "demand_forecast.csv",
                   mime="text/csv", icon=":material/download:")

# --- how good / what drives it -------------------------------------------------
with st.expander("How accurate is it, and what drives it?"):
    a, b = st.columns(2)
    if res:
        acc = pd.DataFrame([{"model": MODEL_NAMES.get(k_, k_), "mae": v["avg_mae"], "chosen": k_ == chosen}
                            for k_, v in res.items()]).sort_values("mae", ascending=False)
        fig = go.Figure(go.Bar(x=acc.model, y=acc.mae, marker_color=[c.BLUE if x else c.AXIS for x in acc.chosen],
                               text=[f"{v:.1f}" for v in acc.mae], textposition="outside", cliponaxis=False,
                               hovertemplate="%{x}<br>%{y:.2f} units off per product-week<extra></extra>"))
        c.label_room(fig, acc.mae, axis="y", pad=0.15)
        with a:
            c.show(c.style(fig, height=300, title="Average error (lower is better)", y_title="Units"))
            st.caption(f"Blue = the model in use ({MODEL_NAMES.get(chosen, chosen)}). Tested walk-forward: hide a "
                       f"block of weeks, forecast it, compare.")
            cov = iv.get("coverage") or {}
            if cov:
                st.markdown(f"**Likely ranges** · the whole 12-week forecast was re-run from "
                            f"{len(iv.get('start_weeks', []))} past start weeks; the {level} range then caught "
                            + ", ".join(f"**{v:.0%}** of real {h.replace('d', '-day')} totals" for h, v in cov.items())
                            + " (measured on start weeks left out when sizing the range).")

    @st.cache_data(show_spinner=False)
    def importance():
        bundle = joblib.load(c.ROOT / "models" / "demand_forecast_model.pkl")
        model = bundle.get("model")
        if model is None or not hasattr(model, "feature_importances_"):
            return None
        imp = pd.Series(model.feature_importances_, index=bundle["feature_cols"], dtype=float)
        return (imp / imp.sum() * 100).sort_values(ascending=False).head(10)

    def friendly(f):
        names = {"display_stores": "Stores with it on display", "mailer_stores": "Stores with it in the mailer",
                 "avg_discount_pct": "Discount %", "avg_unit_price": "Shelf price", "list_price": "Normal price",
                 "estimated_max_unit_cost": "Estimated cost", "week_index": "Week number", "month": "Month",
                 "quarter": "Quarter", "year": "Year"}
        if f in names:
            return names[f]
        if f.startswith("lag_"):
            return f"Units sold {f[4:]} week{'s' if f[4:] != '1' else ''} ago"
        if f.startswith("roll_mean_"):
            return f"Average of last {f[10:]} weeks"
        if f.startswith("roll_std_"):
            return f"Ups and downs over {f[9:]} weeks"
        return f.replace("cat_", "Category: ")

    imp = importance()
    if imp is not None:
        imp = imp.iloc[::-1]
        fig = go.Figure(go.Bar(x=imp.values, y=[friendly(f) for f in imp.index], orientation="h",
                               marker_color=c.BLUE, text=[f"{v:.1f}%" for v in imp.values], textposition="outside",
                               cliponaxis=False, hovertemplate="%{y}<br>%{x:.1f}% of the model's decisions<extra></extra>"))
        c.label_room(fig, imp.values)
        with b:
            c.show(c.style(fig, height=320, title="What the model relies on most"))
            st.caption("Share of the model's decisions that use each input.")
