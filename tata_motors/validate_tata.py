"""
Tata Motors module — last pipeline step: end-to-end check of everything the pages show.

Each figure is worked out again here from the base tables (wholesale_monthly, registrations_monthly,
siam_model_groups via the model mix, financials_presentation, financials_costs) or from the totals Tata printed,
WITHOUT using analysis.py / forecast.py code, and compared with the tables the pages read.
  PASS  agrees
  WARN  a known, explained exception (listed in KNOWN); the page says so too
  FAIL  disagrees: the run exits 1, so run_tata_pipeline.py stops
  INFO  a count to show (gaps, disagreements between sources, forecast accuracy)
Writes tata_market.validation_checks (area, check_name, status, detail, checked_at) and prints every check.

    python tata_motors/validate_tata.py          (from business_agent, after analysis.py and forecast.py)
"""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from common import RAW_DIR  # noqa: E402  (also puts business_agent on sys.path and loads .env)
from db import get_engine, read_sql  # noqa: E402

SCHEMA = "tata_market"
COUNTS = ("verified", "single", "conflict", "derived")       # a month that counts (read completely)
PRINTED_SEGMENTS = {"pv_total_as_printed": "pv_domestic", "pv_domestic": "pv_domestic", "cv_domestic": "cv_domestic",
                    "total_domestic": "total_domestic"}
PEER_SETS = {  # the same sets as the Market Share page, written out again
    "pv_tata_maruti_mm": {"TATA": "pv_domestic", "MARUTI": "pv_domestic", "M&M": "pv_domestic"},
    "pv_incl_hyundai": {"TATA": "pv_domestic", "MARUTI": "pv_domestic", "M&M": "pv_domestic", "HYUNDAI": "pv_domestic"},
    "cv_tata_al_vecv_mm": {"TATA": "cv_domestic", "ASHOKLEY": "cv_domestic", "EICHERMOT": "cv_domestic",
                           "M&M": "cv_domestic"},
    "cv_tata_al_vecv": {"TATA": "cv_domestic", "ASHOKLEY": "cv_domestic", "EICHERMOT": "cv_domestic"},
}
# Growth Opportunities: which Tata model families and which competitor filings make each segment
FAMILIES = {"small_cars": ["Hatchbacks & sedans"],
            "suvs": ["Nexon & Punch (compact SUVs)", "Curvv & Sierra (mid-size SUVs)", "Safari, Harrier & large SUVs"],
            "small_trucks": ["Small cargo & pickups (up to 3.5 t)"],
            "medium_heavy_trucks": ["Light & medium trucks (3.5-12 t)", "Heavy trucks (over 12 t)"]}
RIVALS = {("suvs", "Maruti Suzuki"): ("MARUTI", "pv_uv_domestic"), ("suvs", "Mahindra"): ("M&M", "pv_domestic"),
          ("small_trucks", "Mahindra"): ("M&M", "cv_lcv_domestic"), ("small_trucks", "Maruti Suzuki"): ("MARUTI", "cv_domestic"),
          ("small_trucks", "Ashok Leyland"): ("ASHOKLEY", "cv_lcv_domestic"),
          ("medium_heavy_trucks", "Ashok Leyland"): ("ASHOKLEY", "cv_mhcv_domestic"),
          ("medium_heavy_trucks", "Volvo Eicher"): ("EICHERMOT", "cv_domestic"),
          ("car_exports", "Tata Motors"): ("TATA", "pv_exports"), ("car_exports", "Maruti Suzuki"): ("MARUTI", "exports"),
          ("truck_exports", "Tata Motors"): ("TATA", "cv_exports"), ("truck_exports", "Ashok Leyland"): ("ASHOKLEY", "exports"),
          ("truck_exports", "Volvo Eicher"): ("EICHERMOT", "exports"), ("electric_cars", "Tata Motors"): ("TATA", "ev_total")}
NON_GOODS = ["Buses & vans (Winger, Starbus)", "Passenger carriers (Magic, Venture)"]
# exceptions that are understood and explained on the pages: {check: {key: why}}
KNOWN = {
    "results": {("pv", "FY22-Q1"): "Apr-Jun 2021: the only readable deck is a year later, on the segments revised "
                                   "after the January 2022 reorganisation",
                ("cv", "FY22-Q1"): "same reason as PV"},
    "registrations": {"FY20": "BS-IV to BS-VI change: dealers sold old stock while Tata cut dispatches"},
    "model_rows": {"FY20": "two SIAM reports with unreadable rows (May 2019, Jan 2020)"},
    "pv_plus_cv": {},       # Aug 2018 was here until verify_tata kept the reading that adds up (18,420)
}
SHOWN = ("pv", "cv", "cv_standalone", "jlr")          # businesses on the Financials page

