import importlib
from pathlib import Path

import pandas as pd
import streamlit as st

import common as c
import tata as t

importlib.reload(t)      # a running app keeps old modules: pick up helpers added to tata.py since it started

t.require()
w = t.sql(f"SELECT symbol, month, measure, units, status, readings FROM {t.SCHEMA}.wholesale_monthly")
docs = t.sql(f"SELECT kind, symbol, status FROM {t.SCHEMA}.source_documents")
w["month"] = pd.to_datetime(w.month)
MAIN = {"TATA": ["pv_domestic", "cv_domestic"], "MARUTI": ["pv_domestic"], "M&M": ["pv_domestic", "cv_lcv_domestic"],
        "HYUNDAI": ["pv_domestic"], "ASHOKLEY": ["cv_domestic"], "EICHERMOT": ["cv_domestic"]}
ORDER = ["verified", "single", "derived", "conflict", "incomplete", "missing", "not reported", "not listed"]


def ranges(months):
    """['2015-07', '2015-08', '2016-04'] -> 'Jul 2015 – Aug 2015, Apr 2016'."""
    out = []
    for m in sorted(pd.to_datetime(months)):
        if out and (m.year - out[-1][1].year) * 12 + m.month - out[-1][1].month == 1:
            out[-1][1] = m
        else:
            out.append([m, m])
    return ", ".join(f"{a:%b %Y}" if a == b else f"{a:%b %Y} – {b:%b %Y}" for a, b in out)


tata = w[(w.symbol == "TATA") & w.measure.isin(MAIN["TATA"])]
good = tata.status.isin(t.COUNTED).mean()
c.page_header(
    "quality", "DriveSight: Data Quality",
    "Where every number comes from and how far to trust it. Each month is read from the company's own filing and, "
    "where possible, <b>checked against a second document</b> (the release a year later, Tata's SIAM (Society of "
    "Indian Automobile Manufacturers) report, or printed quarter totals). Nothing is guessed: gaps stay gaps.",
    icon="shield", eyebrow="Tata Motors case study · checks",
    chips=[f"{len(docs):,} documents", f"Data built {t.last_load():%d %b %Y, %H:%M}"])

k = st.columns(4)
k[0].metric("Tata months usable", f"{good:.0%}", icon=":material/task_alt:",
            help="Passenger (PV) and commercial (CV) vehicles, April 2015 onward")
k[1].metric("Verified by 2+ documents", f"{(tata.status == 'verified').mean():.0%}", icon=":material/verified:")
k[2].metric("Documents read", f"{(docs.status == 'ok').sum():,} of {len(docs):,}", icon=":material/description:",
            help="The rest are scans without text, or files that are not sales tables")
k[3].metric("Disagreements", f"{(w.status == 'conflict').sum()}", icon=":material/rule:",
            help="Months where two documents differ (all companies); listed below")

# --- checks on every figure (validate_tata.py, the pipeline's last step) -----------------------------------------
built = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
              "AND table_name = 'validation_checks'", {"s": t.SCHEMA})
