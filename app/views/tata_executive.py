import importlib

import pandas as pd
import streamlit as st

import common as c
import executive as x
import growth as g
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers changed since it started
importlib.reload(g)
importlib.reload(x)

t.require()
S = t.SCHEMA
built = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s AND table_name IN "
              "('analysis_growth_players', 'forecast_accuracy', 'validation_checks')", {"s": S})
if int(built.n.iloc[0]) < 3:
    st.info("**Some figures have not been built yet.** From the `business_agent` folder run "
            "`python tata_motors/run_tata_pipeline.py`, then reload this page.", icon=":material/info:")
    st.stop()

MEASURES = ["pv_domestic", "cv_domestic", "ev_total"]
w = t.monthly("TATA", MEASURES)
w = w[w.counted].pivot(index="month", columns="measure", values="units")
last = w.pv_domestic.dropna().index.max()
fin = t.sql(f"SELECT * FROM {S}.analysis_financials")
newest_q = max(fin.quarter, key=t.quarter_start)

c.page_header(
    "overview", "DriveSight: Executive Insights",
    "The most important findings of every Tata page on one screen: sales, market position, profit, models, the "
    "forecast and the risks to watch, with <b>plain-language observations</b> worked out from the same checked "
    "numbers. Each one links to the page with the detail.",
    icon="spark", eyebrow="Tata Motors case study · for management",
    chips=[f"Sales to {last:%b %Y}", f"Results to {t.quarter_text(newest_q)}", f"Data built {t.last_load():%d %b %Y}"])


def months_text(a, b):
    return f"{a:%b}–{b:%b %Y}" if a.year == b.year else f"{a:%b %Y} – {b:%b %Y}"


# --- facts -------------------------------------------------------------------------------------------------
facts = {"sales": {}, "share": {}, "dealer": {}, "forecast": {}, "profit": {}, "materials": {}}
three = pd.date_range(last - pd.DateOffset(months=2), last, freq="MS")
for m in MEASURES:
    now = w[m].reindex(three)
    before = w[m].reindex(three - pd.DateOffset(years=1))
    if now.notna().all() and before.notna().all():
        facts["sales"][m] = {"months": months_text(three[0], three[-1]), "now": now.sum(), "before": before.sum()}

rs = t.sql(f"SELECT category_group, period, company, units FROM {S}.analysis_registration_share "
           "WHERE period_type = 'month'")
rs["month"] = pd.to_datetime(rs.period + "-01")
for key, group in (("cars", "Four Wheeler"), ("trucks", "Goods Vehicle")):
    d = rs[rs.category_group == group]
    if d.empty:
        continue
    end = d.month.max()
    start = pd.Timestamp(end.year - (end.month < 4), 4, 1)
    now = d[d.month.between(start, end)].groupby("company").units.sum().sort_values(ascending=False)
    ago = d[d.month.between(start - pd.DateOffset(years=1), end - pd.DateOffset(years=1))]
    ago = ago.groupby("company").units.sum()
    fy = f"FY{(end.year + (end.month >= 4)) % 100:02d}"
    facts["share"][key] = {"period": fy if end.month == 3 else f"{fy} so far ({months_text(start, end)})",
                           "share": 100 * now.get("Tata Motors", 0) / now.sum(),
                           "before": 100 * ago.get("Tata Motors", 0) / ago.sum() if ago.sum() else None,
                           "rank": list(now.index).index("Tata Motors") + 1}

players = t.sql(f"SELECT * FROM {S}.analysis_growth_players")
years = sorted(players[players.segment == "cars"].fy.unique())
fy1 = years[-1]
fy0 = f"FY{int(fy1[2:]) - 3:02d}"
losing = []
for seg, spec in g.SEGMENTS.items():
    cmp = g.compare(players, seg, fy0, fy1)
    if g.verdict(cmp)[0] == "losing":
        losing.append({"seg": seg, "name": spec["short"], "tata_growth": cmp["tata_growth"],
                       "group_growth": cmp["group_growth"], "share0": cmp["share0"], "share1": cmp["share1"],
                       "fy0": fy0, "fy1": fy1, "gainer": cmp.get("top_gainer")})