checks = []


def check(area, name, problems, ok_text, warn=None, info=False):
    """problems: list of texts (empty = PASS); warn: problems that are known exceptions (WARN, not FAIL)."""
    warn = warn or []
    if info:
        status = "INFO"
    elif problems:
        status = "FAIL"
    elif warn:
        status = "WARN"
    else:
        status = "PASS"
    shown = problems or warn
    detail = ok_text + ("" if not shown else " | " + "; ".join(map(str, shown[:8]))
                        + (f" (+{len(shown) - 8} more)" if len(shown) > 8 else ""))
    checks.append({"area": area, "check_name": name, "status": status, "detail": detail})


def close(a, b, rel=0.005, absolute=2):
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def fy_of(month):
    m = pd.Timestamp(month)
    return f"FY{(m.year + (m.month >= 4)) % 100:02d}"


def quarter_months(quarter):
    fy, n = int(quarter[2:4]) + 2000, int(quarter[-1])
    start = pd.Period(f"{fy - 1}-04", "M") + 3 * (n - 1)
    return [(start + k).to_timestamp() for k in range(3)]


# --- data ----------------------------------------------------------------------------------------------------
def load():
    t = {}
    for name in ("wholesale_monthly", "registrations_monthly", "vahan_files", "financials_presentation",
                 "financials_costs", "source_documents", "analysis_fy_summary", "analysis_market_share",
                 "analysis_registration_share", "analysis_registrations_vs_wholesale", "analysis_model_mix", "analysis_model_rows",
                 "analysis_financials", "analysis_cost_shares", "analysis_growth_players", "analysis_growth_supply",
                 "forecast_monthly", "forecast_totals", "forecast_health", "forecast_backtest", "forecast_track",
                 "forecast_accuracy"):
        t[name] = read_sql(f"SELECT * FROM {SCHEMA}.{name}")
    w = t["wholesale_monthly"]
    w["month"] = pd.to_datetime(w.month)
    w["counts"] = w.status.isin(COUNTS) & w.units.notna()
    w["fy"] = w.month.map(fy_of)
    r = t["registrations_monthly"]
    r["month"] = pd.to_datetime(r.month)
    r["fy"] = r.month.map(fy_of)
    return t


def counted(w, symbol, measure):
    """Monthly counted units of one filing measure, indexed by month."""
    s = w[(w.symbol == symbol) & (w.measure == measure) & w.counts]
    return s.set_index("month").units.astype(float)


def full_year(w, symbol, measure):
    """{FY: units} for financial years with all 12 months counted."""
    s = w[(w.symbol == symbol) & (w.measure == measure) & w.counts]
    g = s.groupby("fy").agg(units=("units", "sum"), months=("month", "nunique"))
    return g[g.months == 12].units.astype(float).to_dict()


