"""
Tata Motors pages — shared data access and labels.

Everything comes from the database schema tata_market, built from stock-exchange filings by
    python tata_motors/run_tata_pipeline.py          (from business_agent)
Data is cached for 5 minutes, so a pipeline run from the command line shows up without restarting the app.
Short forms are always written out once (PV = passenger vehicles ...), as the user asked.
"""

import os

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
          "conflict": "Documents disagree: the value that adds up (else the first published) is kept", "derived": "Worked out from printed totals",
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


def show(fig, key=None, **kwargs):
    """common.show without the morph animation: with layout.transition set, Plotly leaves the plot's clip
    rectangle ~22 px short of the axis, cutting the last bar of a 12-month chart (measured in Edge). The shared
    style keeps it for the other pages."""
    fig.layout.transition = None
    return c.show(fig, key=key, **kwargs)


def last_load():
    d = sql(f"SELECT MAX(loaded_at) AS t FROM {SCHEMA}.load_runs")
    return pd.Timestamp(d.t.iloc[0])


# --- drill-down: click a bar or point to open the level below it ------------------------------------------------
def drill_path(name):
    """The values clicked so far in one drill-down chart (kept while the browser tab is open)."""
    return list(st.session_state.get(f"drill_{name}", []))


def drill_to(name, path):
    """Go to a level. Every step gives the chart a new key, so a chart never comes back with an old click."""
    st.session_state[f"drill_{name}"] = list(path)
    st.session_state[f"drill_{name}_n"] = st.session_state.get(f"drill_{name}_n", 0) + 1
    st.rerun()


def drill_chart(fig, name, key):
    """Draw a clickable chart. Returns the clicked point's customdata (a list), or None when nothing was clicked."""
    n = st.session_state.get(f"drill_{name}_n", 0)
    event = show(fig, key=f"{key}_{n}", on_select="rerun", selection_mode="points")
    points = event.selection.points if event and event.selection else []
    if not points:
        return None
    data = points[0].get("customdata")
    return list(data) if isinstance(data, (list, tuple)) else [data]


def breadcrumb(name, labels, paths=None):
    """'All years › FY26 › Mar 2026': each earlier level is a link back to it (shown from the second level on).
    paths[i] = where label i leads; by default the first i clicked values (one value per level). A level built from
    two values (a year AND a series) must pass its paths, or its link would keep half of them."""
    if len(labels) < 2:
        return
    path, n = drill_path(name), st.session_state.get(f"drill_{name}_n", 0)
    paths = paths or [path[:i] for i in range(len(labels))]
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        for i, label in enumerate(labels[:-1]):
            if st.button(label, key=f"crumb_{name}_{i}_{n}", type="tertiary",
                         icon=":material/arrow_back:" if i == len(labels) - 2 else None):
                drill_to(name, paths[i])
            st.markdown("›", width="content")
        st.markdown(f"**{labels[-1]}**", width="content")


def fy_of(month):
    """Timestamp -> 'FY27' (April to March)."""
    return f"FY{(month.year + (month.month >= 4)) % 100:02d}"


def secrets_to_env(secrets=None):
    """On Streamlit Community Cloud the database settings (PGHOST, PGPASSWORD, ...) are in the app's Secrets box:
    copy them to the environment, where db.py looks. On your PC there are no secrets and .env is used instead."""
    try:
        items = dict((secrets if secrets is not None else st.secrets).items())
    except Exception:                                    # no secrets file: running locally
        return []
    copied = [k for k, v in items.items() if k.startswith("PG") and isinstance(v, (str, int))]
    for k in copied:
        os.environ[k] = str(items[k])
    return copied