if {x_["seg"] for x_ in losing} & {"small_trucks", "medium_heavy_trucks"}:
    losing = [x_ for x_ in losing if x_["seg"] != "trucks"]          # the loss is said once, by sub-segment
facts["losing"] = losing

dealer = t.sql(f"SELECT segment, month, added_3m, status, rank_highest, years_compared FROM {S}.analysis_dealer_stock "
               "WHERE status NOT IN ('covid', 'too few years') ORDER BY month")
for seg, d in dealer.groupby("segment"):
    r = d.iloc[-1]
    m = pd.Timestamp(r.month)
    facts["dealer"][seg] = {"status": r.status, "months": months_text(m - pd.DateOffset(months=2), m),
                            "added": r.added_3m, "rank": int(r.rank_highest) if pd.notna(r.rank_highest) else None,
                            "years": int(r.years_compared) + 1}

ft = t.sql(f"SELECT * FROM {S}.forecast_totals WHERE horizon_months = 12").set_index("measure")
hs = t.sql(f"SELECT * FROM {S}.forecast_health_summary").set_index("measure")
for m in MEASURES:
    if m in ft.index:
        past = w[m].reindex(pd.date_range(last - pd.DateOffset(months=11), last, freq="MS"))
        facts["forecast"][m] = {"status": hs.status.get(m), "one_way": hs.one_way.get(m), "total": ft.forecast[m],
                                "low": ft.low[m], "high": ft.high[m],
                                "change": x.pct_change(ft.forecast[m], past.sum()) if past.notna().all() else None}

fin["start"] = fin.quarter.map(t.quarter_start)
for biz, bases in (("pv", ["pv"]), ("cv", ["cv_standalone", "cv"]), ("jlr", ["jlr"])):
    d = fin[fin.business.isin(bases)].sort_values("start")
    if d.empty:
        continue
    r = d.iloc[-1]
    before = d[(d.business == r.business) & (d.quarter == f"FY{int(r.quarter[2:4]) - 1:02d}{r.quarter[4:]}")]
    facts["profit"][biz] = {"quarter": t.quarter_text(r.quarter), "business": r.business, "row": r,
                            "revenue_growth": r.revenue_yoy_pct if pd.notna(r.revenue_yoy_pct) else None,
                            "ebit_margin": r.ebit_margin_pct,
                            "ebit_margin_before": before.ebit_margin_pct.iloc[0] if len(before) else None}

costs = t.sql(f"SELECT * FROM {S}.analysis_cost_shares")
for biz, basis in (("pv", "pv"), ("cv", "cv_standalone")):
    d = costs[costs.business == basis].assign(start=lambda f: f.quarter.map(t.quarter_start)).sort_values("start")
    if len(d):
        r = d.iloc[-1]
        before = d[d.quarter == f"FY{int(r.quarter[2:4]) - 1:02d}{r.quarter[4:]}"]
        if len(before):
            facts["materials"][biz] = {"quarter": t.quarter_text(r.quarter), "now": r.materials_pct,
                                       "before": before.materials_pct.iloc[0]}

mix = t.sql(f"SELECT segment, family, period, units, share_pct FROM {S}.analysis_model_mix WHERE period_type = 'quarter'")
q1 = max(mix.period, key=t.quarter_start)
q0 = f"FY{int(q1[2:4]) - 1:02d}{q1[4:]}"
pair = mix[mix.period.isin([q0, q1])].pivot_table(index=["segment", "family"], columns="period",
                                                   values=["units", "share_pct"])
models = pd.DataFrame()
if q0 in pair["units"] and q1 in pair["units"]:
    models = pd.DataFrame({"now": pair["units"][q1], "before": pair["units"][q0],
                           "share": pair["share_pct"].max(axis=1)}).dropna(subset=["now", "before"])
    models = models[(models.share >= 2) & (models.before > 0)]
    models["change"] = 100 * (models.now / models.before - 1)
    models = models.sort_values("change", ascending=False)
    facts["models"] = {"quarter": t.quarter_text(q1), "before": t.quarter_text(q0),
                       "rising": [(f, ch) for (_, f), ch in models.change.items() if ch >= 5],
                       "falling": [(f, ch) for (_, f), ch in models.change[::-1].items() if ch <= -5]}