# --- 1. sales ------------------------------------------------------------------------------------------------
def sales(t):
    w = t["wholesale_monthly"]
    pv, cv, tot = (counted(w, "TATA", m) for m in ("pv_domestic", "cv_domestic", "total_domestic"))
    both = pd.concat([pv.rename("pv"), cv.rename("cv"), tot.rename("total")], axis=1, sort=True).dropna()
    off = [(m, r) for m, r in both.iterrows() if not close(r.pv + r.cv, r.total)]
    known = KNOWN["pv_plus_cv"]
    check("Sales", "Cars + trucks = total, every month",
          [f"{m:%b %Y}: {r.pv:,.0f} + {r.cv:,.0f} vs {r.total:,.0f}" for m, r in off if f"{m:%Y-%m}" not in known],
          f"{len(both) - len(off)} of {len(both)} months: passenger + commercial vehicles = Tata's total (within 0.5%)",
          warn=[f"{m:%b %Y}: {r.pv:,.0f} + {r.cv:,.0f} vs {r.total:,.0f} ({known[f'{m:%Y-%m}']})" for m, r in off
                if f"{m:%Y-%m}" in known])

    rel = pd.read_csv(RAW_DIR / "extracted" / "wholesale_releases.csv")
    rel = rel[rel.segment.isin(PRINTED_SEGMENTS) & (rel.year_role != "other")]
    rel = rel.assign(measure=rel.segment.map(PRINTED_SEGMENTS), rank=(rel.year_role != "current").astype(int))
    rel = rel.sort_values(["rank", "filed_at"], ascending=[True, False])
    quarters = rel[rel.period_type == "quarter"].groupby(["period", "measure"]).value.first()
    tata = w[w.symbol == "TATA"].set_index(["measure", "month"])
    bad, n, skipped = [], 0, 0
    for (quarter, measure), printed in quarters.items():
        keys = [(measure, m) for m in quarter_months(quarter)]
        if not all(k in tata.index for k in keys):
            continue
        rows = tata.loc[keys]
        if not rows.counts.all():
            continue
        if (rows.status == "derived").any():
            skipped += 1                    # that month was worked out FROM this quarter: it adds up by design
            continue
        n += 1
        if not close(rows.units.sum(), printed):
            bad.append(f"{measure} {quarter}: months {rows.units.sum():,.0f} vs printed {printed:,.0f}")
    check("Sales", "Months add up to the printed quarters", bad,
          f"{n - len(bad)} of {n} printed quarter totals equal their three months (within 0.5%); {skipped} quarters "
          "not counted because one month was worked out from them")

    # March releases print the whole financial year (other months print the year so far). The March 2023 release
    # also has a Jan-Mar column that the reader labels FY23: a quarter is always smaller, so the year is the largest
    years = rel[(rel.period_type == "fy") & (pd.to_datetime(rel.data_month).dt.month == 3)]
    years = years.groupby(["period", "measure"]).value.max()
    fy = t["analysis_fy_summary"].set_index(["measure", "fy"])
    bad, n = [], 0
    for (period, measure), printed in years.items():
        if (measure, period) in fy.index and fy.loc[(measure, period)].complete:
            n += 1
            ours = fy.loc[(measure, period)].units
            if not close(ours, printed):
                bad.append(f"{measure} {period}: ours {ours:,.0f} vs printed {printed:,.0f}")
    check("Sales", "Years add up to the printed annual totals", bad,
          f"{n - len(bad)} of {n} annual totals printed in Tata's March releases equal our 12 months (within 0.5%)")

    bad = []
    tw = w[w.symbol == "TATA"]
    for (measure, year), g in tw.groupby(["measure", "fy"]):
        ok = g[g.counts]
        if ok.empty:
            continue
        if (measure, year) not in fy.index:
            bad.append(f"{measure} {year} missing")
            continue
        row = fy.loc[(measure, year)]
        complete = len(ok) == 12
        if row.months_counted != len(ok) or bool(row.complete) != complete or \
                row.units_in_counted_months != ok.units.sum() or (complete and row.units != ok.units.sum()):
            bad.append(f"{measure} {year}")
    check("Sales", "Year totals on the Sales page", bad,
          f"{len(fy)} year rows: totals, months counted and 'complete' all recomputed from the months")


