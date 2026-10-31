"""
Tata Motors module — step 3: one verified monthly wholesale series for Tata, from every reading of it.

Every month is printed several times, by independent documents:
  release       its own monthly sales release ('current' column; the latest filing wins over an earlier
                one for the same month, e.g. a revised release)
  release_ly    a release a year later ('same month last year' column)
  release_pm    a 2020-22 release with a previous-month column
  siam          Tata's monthly SIAM report (April 2015 - March 2020): the sum of its category rows; one
                filing per month (the latest); 'incomplete' when a row of that month could not be read
  prose         the 2015-2019 prose release, used only when self-consistent (PV + CV = domestic total)

For each month and measure the readings are compared: values within 0.5% (or 2 units) agree. The value
kept is the first available of release > release_ly > release_pm > siam > prose, and its status is
  verified   at least two independent readings agree
  conflict   readings disagree (kept: the reading that adds up with the month's other figures, else the
             preferred source; flagged for review)
  single     only one reading
A month with no reading is listed as missing; nothing is filled in.

Measures: pv_domestic, cv_domestic, total_domestic, pv_exports, cv_exports, ev_total (EV, domestic +
exports) and ev_domestic (EV, domestic only: printed as 'PV EV' in 2021-22). EVs are part of PV, never
added on top.

Output (TATA_RAW_DIR/extracted/): tata_monthly.csv (month x measure: value, source, status, readings)
and prints the coverage and every conflict.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd  # noqa: E402

from common import RAW_DIR  # noqa: E402

PREFERENCE = ["release", "release_ly", "release_pm", "siam", "prose"]
MEASURES = ["pv_domestic", "cv_domestic", "total_domestic", "pv_exports", "cv_exports", "ev_total", "ev_domestic"]
FIRST, LAST = "2015-04", "2026-09"


def release_readings():
    d = pd.read_csv(RAW_DIR / "extracted" / "wholesale_releases.csv")
    d = d[d.period_type == "month"].copy()
    # one value per printed segment: PV domestic in its several printed forms
    # 2020-22 'Total PV' = domestic PV; 2021-22 'PV EV' = domestic EVs only (kept apart from 'EV IB +
    # Domestic', which includes EV exports: the two differ by 2-5%)
    seg = d.segment.replace({"pv_total_as_printed": "pv_domestic", "pv_domestic_ev": "ev_domestic"})
    # after the split each release opens with its company's summary (Domestic Sales / International
    # Business / Total): PV or CV by what the release contains, not by who filed it (the October 2025 CV
    # release was filed under the PV company's symbol)
    cv_files = set(d[d.segment.isin(["cv_hcv_trucks", "cv_ilmcv_trucks", "cv_scv_cargo_pickup", "cv_total"])].source_file)
    is_cv = d.source_file.isin(cv_files)
    for printed, pv_name, cv_name in (("company_domestic", "pv_domestic", "cv_domestic"),
                                      ("company_exports", "pv_exports", "cv_exports")):
        seg = seg.mask((d.segment == printed) & is_cv, cv_name).mask((d.segment == printed) & ~is_cv, pv_name)
    d["measure"] = seg
    d["source"] = d.year_role.map({"current": "release", "prior_year": "release_ly", "other": "release_pm"})
    out = d[d.measure.isin(MEASURES)][["period", "measure", "value", "source", "filed_at", "source_file"]]
    # 2021-22 releases split PV into ICE and EV: their sum is domestic PV
    ice_ev = d[d.segment.isin(["pv_domestic_ice", "pv_domestic_ev"])]
    summed = (ice_ev.groupby(["period", "source", "filed_at", "source_file"]).value.agg(["sum", "count"])
              .reset_index().query("count == 2"))
    summed = summed.assign(measure="pv_domestic").rename(columns={"sum": "value"}).drop(columns="count")
    return pd.concat([out, summed], ignore_index=True)


def siam_readings():
    s = pd.read_csv(RAW_DIR / "extracted" / "siam_model_groups.csv")
    s = s[(s.period_type == "month") & (s.year_role == "current") & s.segment.isin(["PV", "CV"])]
    s = s[s.source_file == s.period.map(s.groupby("period").source_file.max())]      # one filing per month
    skipped = pd.read_csv(RAW_DIR / "extracted" / "siam_skipped_rows.csv")
    incomplete = set(skipped.period)
    rows = []
    for (period, segment, measure), g in s.groupby(["period", "segment", "measure"]):
        if measure not in ("domestic_sales", "exports"):
            continue
        name = f"{segment.lower()}_{'domestic' if measure == 'domestic_sales' else 'exports'}"
        rows.append({"period": period, "measure": name, "value": g.value.sum(),
                     "source": "siam_incomplete" if period in incomplete else "siam",
                     "source_file": g.source_file.iloc[0]})
    out = pd.DataFrame(rows)
    dom = out[out.measure.isin(["pv_domestic", "cv_domestic"])].groupby(["period", "source"], as_index=False)
    total = dom.agg(value=("value", "sum"), source_file=("source_file", "first"), n=("measure", "count"))
    total = total[total.n == 2].drop(columns="n").assign(measure="total_domestic")
    return pd.concat([out, total], ignore_index=True)


def prose_readings():
    p = pd.read_csv(RAW_DIR / "extracted" / "prose_headlines.csv")
    p = p.drop_duplicates(["data_month", "measure"], keep="last")
    w = p.pivot(index="data_month", columns="measure", values="value")
    ok = (w.pv_domestic + w.cv_domestic - w.total_domestic).abs() <= 2           # self-consistent only
    keep = w[ok][["pv_domestic", "cv_domestic", "total_domestic"]].stack().reset_index()
    keep.columns = ["period", "measure", "value"]
    return keep.assign(source="prose")


def agree(a, b):
    return abs(a - b) <= max(2, 0.005 * max(abs(a), abs(b)))


QUARTER_SEGMENTS = {"pv_total_as_printed": "pv_domestic", "pv_domestic": "pv_domestic", "cv_domestic": "cv_domestic",
                    "total_domestic": "total_domestic"}
COUNTED = ("verified", "single", "conflict", "derived")


def printed_quarters():
    """{(quarter, measure): value} from the releases' quarter columns (2019 onward): this year's column of the
    latest filing, else the 'same quarter last year' column of the next year's release."""
    d = pd.read_csv(RAW_DIR / "extracted" / "wholesale_releases.csv")
    d = d[(d.period_type == "quarter") & d.segment.isin(QUARTER_SEGMENTS) & (d.year_role != "other")]
    d = d.assign(measure=d.segment.map(QUARTER_SEGMENTS), rank=(d.year_role != "current").astype(int))
    d = d.sort_values(["rank", "filed_at"], ascending=[True, False])
    return {(q, m): v for (q, m), v in d.groupby(["period", "measure"]).value.first().items()}