# --- key insights --------------------------------------------------------------------------------------------
c.section("Key insights", "Worked out from the numbers below. They say what the figures show and what to watch, "
          "not proven causes", icon="spark")
BADGE = {"risk": ":red-badge[:material/error: Risk]", "watch": ":orange-badge[:material/visibility: Watch]",
         "good": ":green-badge[:material/check_circle: Good news]"}
found = x.insights(facts)
if not found:
    st.caption("Nothing stands out right now.")
cols = st.columns(2)
for i, item in enumerate(x.pick(found)):
    with cols[i % 2].container(border=True):
        st.markdown(f"{BADGE[item['level']]} **{item['title']}**")
        st.markdown(c.esc(item["text"]))
        st.page_link(item["page"], label="See the detail", icon=":material/arrow_forward:")

# --- sales ---------------------------------------------------------------------------------------------------
c.section("Sales", "Vehicles sent to dealers in India over the last three months, against the same months a year "
          "earlier", icon="bar")
k = st.columns(4)
total_now = total_before = 0
for col, m, icon in zip(k, MEASURES, ("directions_car", "local_shipping", "electric_car")):
    d = facts["sales"].get(m)
    if d is None:
        col.metric(t.LABEL[m], "—")
        continue
    if m != "ev_total":                                 # electric cars are inside passenger vehicles
        total_now, total_before = total_now + d["now"], total_before + d["before"]
    col.metric(t.LABEL[m], c.fmt_int(d["now"]), delta=t.pct(x.pct_change(d["now"], d["before"])) + " vs a year earlier",
               icon=f":material/{icon}:", help=f"{d['months']}. Latest month {last:%B %Y}: "
                                               f"{c.fmt_int(w[m].get(last))}")
k[3].metric("Cars + trucks", c.fmt_int(total_now), delta=t.pct(x.pct_change(total_now, total_before))
            + " vs a year earlier", icon=":material/summarize:")
st.caption(f"{months_text(three[0], three[-1])}. {t.WHOLESALE_NOTE}")

# --- market position ------------------------------------------------------------------------------------------
c.section("Market position", "Tata's share of every vehicle registered in India (VAHAN, the government's registration "
          "database), this financial year so far", icon="pie")
k = st.columns(2)
for col, key, label in zip(k, ("cars", "trucks"), ("Cars, SUVs and vans", "Trucks and pickups (goods vehicles)")):
    d = facts["share"].get(key)
    if d is None:
        col.metric(label, "—")
        continue
    col.metric(f"{label}: share, rank #{d['rank']}", f"{d['share']:.1f}%",
               delta=f"{d['share'] - d['before']:+.1f} points vs a year earlier" if d["before"] is not None else None,
               icon=":material/leaderboard:", help=f"{d['period']}, against the same months a year earlier")
st.caption("Customers' registrations, every maker in India. The Market Share page has every year and the makers "
           "that publish monthly sales.")

# --- profit --------------------------------------------------------------------------------------------------
c.section("Profit", "Each business's latest quarter, as first reported in Tata's investor presentations "
          "(₹ crore; 1 crore = 10 million rupees)", icon="dollar")
BIZ = {"pv": "Passenger vehicles (PV)", "cv": "Commercial vehicles (CV)", "jlr": "Jaguar Land Rover (JLR)"}
rows = []
for biz, d in facts["profit"].items():
    r = d["row"]
    rows.append({"Business": BIZ[biz] + (" · TMCV standalone" if d["business"] == "cv_standalone" else ""),
                 "Quarter": d["quarter"], "Revenue": c.fmt_int(r.revenue_crore),
                 "vs a year earlier": t.pct(d["revenue_growth"]), "EBITDA": c.fmt_int(r.ebitda_crore),
                 "EBITDA margin": t.pct(r.ebitda_margin_pct, signed=False), "EBIT": c.fmt_int(r.ebit_crore),
                 "EBIT margin": t.pct(r.ebit_margin_pct, signed=False)})
