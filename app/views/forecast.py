import joblib
import numpy as np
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
               "level and discount (its average over the last 12 weeks); try your own plan just below.")

# --- what-if: a planned promotion or discount ----------------------------------------
MODEL_FILE = c.ROOT / "models" / "demand_forecast_model.pkl"
# (input, widget key, label, unit, phrase, how far from every past week counts as "never tried")
PLANNABLE = (("display_stores", "whatif_display", "Stores putting it on display", "stores",
              "on display in {:.0f} stores", 10),
             ("mailer_stores", "whatif_mailer", "Stores putting it in the mailer", "stores",
              "in the mailer in {:.0f} stores", 10),
             ("avg_discount_pct", "whatif_discount", "Average discount (% off)", "% off", "{:.0f}% off", 5))


@st.cache_resource(show_spinner=False)
def forecast_engine(model_mtime):
    """The live forecast code and model (a new run saves a new model file, which reloads them)."""
    return c.load_module("ml/demand_forecast/generate_forecast.py", "generate_forecast"), joblib.load(MODEL_FILE)


def what_if():
    """Re-run this product's forecast with a planned promotion / discount. Nothing is saved."""
    if not MODEL_FILE.exists():
        st.info("No forecast model is saved yet: run the pipeline first.")
        return
    gf, bundle = forecast_engine(MODEL_FILE.stat().st_mtime)
    model, cols = bundle.get("model"), bundle["feature_cols"]
    if model is None:
        st.info(f"The forecast in use ({MODEL_NAMES.get(bundle.get('baseline_method'), 'a simple rule')}) only "
                "repeats past sales, so a planned promotion or discount would not change it.")
        return
    inputs = [p for p in PLANNABLE if p[0] in cols and p[0] in hist]
    if not inputs:
        st.info("This dataset gives the forecast no promotion or discount inputs to plan.")
        return
    history = hist.reset_index(drop=True)
    future = [last + pd.Timedelta(weeks=i) for i in range(1, gf.HORIZON_WEEKS + 1)]
    names = [f"{w:%d %b %Y}" for w in future]
    # one set of inputs per product, so each starts at its own usual level (a browser keeps a widget's value
    # under the same key even when its default changes)
    first, final = st.select_slider("Weeks of the plan (week starting)", names, value=(names[0], names[3]),
                                    key=f"whatif_weeks_{pid}")
    span = future[names.index(first):names.index(final) + 1]
    plan, untried = {}, []
    boxes = st.columns(len(inputs))
    for box, (col, key, name, unit, phrase, near) in zip(boxes, inputs):
        usual = float(history[col].tail(gf.RECENT_WEEKS).mean())
        top = max(int(np.ceil(feats[col].max())), round(usual))
        tip = (f"Usual: {usual:.1f} {unit} a week (its average over the last {gf.RECENT_WEEKS} weeks), which "
               f"the forecast above assumes. Highest in the data: {top}.")
        if col == "avg_discount_pct":
            value = box.slider(name, 0, top, round(usual), step=1, key=f"{key}_{pid}", help=tip)
        else:
            value = box.number_input(name, 0, top, round(usual), step=1, key=f"{key}_{pid}", help=tip)
        if value != round(usual):                              # untouched inputs keep the exact usual level
            plan[col] = {w: float(value) for w in span}
            seen = history[col].to_numpy(dtype=float)
            closest = seen[np.abs(seen - value).argmin()]
            if abs(closest - value) > near:                    # the model has no week like it to learn from
                untried.append(f"{phrase.format(value)} (closest past week: {phrase.format(closest)})")
    if not plan:
        st.caption(":material/info: Change the stores or the discount to see what the plan would do. They start at "
                   "this product's usual level, the one the forecast above assumes.")
        return

    if untried:
        st.warning("Never tried on this product: " + "; ".join(untried) + ". No past week looks like this plan, "
                   "so treat the forecast below as a rough guess.", icon=":material/warning:")
    base = [f["forecast_qty"] for f in gf.forecast_product(pid, history, model, None, cols)]
    alt = [f["forecast_qty"] for f in gf.forecast_product(pid, history, model, None, cols, plan)]
    planned = [w in span for w in future]
    q_all = bundle.get("intervals") or {}
    q, q_plan = q_all.get("quantiles"), q_all.get("quantiles_planned") or q_all.get("quantiles")
    recent = {p: g.quantity.tail(gf.RECENT_WEEKS).mean()
              for p, g in feats.sort_values("week_start").groupby("product_id") if len(g) >= 12}
    band = gf.seller_bands(recent).get(pid, "low")

    def rng(value, kind, h, known):                            # measured with the plan known, where it covers h
        src = q_plan if known else q
        return gf.apply_range(value, src[kind][h][band]) if src else (np.nan, np.nan)

    in_span, base_span = sum(a for a, p in zip(alt, planned) if p), sum(b for b, p in zip(base, planned) if p)
    m = st.columns(4)
    m[0].metric("In the planned weeks", c.fmt_int(in_span), delta=f"{in_span - base_span:+,.0f} vs usual",
                icon=":material/campaign:", help=f"Units over the {len(span)} planned weeks, against the forecast "
                                                 "at the usual level")
    totals = {}
    for i, (h, n) in enumerate(gf.HORIZONS.items(), start=1):
        total, before = sum(alt[:n]), sum(base[:n])
        totals[h] = (total, *rng(total, "total", h, all(planned[:n])))
        m[i].metric(f"Next {h.replace('d', ' days')}", c.fmt_int(total), delta=f"{total - before:+,.0f} vs usual",
                    icon=":material/date_range:")
    if q:
        st.caption(f":material/swap_vert: **Likely range ({level}) with the plan** · "
                   + " · ".join(f"{h.replace('d', ' days')} {c.fmt_int(lo)}–{c.fmt_int(hi)}"
                                for h, (_, lo, hi) in totals.items()))

    weekly_rng = [rng(a, "week", str(i + 1), p) for i, (a, p) in enumerate(zip(alt, planned))]
    recent_hist = history.tail(12)
    fig = go.Figure()
    fig.add_vrect(x0=span[0] - pd.Timedelta(days=3.5), x1=span[-1] + pd.Timedelta(days=3.5), fillcolor=c.GRID,
                  opacity=0.45, line_width=0, layer="below")
    fig.add_scatter(x=recent_hist.week_start, y=recent_hist.quantity, name="Units sold", mode="lines+markers",
                    line=dict(color=c.BLUE, width=2), marker=dict(size=7),
                    hovertemplate="Week of %{x|%d %b %Y}<br>%{y:,.0f} units<extra></extra>")
    if q:
        fig.add_scatter(x=future, y=[hi for _, hi in weekly_rng], mode="lines", line=dict(width=0),
                        hoverinfo="skip", showlegend=False)
        fig.add_scatter(x=future, y=[lo for lo, _ in weekly_rng], mode="lines", line=dict(width=0), fill="tonexty",
                        fillcolor="rgba(27, 175, 122, 0.14)", name=f"Likely range with the plan ({level})",
                        hoverinfo="skip")
    for y, name, line in ((base, "Forecast, usual level", dict(color=c.ORANGE, width=2, dash="dash")),
                          (alt, "Forecast with the plan", dict(color=c.AQUA, width=2))):
        fig.add_scatter(x=[last] + future, y=[history.quantity.iloc[-1]] + y, name=name, mode="lines+markers",
                        line=line, marker=dict(size=7),
                        hovertemplate="Week of %{x|%d %b %Y}<br>%{y:,.0f} units · " + name.lower() + "<extra></extra>")
    fig.add_vline(x=last, line_width=1, line_color=c.AXIS)
    c.style(fig, height=340, title="Units per week: usual level vs with the plan", legend=True, y_title="Units")
    fig.update_layout(legend_traceorder="normal")
    c.show(fig)

    with st.expander("Week by week"):
        table = pd.DataFrame({"Week starting": names, "Planned": ["Yes" if p else "" for p in planned],
                              "Usual level": base, "With the plan": alt})
        if q:
            table[f"Likely range ({level})"] = [f"{c.fmt_int(lo)}–{c.fmt_int(hi)}" for lo, hi in weekly_rng]
        st.dataframe(table, hide_index=True, column_config={
            "Usual level": st.column_config.NumberColumn(format="%.0f"),
            "With the plan": st.column_config.NumberColumn(format="%.0f")})

    err, err_plan, hit = iv.get("total_error") or {}, iv.get("total_error_planned") or {}, iv.get("coverage_planned") or {}
    tested = (f" Tested on past weeks: told the real promotions and discount ahead, the forecast's 30-day totals "
              f"were off by {err_plan['30d']:.0f} units on average instead of {err['30d']:.0f}, and its {level} range "
              f"caught {hit['30d']:.0%} of real totals." if "30d" in err and "30d" in err_plan and "30d" in hit else "")
    st.caption("Shaded weeks: the plan. Weeks after it also move a little, because each forecast week builds on the "
               "ones before it. A week is still never forecast above the product's best week on record." + tested
               + " Nothing is saved: the forecast above and the download stay at the usual level.")


c.section("Plan a promotion: what if?", "Tell the forecast about a promotion or discount you are planning for this "
          "product and see how many units it should sell", icon="sliders")
what_if()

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