if int(built.n.iloc[0]):
    v = t.sql(f"SELECT * FROM {t.SCHEMA}.validation_checks")
    c.section("Checks on every figure", "After each refresh, every number the pages show is worked out again from the "
              "raw data, without the code that made it, and compared", icon="check")
    n = v.status.value_counts()
    k = st.columns(4)
    k[0].metric("Checks passed", f"{n.get('PASS', 0)} of {len(v[v.status != 'INFO'])}", icon=":material/task_alt:")
    k[1].metric("Explained exceptions", f"{n.get('WARN', 0)}", icon=":material/info:",
                help="Known differences with a reason, listed in the table (e.g. a year with unreadable scans)")
    k[2].metric("Failures", f"{n.get('FAIL', 0)}", icon=":material/error:",
                help="A failure stops the refresh, so the pages never show numbers that disagree")
    k[3].metric("Last refresh", f"{t.last_load():%d %b %Y}", icon=":material/update:",
                help=f"Database built {t.last_load():%d %b %Y, %H:%M}; checks run "
                     f"{pd.Timestamp(v.checked_at.max()):%d %b %Y, %H:%M}")
    RESULT = {"PASS": "✅ Pass", "WARN": "⚠️ Explained", "FAIL": "❌ Fail", "INFO": "ℹ️ Count"}
    with st.expander(f"All {len(v)} checks, by page", icon=":material/checklist:"):
        st.table(pd.DataFrame({"Page": v.area.values, "Check": v.check_name.values,
                               "Result": v.status.map(RESULT).values, "What was compared": v.detail.values}))

    c.section("Completeness by financial year", "Share of months with a usable value, each company's main figures "
              "(April to March; the current year counts the months so far)", icon="calendar")
    m = w[w.apply(lambda r: r.measure in MAIN.get(r.symbol, []), axis=1)].copy()
    m["fy"] = m.month.map(lambda d: f"FY{(d.year + (d.month >= 4)) % 100:02d}")
    m["usable"] = m.status.isin(t.COUNTED) & m.units.notna()
    m = m[m.status != "not listed"]                                    # Hyundai before its listing (Oct 2024)
    grid = m.groupby([m.symbol.map(t.COMPANY), "fy"]).usable.mean().unstack()
    st.dataframe(grid.map(lambda p: "" if pd.isna(p) else f"{p:.0%}").rename_axis("Company").reset_index(),
                 hide_index=True, width="stretch")
    st.caption("100% = every month of the year read from a document. Gaps are mostly scanned PDFs (pictures without "
               "text) in 2015–2019; Hyundai is counted from its stock-exchange listing in October 2024. Main figures: "
               "Tata cars and trucks, Maruti cars, Mahindra cars and small trucks, Hyundai cars, Ashok Leyland and "
               "Eicher trucks.")

refreshed = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
                  "AND table_name = 'refresh_history'", {"s": t.SCHEMA})
if int(refreshed.n.iloc[0]):
    rh = t.sql(f"SELECT * FROM {t.SCHEMA}.refresh_history ORDER BY run_at DESC")
    c.section("Monthly refreshes", "What each refresh downloaded, added and changed. Run "
              "`python tata_motors/refresh.py` once a month's filings are out", icon="calendar")
    if rh.empty:
        st.caption("No refresh has run yet: the data was built with the pipeline directly.")
    else:
        st.dataframe(pd.DataFrame({
            "When": pd.to_datetime(rh.run_at).dt.strftime("%d %b %Y, %H:%M").values,
            "Result": rh.status.map({"ok": "✅ ok"}).fillna("❌ " + rh.status).values,
            "New files": rh.new_files.values, "New documents": rh.new_documents.values,
            "Sales values added": rh.values_added.values, "Sales values changed": rh.values_changed.values,
            "VAHAN months added": rh.registrations_added.values, "Financial figures added": rh.figures_added.values,
            "Checks passed": [f"{p} (+{w} explained, {f} failed)" for p, w, f in
                              zip(rh.checks_pass, rh.checks_warn, rh.checks_fail)]}),
            hide_index=True, width="stretch")
        latest = t.sql(f"SELECT area, item, change, before, after FROM {t.SCHEMA}.refresh_changes "
                       "WHERE run_at = (SELECT MAX(run_at) FROM " + t.SCHEMA + ".refresh_changes)")
        if len(latest):
            with st.expander(f"Changes in the latest refresh ({len(latest)})", icon=":material/difference:"):
                st.dataframe(latest.rename(columns=str.capitalize), hide_index=True, width="stretch")
        st.caption("VAHAN (the government's registration database) asks for a CAPTCHA, so its reports are exported "
                   "by hand before a refresh: Maker × Month, the current financial year, Four Wheeler and Goods "
                   "Vehicle, saved to the Downloads folder. The refresh files them and says how far they reach. "
                   "Every refresh first backs up the Tata tables, and a failed check stops it.")

c.section("Tata at a glance", "Passenger (PV) and commercial (CV) vehicles, every month since April 2015", icon="shield")
cols = st.columns([1, 2.2])
with cols[0]:
    st.html(c.ring(good, f"{good:.0%}", "months usable", c.GOOD, c.GRID))