st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
st.caption("EBITDA = earnings before interest, tax, depreciation and amortisation; EBIT = earnings before interest "
           "and tax; margin = that profit as a share of revenue. TMCV = the truck company after the October 2025 "
           "split.")

# --- models --------------------------------------------------------------------------------------------------
if len(models):
    c.section("Model groups", f"Tata's sales in India by model group, {t.quarter_text(q1)} against "
              f"{t.quarter_text(q0)} (best first)", icon="layers")
    st.dataframe(pd.DataFrame({
        "Model group": [f for _, f in models.index],
        "Kind": ["Cars" if s == "PV" else "Trucks & buses" for s, _ in models.index],
        t.quarter_text(q1): models.now.map(c.fmt_int).values,
        t.quarter_text(q0): models.before.map(c.fmt_int).values,
        "Change": models.change.map(t.pct).values}), hide_index=True, width="stretch")

# --- forecast ------------------------------------------------------------------------------------------------
c.section("Next 12 months", "The forecast with its 80% range (the real number should land inside about 4 times "
          "out of 5), against the last 12 months", icon="target")
STATUS = {"on track": ":green-badge[On track]", "watch": ":orange-badge[Watch]", "problem": ":red-badge[Problem]"}
k = st.columns(3)
for col, m in zip(k, MEASURES):
    d = facts["forecast"].get(m)
    if d is None:
        continue
    col.metric(t.LABEL[m], c.fmt_int(d["total"]), delta=t.pct(d["change"]) + " vs last 12 months"
               if d["change"] is not None else None, icon=":material/insights:")
    col.markdown(f"Range {c.fmt_int(d['low'])} – {c.fmt_int(d['high'])} · {STATUS.get(d['status'], '')}")

# --- risks ---------------------------------------------------------------------------------------------------
c.section("Risks to watch", "One line per warning sign the other pages track", icon="health")
risks = []
for seg, d in facts["dealer"].items():
    risks.append({"Sign": f"Dealer stock: {'cars' if seg == 'pv' else 'trucks'}", "Status": d["status"],
                  "Detail": f"{d['months']}: {c.fmt_int(d['added'])} more sent than registered"
                            + (f" ({t.ordinal(d['rank'])} highest of {d['years']} years)" if d["rank"] else "")})
risks.append({"Sign": f"Segments losing share ({fy0} → {fy1})", "Status": f"{len(losing)} segment(s)",
              "Detail": ", ".join(f"{x_['name']} {x_['share0']:.1f}% → {x_['share1']:.1f}%" for x_ in losing)
              or "none"})
for m, d in facts["forecast"].items():
    risks.append({"Sign": f"Forecast: {t.LABEL[m]}", "Status": d["status"],
                  "Detail": f"last 6 forecasts all {d['one_way']}" if isinstance(d["one_way"], str)
                  else "misses within the usual size, both ways"})
v = t.sql(f"SELECT status, COUNT(*) AS n, MAX(checked_at) AS at FROM {S}.validation_checks GROUP BY status")
counts = dict(zip(v.status, v.n))
risks.append({"Sign": "Data checks", "Status": "failures" if counts.get("FAIL") else "all pass",
              "Detail": f"{counts.get('PASS', 0)} pass, {counts.get('WARN', 0)} explained exceptions, "
                        f"{counts.get('FAIL', 0)} failures"})
st.dataframe(pd.DataFrame(risks), hide_index=True, width="stretch")
st.caption(f"Checked {pd.Timestamp(v['at'].max()):%d %b %Y, %H:%M}: every figure on these pages is worked out "
           "again from the raw data after each refresh.")
st.page_link("views/tata_quality.py", label="How the numbers are checked (Data Quality)", icon=":material/fact_check:")