# --- 2. market share -----------------------------------------------------------------------------------------
def market(t):
    w, ms = t["wholesale_monthly"], t["analysis_market_share"]
    bad, n = [], 0
    for name, members in PEER_SETS.items():
        m = pd.concat([counted(w, s, measure).rename(s) for s, measure in members.items()], axis=1, sort=True).dropna()
        m = m[m.sum(axis=1) > 0]
        got = ms[(ms.peer_set == name) & (ms.period_type == "month")]
        got = got.pivot(index="period", columns="symbol", values="units")
        got.index = pd.to_datetime(got.index)
        if set(got.index) != set(m.index):
            bad.append(f"{name}: months differ ({len(got)} vs {len(m)})")
            continue
        diff = (got[list(members)].sort_index() - m.sort_index()).abs().to_numpy().max()
        n += len(m)
        if diff > 0.5:
            bad.append(f"{name}: a month differs by {diff:,.0f} vehicles")
    sums = ms.groupby(["peer_set", "period_type", "period"]).agg(share=("share_pct", "sum"), units=("units", "sum"),
                                                                 total=("set_units", "first"))
    off = sums[(sums.share - 100).abs() > 0.01]
    bad += [f"{k}: shares add to {v:.2f}%" for k, v in off.share.items()]
    off = sums[(sums.units - sums.total).abs() > 0.5]
    bad += [f"{k}: makers add to {r.units:,.0f}, total {r.total:,.0f}" for k, r in off.iterrows()]
    check("Market share", "Shares among the filing makers", bad,
          f"{n} peer-set months equal the makers' own filings; every month and year adds up to 100%")

    r, rs = t["registrations_monthly"], t["analysis_registration_share"]
    bad = []
    month = r.groupby(["category_group", "month", "company"]).units.sum()
    got = rs[rs.period_type == "month"].assign(month=lambda d: pd.to_datetime(d.period + "-01"))
    got = got.set_index(["category_group", "month", "company"]).units
    if len(got) != len(month) or (got.reindex(month.index) - month).abs().max() > 0.5:
        bad.append("monthly registrations by company differ")
    months = r.groupby(["category_group", "fy"]).month.nunique()
    full = months[months == 12].index
    year = r.groupby(["category_group", "fy", "company"]).units.sum()
    year = year[[k[:2] in set(full) for k in year.index]]
    got = rs[rs.period_type == "fy"].set_index(["category_group", "period", "company"]).units
    if len(got) != len(year) or (got.reindex(year.index) - year).abs().max() > 0.5:
        bad.append("yearly registrations by company differ")
    sums = rs.groupby(["category_group", "period_type", "period"]).share_pct.sum()
    bad += [f"{k}: shares add to {v:.2f}%" for k, v in sums[(sums - 100).abs() > 0.01].items()]
    tata = {k: v for k, v in (year.xs("Tata Motors", level="company") / year.groupby(level=[0, 1]).sum()).items()}
    check("Market share", "Whole market (VAHAN registrations)", bad,
          f"{len(month):,} company-months and {len(year):,} company-years recomputed from the VAHAN rows; e.g. Tata "
          f"cars FY26 {100 * tata.get(('Four Wheeler', 'FY26'), np.nan):.1f}%, trucks FY26 "
          f"{100 * tata.get(('Goods Vehicle', 'FY26'), np.nan):.1f}%")

    vf = t["vahan_files"]
    bad = [f"{x.source_file}: {x.rows_not_adding_up} makers' months don't add up" for x in vf.itertuples()
           if x.status == "ok" and x.rows_not_adding_up]
    check("Market share", "VAHAN files add up", bad,
          f"{(vf.status == 'ok').sum()} files: every maker's months add up to its printed total")

    pv = counted(w, "TATA", "pv_domestic")
    reg = r[(r.company == "Tata Motors") & (r.category_group == "Four Wheeler")].groupby("month").units.sum()
    both = pd.concat([reg.rename("reg"), pv.rename("sent")], axis=1, sort=True).dropna()
    both["fy"] = both.index.map(fy_of)
    yr = both.groupby("fy").agg(reg=("reg", "sum"), sent=("sent", "sum"), months=("reg", "size"))
    yr = yr[yr.months == 12]
    ratio = yr.reg / yr.sent
    out = ratio[(ratio < 0.9) | (ratio > 1.1)]
    check("Market share", "Cars registered vs sent to dealers", [f"{k}: {v:.2f}" for k, v in out.items()
                                                                  if k not in KNOWN["registrations"]],
          f"{len(ratio)} full years: registrations / dispatches between 0.9 and 1.1 "
          f"({ratio.min():.2f}–{ratio.max():.2f})",
          warn=[f"{k}: {v:.2f} ({KNOWN['registrations'][k]})" for k, v in out.items() if k in KNOWN["registrations"]])