def quarter_months(quarter):
    fy, n = int(quarter[2:4]) + 2000, int(quarter[-1])
    start = pd.Period(f"{fy - 1}-04", "M") + 3 * (n - 1)
    return [str(start + k) for k in range(3)]


def fill_from_quarters(t):
    """A month that is empty or incomplete, in a quarter whose total is printed and whose other two months
    are complete readings, = the quarter's total - the other two (e.g. April 2020, printed 'NA' in the April
    2021 release: Q1 FY21 PV 14,571 - May 3,152 - June 11,419 = 0). Prints how many quarters add up."""
    quarters = printed_quarters()
    agree_n = checked = 0
    for (quarter, measure), printed in quarters.items():
        months = quarter_months(quarter)
        rows = t[(t.measure == measure) & t.month.isin(months)].set_index("month")
        if len(rows) != 3:
            continue
        good = rows.status.isin(COUNTED) & rows.value.notna()
        if good.all():
            checked += 1
            agree_n += agree(rows.value.sum(), printed)
        elif (~good).sum() == 1:
            month = rows.index[~good][0]
            others = rows[good]
            value = printed - others.value.sum()
            if value >= 0:
                parts = " - ".join(f"{m} {v:g}" for m, v in others.value.items())
                sel = (t.month == month) & (t.measure == measure)
                t.loc[sel, ["value", "source", "status", "readings"]] = [
                    value, "derived", "derived", f"quarter {quarter} printed {printed:g} - {parts}"]
    print(f"Printed quarter totals: {agree_n} of {checked} quarters add up from their months (within 0.5%)")


def keep_what_adds_up(t):
    """Two documents disagree on cars or trucks for a month: keep the reading that adds up with the month's other
    complete readings (cars + trucks = total), whatever its source. E.g. Aug 2018 cars: Tata's Aug 2019 release
    restated them as 17,351; SIAM's 18,420 + trucks 39,859 = the total 58,279 printed at the time."""
    for x in t[(t.status == "conflict") & t.measure.isin(["pv_domestic", "cv_domestic"])].itertuples():
        month = t[t.month == x.month].set_index("measure")
        other = "cv_domestic" if x.measure == "pv_domestic" else "pv_domestic"
        if not {month.at[other, "status"], month.at["total_domestic", "status"]} <= {"verified", "single"}:
            continue
        need = month.at["total_domestic", "value"] - month.at[other, "value"]
        readings = {s: float(v) for s, v in (r.split("=") for r in x.readings.split("; ")) if s != "siam_incomplete"}
        fits = [s for s, v in readings.items() if agree(v, need)]
        if fits and not agree(x.value, need):
            t.loc[x.Index, ["value", "source"]] = [readings[fits[0]], fits[0]]
            print(f"  {x.month} {x.measure}: kept {fits[0]} {readings[fits[0]]:g} (adds up to the total) "
                  f"instead of {x.source} {x.value:g}")


