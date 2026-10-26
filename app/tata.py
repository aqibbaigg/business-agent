"""
Tata Motors pages — shared data access and labels.

Everything comes from the database schema tata_market, built from stock-exchange filings by
    python tata_motors/run_tata_pipeline.py          (from business_agent)
Data is cached for 5 minutes, so a pipeline run from the command line shows up without restarting the app.
Short forms are always written out once (PV = passenger vehicles ...), as the user asked.
"""

import pandas as pd
import streamlit as st

import common as c
from db import read_sql

SCHEMA = "tata_market"
COUNTED = ("verified", "single", "conflict", "derived")
LABEL = {"pv_domestic": "Passenger vehicles (PV)", "cv_domestic": "Commercial vehicles (CV)",
         "ev_total": "Electric vehicles (EV)", "total_domestic": "All vehicles",
         "pv_exports": "PV exports", "cv_exports": "CV exports", "ev_domestic": "EV, domestic only"}
LONG = {"pv_domestic": "Passenger vehicles (PV): cars, SUVs (sport utility vehicles) and vans, sold in India",
        "cv_domestic": "Commercial vehicles (CV): trucks, buses, pickups and small cargo vehicles, sold in India",
        "ev_total": "Electric vehicles (EV): sold in India and exported; part of the passenger vehicles",
        "total_domestic": "All vehicles sold in India (PV + CV)"}
COMPANY = {"TATA": "Tata Motors", "MARUTI": "Maruti Suzuki", "M&M": "Mahindra (M&M)", "HYUNDAI": "Hyundai",
           "ASHOKLEY": "Ashok Leyland", "EICHERMOT": "VECV (Volvo Eicher)"}
STATUS = {"verified": "Verified: two or more documents agree", "single": "One document only",
          "conflict": "Documents disagree: first published value kept", "derived": "Worked out from printed totals",
          "incomplete": "Incomplete reading: too low, not used", "missing": "Missing: scanned file or no release",
          "not reported": "Not printed by the company", "not listed": "Company not listed yet"}
STATUS_COLOR = {"verified": c.GOOD, "single": c.BLUE, "derived": c.AQUA, "conflict": c.WARNING,
                "incomplete": c.ORANGE, "missing": c.CRITICAL, "not reported": c.MUTED, "not listed": c.GRID}
WHOLESALE_NOTE = ("Wholesale = vehicles sent from the factory to dealers (what companies report each month), "
                  "not registrations by customers.")


@st.cache_data(ttl=300, show_spinner=False)
def sql(query, params=None):
    return read_sql(query, params=params)


def ready():
    """True when the Tata pipeline has run up to the forecasts."""
    n = sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
            "AND table_name IN ('wholesale_monthly', 'analysis_fy_summary', 'forecast_monthly')", {"s": SCHEMA})
    return int(n.n.iloc[0]) == 3


def require():
    if not ready():
        st.info("**The Tata Motors data has not been built yet.** From the `business_agent` folder run "
                "`python tata_motors/run_tata_pipeline.py` (about 4 minutes), then reload this page.",
                icon=":material/info:")
        st.stop()


def monthly(symbol="TATA", measures=None):
    q = (f"SELECT symbol, month, measure, units, status, source, readings FROM {SCHEMA}.wholesale_monthly "
         "WHERE symbol = :s" + (" AND measure = ANY(:m)" if measures else "") + " ORDER BY month")
    d = sql(q, {"s": symbol, "m": list(measures)} if measures else {"s": symbol})
    d["month"] = pd.to_datetime(d.month)
    d["counted"] = d.status.isin(COUNTED) & d.units.notna()
    return d


def fy_range(fy):
    """'FY26' -> 'Apr 2025 – Mar 2026'."""
    y = 2000 + int(fy[2:4])
    return f"Apr {y - 1} – Mar {y}"


def quarter_start(p):
    """'FY27-Q2' -> Timestamp('2026-07-01') (FY = April to March)."""
    return pd.Timestamp(int(p[2:4]) + 1999, 4, 1) + pd.DateOffset(months=3 * (int(p[-1]) - 1))


def quarter_text(p):
    """'FY27-Q2' -> 'Jul–Sep 2026'."""
    start = quarter_start(p)
    return f"{start:%b}–{start + pd.DateOffset(months=2):%b %Y}"


def pct(x, signed=True):
    if x is None or pd.isna(x):
        return "—"
    return f"{x:+.1f}%" if signed else f"{x:.1f}%"


def ordinal(n):
    """1 -> '1st', 2 -> '2nd', 11 -> '11th', 23 -> '23rd'."""
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def show(fig, key=None):
    """common.show without the morph animation: with layout.transition set, Plotly leaves the plot's clip
    rectangle ~22 px short of the axis, cutting the last bar of a 12-month chart (measured in Edge). The shared
    style keeps it for the other pages."""
    fig.layout.transition = None
    return c.show(fig, key=key)


def last_load():
    d = sql(f"SELECT MAX(loaded_at) AS t FROM {SCHEMA}.load_runs")
    return pd.Timestamp(d.t.iloc[0])