# --- 3. model mix --------------------------------------------------------------------------------------------
def model_mix(t):
    mix = t["analysis_model_mix"]
    sums = mix.groupby(["segment", "period_type", "period"]).agg(units=("units", "sum"), seg=("segment_units", "first"),
                                                                 share=("share_pct", "sum"))
    bad = [f"{k}: families {r.units:,.0f} vs {r.seg:,.0f}" for k, r in sums.iterrows() if abs(r.units - r.seg) > 0.5]
    bad += [f"{k}: shares {r.share:.2f}%" for k, r in sums.iterrows() if abs(r.share - 100) > 0.01]
    check("Model mix", "Families add up to their segment", bad,
          f"{len(sums)} segment-periods: model families add up to the segment and to 100%")

    fy = mix[(mix.period_type == "fy") & mix.complete]
    q = mix[mix.period_type == "quarter"].assign(fy=lambda d: d.period.str[:4])
    q = q.groupby(["segment", "family", "fy"]).units.sum()
    bad = []
    for x in fy.itertuples():
        got = q.get((x.segment, x.family, x.period), 0)
        if abs(got - x.units) > 0.5:
            bad.append(f"{x.segment} {x.family} {x.period}: quarters {got:,.0f} vs year {x.units:,.0f}")
    check("Model mix", "Quarters add up to the year", bad,
          f"{len(fy)} family-years: the four quarters add up to the year")

    rows = t["analysis_model_rows"].groupby(["segment", "family", "quarter"]).units.sum()
    q = mix[mix.period_type == "quarter"].set_index(["segment", "family", "period"]).units
    off = (rows.reindex(q.index).fillna(0) - q).abs()
    check("Model mix", "Models add up to their family", [f"{k}: {v:,.0f}" for k, v in off[off > 0.5].items()],
          f"{len(q)} family-quarters: the model rows the page opens add up to the family")

    years = fy.groupby(["segment", "period"]).vs_total_pct.first()
    off = years[(years - 100).abs() > 0.5]
    check("Model mix", "Model rows match Tata's verified totals",
          [f"{s} {p}: {v:.1f}%" for (s, p), v in off.items() if p not in KNOWN["model_rows"]],
          f"{len(years) - len(off)} of {len(years)} segment-years: model rows = Tata's own total (within 0.5%)",
          warn=[f"{s} {p}: {v:.1f}% ({KNOWN['model_rows'][p]})" for (s, p), v in off.items() if p in KNOWN["model_rows"]])


# --- 4. financials -------------------------------------------------------------------------------------------
def financials(t):
    f, p = t["analysis_financials"], t["financials_presentation"]
    bad = []
    for col, num in (("ebitda_margin_pct", "ebitda_crore"), ("ebit_margin_pct", "ebit_crore")):
        calc = 100 * f[num] / f.revenue_crore
        off = f[(calc - f[col]).abs() > 0.01]
        bad += [f"{x.business} {x.quarter} {col}" for x in off.itertuples()]
    # (only the businesses on the page: 'others' holds corporate items and profit shares that EBIT includes)
    bad += [f"{x.business} {x.quarter}: EBIT {x.ebit_crore:,.0f} > EBITDA {x.ebitda_crore:,.0f}"
            for x in f[f.business.isin(SHOWN) & (f.ebit_crore > f.ebitda_crore)].itertuples()]
    first = p.pivot_table(index=["business", "quarter"], columns="measure", values="value_crore", aggfunc="first")
    for x in f.itertuples():
        for measure in ("revenue", "ebitda", "ebit"):
            v = first.loc[(x.business, x.quarter), measure] if (x.business, x.quarter) in first.index else np.nan
            if not (pd.isna(v) and pd.isna(getattr(x, f"{measure}_crore"))) and v != getattr(x, f"{measure}_crore"):
                bad.append(f"{x.business} {x.quarter} {measure}: page {getattr(x, f'{measure}_crore')} vs deck {v}")
    prior = f.assign(key=f.quarter.str[2:4].astype(int) + 1, q=f.quarter.str[4:])
    prior = {(b, f"FY{k:02d}{q}"): v for b, k, q, v in zip(prior.business, prior.key, prior.q, prior.revenue_crore)}
    for x in f.itertuples():
        before = prior.get((x.business, x.quarter))
        want = 100 * (x.revenue_crore / before - 1) if before else np.nan
        if not (pd.isna(want) and pd.isna(x.revenue_yoy_pct)) and not abs(want - x.revenue_yoy_pct) <= 0.01:
            bad.append(f"{x.business} {x.quarter} growth")
    check("Financials", "Page figures = the decks, margins and growth recomputed", bad,
          f"{len(f)} quarter rows: revenue, EBITDA, EBIT = the first-reported deck values; margins, growth and "
          "EBIT ≤ EBITDA recomputed")

    both = f[f.results_revenue_crore.notna()]
    off = both[(100 * (both.revenue_crore / both.results_revenue_crore - 1)).abs() > 0.5]
    check("Financials", "Revenue = the official results",
          [f"{x.business} {x.quarter}" for x in off.itertuples() if (x.business, x.quarter) not in KNOWN["results"]],
          f"{len(both) - len(off)} of {len(both)} quarters within 0.5% of the stock-exchange results",
          warn=[f"{x.business} {x.quarter} ({KNOWN['results'][(x.business, x.quarter)]})" for x in off.itertuples()
                if (x.business, x.quarter) in KNOWN["results"]])

    c, s = t["financials_costs"], t["analysis_cost_shares"]
    lines = ["grant_crore", "materials_crore", "employee_crore", "other_crore", "product_dev_crore", "fx_crore"]
    calc = c.revenue_crore + c[lines].fillna(0).sum(axis=1)
    off = c[(calc - c.ebitda_crore).abs() > np.maximum(3, 0.005 * c.revenue_crore)]
    bad = [f"{x.business} {x.quarter}" for x in off.itertuples()]
    margin = 100 + s.grant_pct + s.fx_pct - s.materials_pct - s.employee_pct - s.other_pct - s.product_dev_pct
    off = s[(margin - s.ebitda_margin_pct).abs() > 0.6]
    bad += [f"{x.business} {x.quarter} shares" for x in off.itertuples()]
    check("Financials", "Cost lines add up to EBITDA", bad,
          f"{len(c)} quarters: revenue + every cost line = the printed EBITDA, and the cost shares give the margin")


