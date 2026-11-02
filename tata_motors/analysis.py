"""
Tata Motors module — step 5: analysis tables, computed from the tata_market schema only.

Rules for every number:
  * a month counts only when its value was read completely: status verified / single / conflict (the kept
    value) / derived; 'incomplete' (a SIAM row unreadable, value too low) and empty months are left out
  * a financial year (April-March) total is given only when all 12 months count ('complete'); otherwise
    the months it has are listed
  * market share is wholesale (dispatches to dealers) AMONG THE TRACKED MAKERS, not the whole market
    (Kia, Toyota, MG, Honda, Skoda-VW... are not in our filings: VAHAN will cover them), and only in months
    where every maker of the set has a value
  * COVID months (March 2020 - June 2021) are kept in the series but left out of the seasonality estimate

Tables written to tata_market (rebuilt each run, after load_db.py):
  analysis_fy_summary          Tata per FY and measure: total, months counted, growth vs the previous FY
  analysis_seasonality         Tata PV / CV: each calendar month vs its 12-month centred average
  analysis_market_share        monthly and FY share per peer set (PV, PV incl. Hyundai, CV)
  analysis_revenue_per_vehicle quarterly PV / CV revenue (results, else presentation) per vehicle sold
  analysis_registration_share  VAHAN (registrations by customers, EVERY maker): each company's share of its
                               category group, per month and per full financial year (all 12 months exported)
  analysis_registrations_vs_wholesale  Tata per month: registrations vs wholesale (PV: Four Wheeler; CV: Goods
                               Vehicle + Bus); wholesale - registrations ~ vehicles added to dealer stock
  analysis_dealer_stock        Tata per month: vehicles added to dealer stock over the last 3 months, against the
                               SAME 3 months of every other year (dealers always stock up before the festive season
                               and sell down in December, so only a same-season comparison is fair); COVID left out
  analysis_model_mix           Tata's domestic sales by model family (from its SIAM reports: monthly Apr 2015 - Mar 2020,
                               quarterly since; months added up into quarters), per quarter and per financial year, with
                               each family's share of its segment; 'complete' = every month / quarter of the period read;
                               'vs_total_pct' = model rows / Tata's verified total (100 = nothing unreadable)
  analysis_model_rows          the SIAM rows (category, model names, units) inside each family and quarter
  analysis_financials          per quarter and business (investor presentations, as first reported): revenue, EBITDA,
                               EBIT, PBT (bei), margins, growth on the same quarter a year earlier (same business and
                               basis), whether a later deck restated it, and the official results' revenue to compare.
                               CV has two bases after the Oct 2025 split: 'cv' (CV segment, as before) and
                               'cv_standalone' (TMCV standalone incl. the Tata Cummins joint operation)
  Growth Opportunities (the page compares any two full years from these):
  analysis_growth_players      per segment (GROWTH_SEGMENTS) and full financial year: every player's vehicles, the
                               group total and the share; 'complete' = every player has that year
  analysis_growth_supply       Tata per year: of every 100 vehicles sent to dealers, how many customers registered
                               (trucks: buses, vans and passenger carriers taken out first: VAHAN counts them elsewhere)
  analysis_growth_value        per business and year: revenue per vehicle and EBITDA margin (4 quarters, one basis)
  analysis_cost_shares         per business and quarter: each cost line as a share of revenue, and the EBITDA margin
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import common  # noqa: E402,F401  (business_agent on sys.path, .env loaded)
from db import get_engine, read_sql  # noqa: E402

SCHEMA = "tata_market"
COUNTS = ("verified", "single", "conflict", "derived")
COVID = ("2020-03-01", "2021-06-01")
# peer sets for market share: {name: (measure per symbol, first month the set is complete)}
PEER_SETS = {
    "pv_tata_maruti_mm": {"TATA": "pv_domestic", "MARUTI": "pv_domestic", "M&M": "pv_domestic"},
    "pv_incl_hyundai": {"TATA": "pv_domestic", "MARUTI": "pv_domestic", "M&M": "pv_domestic",
                        "HYUNDAI": "pv_domestic"},
    "cv_tata_al_vecv_mm": {"TATA": "cv_domestic", "ASHOKLEY": "cv_domestic", "EICHERMOT": "cv_domestic",
                           "M&M": "cv_domestic"},
    "cv_tata_al_vecv": {"TATA": "cv_domestic", "ASHOKLEY": "cv_domestic", "EICHERMOT": "cv_domestic"},
}


def fy_of(month):
    """FY label of a month: April 2025 - March 2026 = FY26."""
    m = pd.Timestamp(month)
    return f"FY{(m.year + (m.month >= 4)) % 100:02d}"


def monthly():
    w = read_sql(f"SELECT symbol, month, measure, units, status FROM {SCHEMA}.wholesale_monthly",
                 parse_dates=["month"])
    w["counts"] = w.status.isin(COUNTS) & w.units.notna()
    w["fy"] = w.month.map(fy_of)
    return w


def fy_summary(w):
    t = w[w.symbol == "TATA"]
    rows = []
    for (measure, fy), g in t.groupby(["measure", "fy"]):
        ok = g[g.counts]
        if ok.empty:
            continue
        rows.append({"measure": measure, "fy": fy, "months_counted": len(ok), "complete": len(ok) == 12,
                     "units": int(ok.units.sum()) if len(ok) == 12 else None,
                     "units_in_counted_months": int(ok.units.sum())})
    s = pd.DataFrame(rows).sort_values(["measure", "fy"])
    prev = s.groupby("measure").units.shift()
    s["growth_pct"] = np.where(s.units.notna() & prev.notna() & (prev > 0), (s.units / prev - 1) * 100, np.nan)
    return s


def seasonality(w):
    rows = []
    for measure in ("pv_domestic", "cv_domestic"):
        s = w[(w.symbol == "TATA") & (w.measure == measure)].set_index("month").sort_index()
        v = s.units.where(s.counts).astype(float)
        # centred 12-month average (2x12 moving average, the classic trend for monthly data)
        trend = v.rolling(12, center=True, min_periods=12).mean().rolling(2, min_periods=2).mean().shift(-1)
        ratio = (v / trend).rename("ratio").to_frame()
        ratio = ratio[~ratio.index.to_series().between(*COVID)].dropna()
        ratio["calendar_month"] = ratio.index.month
        g = ratio.groupby("calendar_month").ratio
        for cm, r in g:
            rows.append({"measure": measure, "calendar_month": cm, "month_name": pd.Timestamp(2000, cm, 1).strftime("%b"),
                         "index": r.mean(), "low": r.quantile(0.25), "high": r.quantile(0.75), "years": len(r)})
    out = pd.DataFrame(rows)
    out["index"] = out["index"] / out.groupby("measure")["index"].transform("mean")   # average month = 1.00
    return out


def market_share(w):
    rows = []
    for name, members in PEER_SETS.items():
        parts = []
        for symbol, measure in members.items():
            s = w[(w.symbol == symbol) & (w.measure == measure) & w.counts][["month", "units"]]
            parts.append(s.set_index("month").units.rename(symbol))
        m = pd.concat(parts, axis=1, sort=True).dropna()         # months where every member has a value
        total = m.sum(axis=1)
        for month, r in m[total > 0].iterrows():              # April 2020: nobody sold anything (no share)
            for symbol in members:
                rows.append({"peer_set": name, "period_type": "month", "period": month.strftime("%Y-%m"),
                             "symbol": symbol, "units": int(r[symbol]), "set_units": int(total[month]),
                             "share_pct": 100 * r[symbol] / total[month]})
        m["fy"] = m.index.map(fy_of)
        for fy, g in m.groupby("fy"):
            if len(g) < 12:
                continue                                       # FY share only from full years
            tot = g.drop(columns="fy").sum()
            for symbol in members:
                rows.append({"peer_set": name, "period_type": "fy", "period": fy, "symbol": symbol,
                             "units": int(tot[symbol]), "set_units": int(tot.sum()),
                             "share_pct": 100 * tot[symbol] / tot.sum()})
    return pd.DataFrame(rows)


def quarter_months(quarter):
    """FY26-Q1 -> April, May, June 2025."""
    fy, q = int(quarter[2:4]) + 2000, int(quarter[-1])
    start = pd.Timestamp(fy - 1, 4, 1) + pd.DateOffset(months=3 * (q - 1))
    return [start + pd.DateOffset(months=k) for k in range(3)]


def revenue_per_vehicle(w):
    res = read_sql(f"SELECT quarter, segment AS business, value_crore FROM {SCHEMA}.financials_results "
                   "WHERE section = 'revenue' AND segment IN ('pv', 'cv')").assign(revenue_source="results")
    pres = read_sql(f"SELECT quarter, business, value_crore FROM {SCHEMA}.financials_presentation "
                    "WHERE measure = 'revenue' AND business IN ('pv', 'cv')").assign(revenue_source="presentation")
    rev = pd.concat([res, pres]).drop_duplicates(["quarter", "business"], keep="first")   # results first
    t = w[w.symbol == "TATA"].set_index(["measure", "month"])
    rows = []
    for x in rev.itertuples():
        months = quarter_months(x.quarter)
        dom = [t.loc[(f"{x.business}_domestic", m)] if (f"{x.business}_domestic", m) in t.index else None
               for m in months]
        exp = [t.loc[(f"{x.business}_exports", m)] if (f"{x.business}_exports", m) in t.index else None
               for m in months]
        if any(d is None or not d.counts for d in dom):
            continue                                           # every month of domestic sales must count
        exports_known = all(e is not None and e.counts for e in exp)
        units = sum(int(d.units) for d in dom) + (sum(int(e.units) for e in exp) if exports_known else 0)
        rows.append({"quarter": x.quarter, "business": x.business, "revenue_crore": x.value_crore,
                     "revenue_source": x.revenue_source, "units": units,
                     "units_basis": "domestic + exports" if exports_known else "domestic only",
                     "revenue_per_vehicle_lakh": x.value_crore * 100 / units})
    return pd.DataFrame(rows).sort_values(["business", "quarter"])


def previous_year(quarter):
    """'FY26-Q2' -> 'FY25-Q2' (the same quarter a year earlier)."""
    return f"FY{int(quarter[2:4]) - 1:02d}{quarter[4:]}"


def financials():
    p = read_sql(f"SELECT quarter, business, measure, value_crore, restated_crore, source_file "
                 f"FROM {SCHEMA}.financials_presentation")
    key = ["business", "quarter"]
    v = p.pivot_table(index=key, columns="measure", values="value_crore", aggfunc="first")
    v = v.reindex(columns=["revenue", "ebitda", "ebit", "pbt_bei"]).astype(float)
    v.columns = [f"{c}_crore" for c in v.columns]
    d = v.reset_index()
    info = p.groupby(key).agg(restated=("restated_crore", lambda s: bool(s.notna().any())),
                              source_file=("source_file", "first")).reset_index()
    d = d.merge(info, on=key)
    d["ebitda_margin_pct"] = 100 * d.ebitda_crore / d.revenue_crore
    d["ebit_margin_pct"] = 100 * d.ebit_crore / d.revenue_crore
    before = d.set_index(key)
    prev = [(b, previous_year(q)) for b, q in zip(d.business, d.quarter)]
    d["revenue_yoy_pct"] = [100 * (r / before.revenue_crore.get(k) - 1) if k in before.index else np.nan
                            for r, k in zip(d.revenue_crore, prev)]
    d["ebitda_margin_change_pts"] = [m - before.ebitda_margin_pct.get(k) if k in before.index else np.nan
                                     for m, k in zip(d.ebitda_margin_pct, prev)]
    res = read_sql(f"SELECT quarter, segment AS business, value_crore AS results_revenue_crore "
                   f"FROM {SCHEMA}.financials_results WHERE section = 'revenue' AND segment IN ('pv', 'cv', 'jlr')")
    d = d.merge(res.drop_duplicates(key), on=key, how="left")
    return d.sort_values(key).reset_index(drop=True)


# Growth Opportunities: who is in each segment, counted the same way every year
SMALL_CARS = ["Hatchbacks & sedans"]
SUVS = ["Nexon & Punch (compact SUVs)", "Curvv & Sierra (mid-size SUVs)", "Safari, Harrier & large SUVs"]
SMALL_TRUCKS = ["Small cargo & pickups (up to 3.5 t)"]
MEDIUM_HEAVY = ["Light & medium trucks (3.5-12 t)", "Heavy trucks (over 12 t)"]
NON_GOODS = ["Buses & vans (Winger, Starbus)", "Passenger carriers (Magic, Venture)"]
GROWTH_SEGMENTS = {
    # ("vahan", category group) = every maker registered in India; otherwise a list of players (name, source, what):
    # source "family" = Tata's own model families (SIAM reports, sold in India); "minus" = a filing's measure less
    # others (Maruti's small cars = all its cars - utility vehicles - vans); else a company's monthly filing
    "cars": ("vahan", "Four Wheeler"),
    "small_cars": [("Tata Motors", "family", SMALL_CARS),
                   ("Maruti Suzuki", "minus", ("MARUTI", "pv_domestic", ("pv_uv_domestic", "pv_van_domestic")))],
    "suvs": [("Tata Motors", "family", SUVS), ("Maruti Suzuki", "MARUTI", "pv_uv_domestic"),
             ("Mahindra", "M&M", "pv_domestic")],                    # Mahindra's cars are nearly all SUVs
    "trucks": ("vahan", "Goods Vehicle"),
    "small_trucks": [("Tata Motors", "family", SMALL_TRUCKS), ("Mahindra", "M&M", "cv_lcv_domestic"),
                     ("Maruti Suzuki", "MARUTI", "cv_domestic"), ("Ashok Leyland", "ASHOKLEY", "cv_lcv_domestic")],
    "medium_heavy_trucks": [("Tata Motors", "family", MEDIUM_HEAVY), ("Ashok Leyland", "ASHOKLEY", "cv_mhcv_domestic"),
                            ("Volvo Eicher", "EICHERMOT", "cv_domestic")],
    "car_exports": [("Tata Motors", "TATA", "pv_exports"), ("Maruti Suzuki", "MARUTI", "exports")],
    "truck_exports": [("Tata Motors", "TATA", "cv_exports"), ("Ashok Leyland", "ASHOKLEY", "exports"),
                      ("Volvo Eicher", "EICHERMOT", "exports")],
    "electric_cars": [("Tata Motors", "TATA", "ev_total")],              # no rivals yet: the EV VAHAN files are pending
}


def full_years(w):
    """Counted wholesale per symbol x measure x financial year, full years only (all 12 months counted)."""
    g = w[w.counts].groupby(["symbol", "measure", "fy"]).agg(units=("units", "sum"), months=("month", "nunique"))
    return g[g.months == 12].units


def growth_players(w, mix, reg_share):
    cols = ["segment", "fy", "player", "units", "group_units", "share_pct", "complete"]
    full = full_years(w)
    fam = mix[(mix.period_type == "fy") & mix.complete]
    parts = []
    for seg, spec in GROWTH_SEGMENTS.items():
        if isinstance(spec, tuple):                                  # the whole market: every maker that year
            r = reg_share[(reg_share.category_group == spec[1]) & (reg_share.period_type == "fy")]
            if r.empty:
                continue
            d = pd.DataFrame({"fy": r.period, "player": r.company, "units": r.units})
            d["complete"] = True
        else:
            series = []
            for name, source, what in spec:
                if source == "family":
                    s = fam[fam.family.isin(what)].groupby("period").units.sum()
                elif source == "minus":                              # full years of all three measures only
                    symbol, total, less = what
                    have = [full.loc[(symbol, m)] for m in (total, *less) if (symbol, m) in full.index.droplevel("fy")]
                    s = (have[0] - sum(have[1:])).dropna() if len(have) == 1 + len(less) else pd.Series(dtype=float)
                elif (source, what) in full.index.droplevel("fy"):
                    s = full.loc[(source, what)]                     # indexed by financial year
                else:
                    s = pd.Series(dtype=float)
                series.append(pd.DataFrame({"fy": s.index, "player": name, "units": s.values}))
            d = pd.concat(series, ignore_index=True)
            d["complete"] = d.groupby("fy").player.transform("nunique") == len(spec)
        d["segment"] = seg
        d["group_units"] = d.groupby("fy").units.transform("sum")
        d["share_pct"] = 100 * d.units / d.group_units
        parts.append(d)
    return pd.concat(parts, ignore_index=True)[cols] if parts else pd.DataFrame(columns=cols)


def growth_supply(vs, mix, bus_registered=False):
    cols = ["segment", "fy", "registrations", "wholesale", "non_goods", "registered_per_100"]
    if vs.empty:
        return pd.DataFrame(columns=cols)
    v = vs.assign(fy=vs.month.map(fy_of))
    g = v.groupby(["segment", "fy"]).agg(registrations=("registrations", "sum"), wholesale=("wholesale", "sum"),
                                          months=("month", "nunique")).reset_index()
    g = g[g.months == 12].copy()
    ng = mix[(mix.period_type == "fy") & mix.complete & (mix.segment == "CV") & mix.family.isin(NON_GOODS)]
    ng = ng.groupby("period").units.sum()
    # trucks: Tata's figure holds buses, vans and passenger carriers; VAHAN counts them outside Goods Vehicle (unless
    # the Bus reports have been exported, when buses are on both sides)
    g["non_goods"] = [0.0 if s == "pv" or bus_registered else ng.get(fy, np.nan) for s, fy in zip(g.segment, g.fy)]
    g = g[g.non_goods.notna()]
    g["registered_per_100"] = 100 * g.registrations / (g.wholesale - g.non_goods)
    return g[cols]


def growth_value(rpv, fin):
    rows = []
    for biz in ("pv", "cv"):
        r = rpv[rpv.business == biz].assign(fy=lambda d: d.quarter.str[:4])
        for fy, g in r.groupby("fy"):
            if g.quarter.nunique() < 4:
                continue                                             # a full year only
            bases = [biz, "cv_standalone"] if biz == "cv" else [biz]
            basis = next((b for b in bases if fin[(fin.business == b) & fin.quarter.str.startswith(fy)
                                                  & fin.ebitda_crore.notna()].quarter.nunique() == 4), None)
            f = fin[(fin.business == basis) & fin.quarter.str.startswith(fy)] if basis else fin.iloc[0:0]
            rows.append({"business": biz, "fy": fy, "revenue_per_vehicle_crore": g.revenue_crore.sum() / g.units.sum(),
                         "revenue_crore": f.revenue_crore.sum() if basis else np.nan,      # the year, on the margin basis
                         "ebitda_margin_pct": 100 * f.ebitda_crore.sum() / f.revenue_crore.sum() if basis else np.nan,
                         "margin_basis": basis})
    return pd.DataFrame(rows, columns=["business", "fy", "revenue_per_vehicle_crore", "revenue_crore", "ebitda_margin_pct",
                                       "margin_basis"])


def cost_shares():
    c = read_sql(f"SELECT * FROM {SCHEMA}.financials_costs")
    out = c[["business", "quarter", "revenue_crore"]].copy()
    for k in ("materials", "employee", "other", "product_dev"):
        out[f"{k}_pct"] = -100 * c[f"{k}_crore"].fillna(0) / c.revenue_crore          # a cost, as % of revenue
    out["grant_pct"] = 100 * c.grant_crore.fillna(0) / c.revenue_crore                # income, as % of revenue
    out["fx_pct"] = 100 * c.fx_crore.fillna(0) / c.revenue_crore
    out["ebitda_margin_pct"] = 100 * c.ebitda_crore / c.revenue_crore
    return out.sort_values(["business", "quarter"]).reset_index(drop=True)


def registration_share():
    cols = ["category_group", "period_type", "period", "company", "units", "group_units", "share_pct"]
    r = read_sql(f"SELECT category_group, company, month, units FROM {SCHEMA}.registrations_monthly",
                 parse_dates=["month"])
    if r.empty:
        return pd.DataFrame(columns=cols)
    m = r.groupby(["category_group", "month", "company"], as_index=False).units.sum()
    m["group_units"] = m.groupby(["category_group", "month"]).units.transform("sum")
    m = m.assign(period_type="month", period=m.month.dt.strftime("%Y-%m"))
    r["fy"] = r.month.map(fy_of)
    full = r.groupby(["category_group", "fy"]).month.nunique()
    full = set(full[full == 12].index)                       # a year only when all 12 months were exported
    y = r.groupby(["category_group", "fy", "company"], as_index=False).units.sum()
    y = y[[k in full for k in zip(y.category_group, y.fy)]]
    y["group_units"] = y.groupby(["category_group", "fy"]).units.transform("sum")
    y = y.assign(period_type="fy", period=y.fy)
    out = pd.concat([m, y], ignore_index=True)
    out["share_pct"] = 100 * out.units / out.group_units
    return out[cols]


def registrations_vs_wholesale(w):
    cols = ["segment", "month", "registrations", "wholesale", "wholesale_minus_registrations"]
    r = read_sql(f"SELECT category_group, month, units FROM {SCHEMA}.registrations_monthly "
                 "WHERE company = 'Tata Motors'", parse_dates=["month"])
    rows = []
    for segment, groups, measure in (("pv", ["Four Wheeler"], "pv_domestic"), ("cv", ["Goods Vehicle", "Bus"], "cv_domestic")):
        g = r[r.category_group.isin(groups)]
        if g.empty:
            continue
        reg = g.groupby("month").units.sum()                 # CV: Goods Vehicle (+ Bus once exported)
        whole = w[(w.symbol == "TATA") & (w.measure == measure) & w.counts].set_index("month").units
        both = pd.concat([reg.rename("registrations"), whole.rename("wholesale")], axis=1, sort=True).dropna()
        for month, x in both.iterrows():
            rows.append({"segment": segment, "month": month.date(), "registrations": int(x.registrations),
                         "wholesale": int(x.wholesale), "wholesale_minus_registrations": int(x.wholesale - x.registrations)})
    return pd.DataFrame(rows, columns=cols)


def dealer_stock(vs, window=3, min_years=4):
    """One row per segment and month: stock added over `window` months, the usual range for those calendar months
    (25th-75th percentile of the other years), the rank among all years and a status: highest / lowest on record
    (beyond every other year), above / below usual (outside the middle half), usual."""
    cols = ["segment", "month", "net_added", "added_3m", "usual_low", "usual_median", "usual_high", "years_compared",
            "rank_highest", "status"]
    rows = []
    for segment, g in vs.groupby("segment"):
        g = g.assign(month=pd.to_datetime(g.month)).set_index("month").sort_index()
        full = g.reindex(pd.date_range(g.index.min(), g.index.max(), freq="MS"))
        net = full.wholesale_minus_registrations
        added = net.rolling(window).sum()                     # NaN when a month in the window is missing
        covid = pd.Series(False, index=added.index)
        for m in added.index:                                 # a window touching COVID months is not a normal year
            covid[m] = any(pd.Timestamp(COVID[0]) <= m - pd.DateOffset(months=k) <= pd.Timestamp(COVID[1])
                           for k in range(window))
        for m, a in added.items():
            if pd.isna(a):
                continue
            same = added[(added.index.month == m.month) & ~covid & added.notna()]
            others = same.drop(m, errors="ignore")
            row = {"segment": segment, "month": m.date(), "net_added": int(net[m]), "added_3m": int(a),
                   "years_compared": len(others), "usual_low": None, "usual_median": None, "usual_high": None,
                   "rank_highest": None, "status": "covid" if covid[m] else "too few years"}
            if len(others) >= min_years and not covid[m]:
                lo, med, hi = others.quantile([0.25, 0.5, 0.75])
                status = ("highest on record" if a > others.max() else "lowest on record" if a < others.min()
                          else "above usual" if a > hi else "below usual" if a < lo else "usual")
                row.update(usual_low=lo, usual_median=med, usual_high=hi, rank_highest=int((same > a).sum()) + 1,
                           status=status)
            rows.append(row)
    return pd.DataFrame(rows, columns=cols)


# (family, rule): first match wins; on the model names Tata prints in its SIAM report, else on the SIAM category
PV_FAMILIES = [
    ("Nexon & Punch (compact SUVs)", lambda cat, m: "NEXON" in m or "PUNCH" in m or cat == "UVC"),  # UVC: 'XON' misread
    ("Curvv & Sierra (mid-size SUVs)", lambda cat, m: "CURVV" in m or "SIERRA" in m),
    ("Safari, Harrier & large SUVs", lambda cat, m: cat in ("UV1", "UV2", "UV3")),
    ("Hatchbacks & sedans", lambda cat, m: cat in ("Micro", "Compact", "Mid-Size")),
    ("Vans (Venture)", lambda cat, m: cat == "V1"),
]
CV_FAMILIES = [
    ("Small cargo & pickups (up to 3.5 t)", lambda cat, m: cat.startswith("N1")),
    ("Light & medium trucks (3.5-12 t)", lambda cat, m: cat.startswith("N2")),
    ("Heavy trucks (over 12 t)", lambda cat, m: cat.startswith("N3")),
    ("Passenger carriers (Magic, Venture)", lambda cat, m: cat.startswith("V")),
    ("Buses & vans (Winger, Starbus)", lambda cat, m: cat.startswith("M")),
]


def model_family(segment, category, models):
    m = " ".join(str(models or "").upper().split())
    for family, rule in (PV_FAMILIES if segment == "PV" else CV_FAMILIES):
        if rule(category, m):
            return family
    return "Other"


def quarter_of_month(month):
    """'2019-05' -> 'FY20-Q1'."""
    m = pd.Period(month, "M")
    return f"FY{(m.year + (m.month >= 4)) % 100:02d}-Q{(m.month - 4) % 12 // 3 + 1}"


def siam_rows():
    """Tata's SIAM rows sold in India (this year's column), each with its model family and quarter."""
    s = read_sql(f"SELECT period_type, period, segment, category, models, units FROM {SCHEMA}.siam_model_groups "
                 "WHERE year_role = 'current' AND measure = 'domestic_sales' AND segment IN ('PV', 'CV')")
    if s.empty:
        return s
    s = s[(s.period_type == "quarter") | (s.period >= "2015-04")].copy()   # March 2015 is before the series starts
    s["family"] = [model_family(a, b, c) for a, b, c in zip(s.segment, s.category, s.models)]
    s["quarter"] = [quarter_of_month(p) if t == "month" else p for t, p in zip(s.period_type, s.period)]
    s["fy"] = s.quarter.str[:4]
    return s


def model_rows():
    """The SIAM rows inside each family and quarter (the Model Mix page opens a family into them)."""
    cols = ["segment", "family", "quarter", "category", "models", "units"]
    s = siam_rows()
    if s.empty:
        return pd.DataFrame(columns=cols)
    s["models"] = s.models.fillna("").str.strip()
    return s.groupby(cols[:-1], as_index=False).units.sum()[cols]


def model_mix(w):
    """w: monthly() wholesale, used to check each period's model rows against Tata's verified total
    ('vs_total_pct' = model rows / verified total, only when every month of the period is verified)."""
    cols = ["segment", "family", "period_type", "period", "units", "segment_units", "share_pct", "parts", "complete",
            "vs_total_pct"]
    s = siam_rows()
    if s.empty:
        return pd.DataFrame(columns=cols)
    # how many months (monthly era) or quarters a period was built from, per segment
    q_parts = s.groupby(["segment", "quarter"]).apply(
        lambda g: g.period.nunique() if (g.period_type == "month").all() else 3, include_groups=False)
    out = []
    for level, key in (("quarter", "quarter"), ("fy", "fy")):
        g = s.groupby(["segment", key, "family"], as_index=False).units.sum().rename(columns={key: "period"})
        g["segment_units"] = g.groupby(["segment", "period"]).units.transform("sum")
        if level == "quarter":
            g["parts"] = [int(q_parts[(sg, p)]) for sg, p in zip(g.segment, g.period)]
            g["complete"] = g.parts == 3
        else:                                              # months of the year that were read
            months = s.assign(m=[1 if t == "month" else 3 for t in s.period_type]).drop_duplicates(
                ["segment", "fy", "period"]).groupby(["segment", "fy"]).m.sum()
            g["parts"] = [int(months[(sg, p)]) for sg, p in zip(g.segment, g.period)]
            g["complete"] = g.parts == 12
        g["period_type"] = level
        out.append(g)
    out = pd.concat(out, ignore_index=True)
    out["share_pct"] = np.where(out.segment_units > 0, 100 * out.units / out.segment_units.where(out.segment_units > 0), 0)
    t = w[(w.symbol == "TATA") & w.measure.isin(["pv_domestic", "cv_domestic"])].copy()
    t["segment"] = t.measure.map({"pv_domestic": "PV", "cv_domestic": "CV"})
    t["quarter"] = [quarter_of_month(m.strftime("%Y-%m")) for m in t.month]
    t["fy"] = t.quarter.str[:4]
    totals = {}
    for level, key in (("quarter", "quarter"), ("fy", "fy")):
        g = t.groupby(["segment", key]).agg(units=("units", "sum"), counted=("counts", "sum"), months=("month", "count"))
        for (sg, per), x in g.iterrows():
            if x.counted == x.months:                          # every month verified (a running year: so far)
                totals[(level, sg, per)] = (x.units, x.months)
    # compared only when the model data covers the same months as the verified total
    out["vs_total_pct"] = [100 * u / totals[(lv, sg, p)][0]
                           if (lv, sg, p) in totals and totals[(lv, sg, p)][1] == parts and totals[(lv, sg, p)][0]
                           else None
                           for lv, sg, p, u, parts in zip(out.period_type, out.segment, out.period, out.segment_units,
                                                          out.parts)]
    return out[cols]


def main():
    w = monthly()
    out = {"analysis_fy_summary": fy_summary(w), "analysis_seasonality": seasonality(w),
           "analysis_market_share": market_share(w), "analysis_revenue_per_vehicle": revenue_per_vehicle(w),
           "analysis_registration_share": registration_share(),
           "analysis_registrations_vs_wholesale": registrations_vs_wholesale(w)}
    out["analysis_dealer_stock"] = dealer_stock(out["analysis_registrations_vs_wholesale"])
    out["analysis_model_mix"] = model_mix(w)
    out["analysis_model_rows"] = model_rows()
    out["analysis_financials"] = financials()
    groups = read_sql(f"SELECT DISTINCT category_group FROM {SCHEMA}.registrations_monthly").category_group
    out["analysis_growth_players"] = growth_players(w, out["analysis_model_mix"], out["analysis_registration_share"])
    out["analysis_growth_supply"] = growth_supply(out["analysis_registrations_vs_wholesale"], out["analysis_model_mix"],
                                                  bus_registered="Bus" in set(groups))
    out["analysis_growth_value"] = growth_value(out["analysis_revenue_per_vehicle"], out["analysis_financials"])
    out["analysis_cost_shares"] = cost_shares()
    with get_engine().begin() as conn:
        for name, df in out.items():
            df.to_sql(name, conn, schema=SCHEMA, if_exists="replace", index=False, method="multi", chunksize=2000)
    for name, df in out.items():
        print(f"  {SCHEMA}.{name}: {len(df):,} rows")


if __name__ == "__main__":
    main()