def main():
    r = pd.concat([release_readings(), siam_readings(), prose_readings()], ignore_index=True)
    r = r[(r.period >= FIRST) & (r.period <= LAST)]
    rows = []
    for (period, measure), g in r.groupby(["period", "measure"]):
        g = g.sort_values("filed_at", na_position="first")
        by_source = {}
        for src in PREFERENCE + ["siam_incomplete"]:
            vals = g[g.source == src].value.tolist()
            if vals:
                by_source[src] = vals[-1]                     # the latest filing of that kind
        # majority vote: the value most independent readings agree with; ties go to the preferred source.
        # An incomplete SIAM sum (a row unreadable) is shown but does not vote.
        voters = {s: v for s, v in by_source.items() if s != "siam_incomplete"}
        if voters:
            def support(src):
                return sum(1 for v in voters.values() if agree(v, voters[src]))
            main_src = max(voters, key=lambda s: (support(s), -PREFERENCE.index(s)))
            value = voters[main_src]
            others = [v for s, v in voters.items() if s != main_src]
            agreeing = support(main_src) - 1
            status = "verified" if agreeing else ("conflict" if others else "single")
        else:
            main_src, value, status = "siam_incomplete", by_source["siam_incomplete"], "incomplete"
        rows.append({"month": period, "measure": measure, "value": value, "source": main_src, "status": status,
                     "readings": "; ".join(f"{s}={v:g}" for s, v in by_source.items())})
    t = pd.DataFrame(rows)
    months = pd.period_range(FIRST, LAST, freq="M").strftime("%Y-%m")
    full = pd.MultiIndex.from_product([months, MEASURES], names=["month", "measure"]).to_frame(index=False)
    t = full.merge(t, on=["month", "measure"], how="left")
    fill_from_quarters(t)
    keep_what_adds_up(t)
    # derived: after the split there is no combined total (total = PV + CV); a lost PV row is total - CV.
    # An incomplete SIAM total (a row unreadable) is replaced by PV + CV when both come from complete readings
    w = t.pivot(index="month", columns="measure", values="value")
    st = t.pivot(index="month", columns="measure", values="status")
    for month in w.index:
        pv, cv, tot = w.at[month, "pv_domestic"], w.at[month, "cv_domestic"], w.at[month, "total_domestic"]
        parts_complete = "incomplete" not in (st.at[month, "pv_domestic"], st.at[month, "cv_domestic"])
        fill = None
        if (pd.isna(tot) or st.at[month, "total_domestic"] == "incomplete") and pd.notna(pv) and pd.notna(cv) \
                and parts_complete:
            fill = ("total_domestic", pv + cv, f"pv_domestic + cv_domestic = {pv:g} + {cv:g}")
        elif pd.isna(pv) and pd.notna(tot) and pd.notna(cv):
            fill = ("pv_domestic", tot - cv, f"total_domestic - cv_domestic = {tot:g} - {cv:g}")
        if fill:
            m = (t.month == month) & (t.measure == fill[0])
            t.loc[m, ["value", "source", "status", "readings"]] = [fill[1], "derived", "derived", fill[2]]
    # EVs first appear in the releases in FY22; PV exports were not printed from April 2020 to August 2021
    released = set(r[r.source == "release"].period)
    not_reported = (((t.measure == "ev_total") & (t.month < "2021-10"))
                    | ((t.measure == "ev_domestic") & ~t.month.between("2021-10", "2022-09"))
                    | ((t.measure == "pv_exports") & t.month.between("2020-04", "2021-08") & t.month.isin(released)))
    t.loc[t.value.isna() & not_reported, "status"] = "not reported"
    t.loc[t.value.isna() & ~not_reported, "status"] = "missing"
    t.to_csv(RAW_DIR / "extracted" / "tata_monthly.csv", index=False)

    print("Status by measure (months Apr 2015 - Sep 2026):")
    print(pd.crosstab(t.measure, t.status).to_string())
    print("\nMissing:")
    for m, g in t[t.status == "missing"].groupby("measure"):
        print(f"  {m}: {', '.join(g.month)}")
    print("\nConflicts (kept value first):")
    for x in t[t.status == "conflict"].itertuples():
        print(f"  {x.month} {x.measure}: {x.value:g} from {x.source} | {x.readings}")


if __name__ == "__main__":
    main()