# --- 5. growth -----------------------------------------------------------------------------------------------
def growth(t):
    w, pl, r = t["wholesale_monthly"], t["analysis_growth_players"], t["registrations_monthly"]
    mix = t["analysis_model_mix"]
    sums = pl.groupby(["segment", "fy"]).agg(units=("units", "sum"), group=("group_units", "first"),
                                             share=("share_pct", "sum"))
    bad = [f"{k}: players {v.units:,.0f} vs group {v.group:,.0f}" for k, v in sums.iterrows()
           if abs(v.units - v.group) > 0.5]
    bad += [f"{k}: shares {v.share:.2f}%" for k, v in sums.iterrows() if abs(v.share - 100) > 0.01]
    check("Growth", "Players add up to their group", bad, f"{len(sums)} segment-years add up to the group and to 100%")

    bad, n = [], 0
    months = r.groupby(["category_group", "fy"]).month.nunique()
    reg = r[r.company == "Tata Motors"].groupby(["category_group", "fy"]).units.sum()
    for seg, group in (("cars", "Four Wheeler"), ("trucks", "Goods Vehicle")):
        tata = pl[(pl.segment == seg) & (pl.player == "Tata Motors")].set_index("fy").units
        for year, units in tata.items():
            n += 1
            if months.get((group, year)) != 12 or abs(reg.get((group, year), np.nan) - units) > 0.5:
                bad.append(f"{seg} {year}")
    fam = mix[(mix.period_type == "fy") & mix.complete]
    for seg, families in FAMILIES.items():
        want = fam[fam.family.isin(families)].groupby("period").units.sum()
        got = pl[(pl.segment == seg) & (pl.player == "Tata Motors")].set_index("fy").units
        n += len(got)
        bad += [f"{seg} {y}" for y, u in got.items() if abs(want.get(y, np.nan) - u) > 0.5]
    for (seg, player), (symbol, measure) in RIVALS.items():
        want = full_year(w, symbol, measure)
        got = pl[(pl.segment == seg) & (pl.player == player)].set_index("fy").units
        n += len(got)
        bad += [f"{seg} {player} {y}" for y, u in got.items() if abs(want.get(y, np.nan) - u) > 0.5]
    small = {y: v - full_year(w, "MARUTI", "pv_uv_domestic").get(y, np.nan)
             - full_year(w, "MARUTI", "pv_van_domestic").get(y, np.nan)
             for y, v in full_year(w, "MARUTI", "pv_domestic").items()}
    got = pl[(pl.segment == "small_cars") & (pl.player == "Maruti Suzuki")].set_index("fy").units
    n += len(got)
    bad += [f"small cars Maruti {y}" for y, u in got.items() if abs(small.get(y, np.nan) - u) > 0.5]
    check("Growth", "Every player's figure = its source", bad,
          f"{n} player-years: Tata = VAHAN or its model families; rivals = 12 months of their own filings "
          "(Maruti small cars = all cars − utility vehicles − vans)")

    pvs = fam[fam.segment == "PV"]
    cover = pvs.groupby("period").agg(seg=("segment_units", "first"))
    inside = pvs[pvs.family.isin(FAMILIES["small_cars"] + FAMILIES["suvs"] + ["Vans (Venture)"])]
    cover["in_segments"] = inside.groupby("period").units.sum()
    cvs = fam[fam.segment == "CV"]
    cover_cv = cvs.groupby("period").agg(seg=("segment_units", "first"))
    inside = cvs[cvs.family.isin(FAMILIES["small_trucks"] + FAMILIES["medium_heavy_trucks"] + NON_GOODS)]
    cover_cv["in_segments"] = inside.groupby("period").units.sum()
    bad = [f"cars {y}" for y, x in cover.iterrows() if abs(x.seg - x.in_segments) > 0.5]
    bad += [f"trucks {y}" for y, x in cover_cv.iterrows() if abs(x.seg - x.in_segments) > 0.5]
    check("Growth", "Segments cover every Tata vehicle", bad,
          f"{len(cover)} car years: small cars + SUVs (+ old vans) = all cars; {len(cover_cv)} truck years: small + "
          "medium & heavy + buses/vans/passenger carriers = all commercial vehicles; nothing counted twice")

    sup, vs = t["analysis_growth_supply"], t["analysis_registrations_vs_wholesale"]
    vs = vs.assign(fy=pd.to_datetime(vs.month).map(fy_of))
    g = vs.groupby(["segment", "fy"]).agg(reg=("registrations", "sum"), sent=("wholesale", "sum"))
    bad = []
    for x in sup.itertuples():
        reg_, sent = g.loc[(x.segment, x.fy)]
        want = 100 * reg_ / (sent - (x.non_goods or 0))
        if abs(reg_ - x.registrations) > 0.5 or abs(sent - x.wholesale) > 0.5 or abs(want - x.registered_per_100) > 0.01:
            bad.append(f"{x.segment} {x.fy}")
    check("Growth", "Registered per 100 sent", bad, f"{len(sup)} segment-years recomputed")