with cols[1]:
    n = tata.status.value_counts()
    st.html(c.status_bar([(t.STATUS[s].split(":")[0], int(n.get(s, 0)), t.STATUS_COLOR[s]) for s in ORDER]))
    st.caption("Verified = two or more documents agree · Worked out = from printed totals (e.g. a quarter's total "
               "minus its other two months) · Incomplete = a scanned row could not be read, so the value is too low "
               "and is not used.")

c.section("Every company", "Main measures only. Hover the bar segments for counts.", icon="list")
for symbol, measures in MAIN.items():
    g = w[(w.symbol == symbol) & w.measure.isin(measures)]
    n = g.status.value_counts()
    st.markdown(f"**{t.COMPANY[symbol]}** · " + ", ".join(t.LABEL.get(m, m.replace("_", " ")) for m in measures))
    st.html(c.status_bar([(t.STATUS[s].split(":")[0], int(n.get(s, 0)), t.STATUS_COLOR[s]) for s in ORDER]))

c.section("Gaps", "Months with no usable value, and why", icon="search")
gaps = []
for symbol, measures in MAIN.items():
    for measure in measures:
        g = w[(w.symbol == symbol) & (w.measure == measure)]
        for status in ("missing", "incomplete"):
            months = g[g.status == status].month
            if len(months):
                gaps.append({"Company": t.COMPANY[symbol], "Measure": t.LABEL.get(measure, measure.replace("_", " ")),
                             "Why": t.STATUS[status], "Months": len(months), "When": ranges(months)})
st.dataframe(pd.DataFrame(gaps), hide_index=True, width="stretch")
st.caption("Most competitor gaps are 2015–2018 filings that are scanned images with no readable text. Hyundai "
           "listed on the stock exchange in October 2024, so it has no filings before that.")

c.section("Disagreements", "Months where two documents give different numbers. The first published value is "
          "kept; the later one is usually the company correcting itself.", icon="search")
conf = w[w.status == "conflict"].sort_values(["symbol", "month"])
st.dataframe(pd.DataFrame({"Company": conf.symbol.map(t.COMPANY), "Month": conf.month.dt.strftime("%b %Y"),
                           "Measure": conf.measure.map(lambda m: t.LABEL.get(m, m.replace("_", " "))),
                           "Value kept": conf.units.map(c.fmt_int),
                           "Readings": conf.readings.str.replace("release_ly", "release a year later")
                                                    .str.replace("release", "own release")}),
             hide_index=True, width="stretch")

c.section("Documents read", "Every downloaded filing and what could be read from it", icon="table")
kind = {"tata_sales_release": "Tata sales releases", "tata_siam_report": "Tata SIAM reports",
        "competitor_release": "Competitor releases", "tata_results": "Tata quarterly results",
        "tata_presentation": "Tata investor presentations"}
summary = docs.assign(kind=docs.kind.map(kind)).pivot_table(index="kind", columns="status", aggfunc="size",
                                                             fill_value=0)
summary.insert(0, "Total", summary.sum(axis=1))
st.dataframe(summary.reset_index().rename(columns={"kind": "Documents"}), hide_index=True, width="stretch")
st.caption("“scanned” / “no text” = an image without readable text · “no table” / “no sales table” = the file is "
           "not a sales table (e.g. a product launch) · “production report” = Mahindra's production file, not used.")

c.section("VAHAN reports", "Registration reports exported by hand from VAHAN (government vehicle registration database): "
          "what each file holds and whether it was used", icon="table")
vf = t.sql(f"SELECT * FROM {t.SCHEMA}.vahan_files ORDER BY category_group, financial_year")
if vf.empty:
    st.caption("None exported yet.")
else:
    st.dataframe(pd.DataFrame({
        "Group": vf.category_group, "Financial year": vf.financial_year, "Status": vf.status,
        "Makers": vf.makers, "Months used": vf.months_kept, "Note": vf.note.fillna(""),
        "File": [Path(f.replace("\\", "/")).name for f in vf.source_file]}), hide_index=True, width="stretch",
                 height=36 * (len(vf) + 1) + 3)                       # every file, no inner scrolling
    st.caption("Each file's year and group come from the title inside it. Every maker's months are checked against "
               "its Total column; a month still running when the file was saved is not used.")