# --- 6. forecast ---------------------------------------------------------------------------------------------
def forecast(t):
    m, tot, h, bt, w = (t[k] for k in ("forecast_monthly", "forecast_totals", "forecast_health", "forecast_backtest",
                                       "wholesale_monthly"))
    m = m.assign(month=pd.to_datetime(m.month))
    bad = []
    for x in tot.itertuples():
        part = m[(m.measure == x.measure) & m.month.between(pd.Timestamp(x.first_month), pd.Timestamp(x.last_month))]
        if len(part) != x.horizon_months or abs(part.forecast.sum() - x.forecast) > x.horizon_months / 2:  # rounding
            bad.append(f"{x.measure} {x.horizon_months} months")
    bad += [f"{x.measure} {x.month:%b %Y}" for x in m[(m.low > m.forecast) | (m.forecast > m.high)].itertuples()]
    bad += [f"{x.measure} {x.horizon_months} months" for x in tot[(tot.low > tot.forecast) | (tot.forecast > tot.high)]
            .itertuples()]
    check("Forecast", "Totals and ranges", bad,
          f"{len(tot)} totals = the sum of their months; every month and total sits inside its range")

    tata = w[w.symbol == "TATA"].set_index(["measure", "month"])
    bad = []
    for x in h[h.actual.notna()].itertuples():
        key = (x.measure, pd.Timestamp(x.month))
        if key not in tata.index or not tata.loc[key].counts or abs(tata.loc[key].units - x.actual) > 0.5:
            bad.append(f"{x.measure} {x.month}: actual")
        elif abs(100 * (x.forecast - x.actual) / x.actual - x.error_pct) > 0.01 or \
                bool(x.low <= x.actual <= x.high) != bool(x.inside_range):
            bad.append(f"{x.measure} {x.month}: error")
    check("Forecast", "Health check uses the real sales", bad,
          f"{h.actual.notna().sum()} forecast months: actual = Tata's sales, error and 'inside range' recomputed")

    tr, fa = t["forecast_track"], t["forecast_accuracy"]
    tata = w[(w.symbol == "TATA") & w.counts]
    bad = []
    for x in tr.itertuples():
        months = tata[(tata.measure == x.measure) & tata.month.between(pd.Timestamp(x.first_month),
                                                                         pd.Timestamp(x.last_month))]
        if len(months) != x.horizon_months or abs(months.units.sum() - x.actual) > 0.5 or                 abs(100 * (x.forecast - x.actual) / x.actual - x.error_pct) > 0.05:
            bad.append(f"{x.measure} {x.method} {x.horizon_months}m from {x.first_month}")
    tr = tr.assign(fy=pd.to_datetime(tr.first_month).map(fy_of), miss=tr.forecast - tr.actual)
    n = 0
    for x in fa.itertuples():
        g = tr[(tr.measure == x.measure) & (tr.method == x.method) & (tr.horizon_months == x.horizon_months)]
        g = g if x.period == "All" else g[g.fy == x.period]
        n += 1
        want = (len(g), g.error_pct.abs().mean(), g.miss.abs().mean(), np.sqrt((g.miss ** 2).mean()), g.error_pct.mean())
        got = (x.forecasts, x.mape, x.mae, x.rmse, x.bias_pct)
        if want[0] != got[0] or any(abs(a - b) > 0.01 for a, b in zip(want[1:], got[1:])):
            bad.append(f"{x.measure} {x.method} {x.horizon_months}m {x.period}")
    check("Forecast", "Accuracy tracking (MAPE, MAE, RMSE, bias)", bad,
          f"{len(tr)} replayed forecasts: actual = the sum of Tata's months; {n} accuracy rows recomputed")

    p = bt.pivot_table(index=["measure", "horizon_months"], columns="method", values="avg_error_pct")
    worse = p[p["average of three"] > p["same month last year"] + 0.05]
    text = "; ".join(f"{a} {b}m {r['average of three']:.1f}% vs {r['same month last year']:.1f}%"
                     for (a, b), r in p.iterrows())
    check("Forecast", "Accuracy against a simple rule", [],
          f"average error, our method vs 'same month last year': {text}. Worse at: "
          + (", ".join(f"{a} {b} months" for a, b in worse.index) or "none"), info=True)


# --- 7. data quality -----------------------------------------------------------------------------------------
def quality(t):
    w, docs, f = t["wholesale_monthly"], t["source_documents"], t["analysis_financials"]
    bad = [f"{x.symbol} {x.measure} {x.month:%b %Y}: {x.status} but no value" for x in
           w[w.status.isin(COUNTS) & w.units.isna()].itertuples()]
    bad += [f"{x.symbol} {x.measure} {x.month:%b %Y}: value without a source" for x in
            w[w.units.notna() & w.source.isna()].itertuples()]
    bad += [f"{x.symbol} {x.measure} {x.month:%b %Y}: disagreement without both readings" for x in
            w[w.status == "conflict"].itertuples() if str(x.readings).count("=") < 2]
    names = {Path(str(s).replace("\\", "/")).name for s in docs.source_file}
    bad += [f"financials {x.quarter} {x.business}: deck not in the document list" for x in f.itertuples()
            if Path(str(x.source_file).replace("\\", "/")).name not in names]
    check("Data quality", "Every number has a source", bad,
          "every counted month has a value and a source, every disagreement keeps both readings, every deck behind "
          "the Financials page is in the document list")

    gaps = w[~w.counts & ~w.status.isin(["not listed", "not reported"])].groupby("symbol").size()
    check("Data quality", "Gaps (months with no usable value)", [],
          ", ".join(f"{k} {v}" for k, v in gaps.items()), info=True)
    conflicts = w[w.status == "conflict"].groupby("symbol").size()
    check("Data quality", "Disagreements between documents", [],
          (", ".join(f"{k} {v}" for k, v in conflicts.items()) or "none") + " (the first published value is kept)",
          info=True)
    check("Data quality", "Documents", [], ", ".join(f"{k} {v}" for k, v in docs.status.value_counts().items()),
          info=True)


def main():
    t = load()
    for step in (sales, market, model_mix, financials, growth, forecast, quality):
        try:
            step(t)
        except Exception as e:                         # a check that cannot run is a failure, not a crash
            check(step.__name__, "check could not run", [f"{type(e).__name__}: {e}"], "")
    out = pd.DataFrame(checks).assign(checked_at=datetime.now())
    with get_engine().begin() as conn:
        out.to_sql("validation_checks", conn, schema=SCHEMA, if_exists="replace", index=False)
    for x in out.itertuples():
        print(f"  {x.status:4s}  {x.area:13s} {x.check_name}: {x.detail}")
    counts = out.status.value_counts()
    print("Validation: " + ", ".join(f"{counts.get(s, 0)} {s}" for s in ("PASS", "WARN", "FAIL", "INFO")))
    if counts.get("FAIL", 0):
        sys.exit(1)


if __name__ == "__main__":
    main()
