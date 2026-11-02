"""
Business Agent app — shared helpers.

  * data access: warehouse / analytics tables and report files, cached until a
    job (load, pipeline run) finishes
  * chart styling: one look for every chart (dataviz reference palette, light mode)
  * background jobs: readiness check, warehouse load, pipeline run and health
    check run as separate processes, so a long run survives page changes and
    its progress can be followed live
"""

import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]          # business_agent/
sys.path.insert(0, str(ROOT))
from db import WAREHOUSE_SCHEMA, read_sql, read_table, table_exists  # noqa: E402
from settings import SETTINGS  # noqa: E402

W = WAREHOUSE_SCHEMA
REPORTS = ROOT / "reports"
MAPPINGS = ROOT / "config" / "mappings"
UPLOADS = ROOT / "data" / "uploads"
JOBS = REPORTS / "ui_jobs"
JOB_FILE = JOBS / "current_job.json"
LOADED = REPORTS / "loaded_dataset.json"
RUN_JOB = Path(__file__).with_name("run_job.py")
BUILT_IN_MAPPINGS = {"complete_journey", "uci_online_retail", "superstore", "broken_example"}

# ---------------------------------------------------------------------
# Palette: dataviz reference palette, light mode (validated: categorical slots 1-3 pass every check;
# slot 3 is under 3:1 contrast, so charts using it also show labels or a table)
# ---------------------------------------------------------------------
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK2, MUTED = "#0b0b0b", "#52514e", "#898781"
GRID, AXIS, SURFACE = "#e1e0d9", "#c3c2b7", "#fcfcfb"
GOOD, WARNING, CRITICAL = "#0ca30c", "#fab219", "#d03b3b"     # status: always shown with a text label
RISK_COLORS = {"High": CRITICAL, "Medium": WARNING, "Low": GOOD}
FONT = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif"
HEADING_FONT = "'Plus Jakarta Sans', Inter, system-ui, sans-serif"
STATIC = Path(__file__).with_name("static")

MODULE_NAMES = {
    "demand_forecast": "Demand forecast",
    "churn_prediction": "Churn prediction",
    "segmentation": "Customer segments",
    "customer_lifetime_value": "Customer lifetime value",
    "profit_intelligence": "Profit & discount views",
    "price_elasticity": "Price sensitivity",
    "discount_optimization": "Discount recommendations",
    "margin_leakage": "Margin leakage",
    "powerbi_export": "Power BI export",
}
STATUS_BADGE = {"READY": ":green-badge[:material/check_circle: READY]",
                "LIMITED": ":orange-badge[:material/warning: LIMITED]",
                "BLOCKED": ":red-badge[:material/block: BLOCKED]"}


# ---------------------------------------------------------------------
# Data access
# ---------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def table(name):
    """A warehouse or analytics table, or None if the pipeline did not build it."""
    return read_table(name) if table_exists(name) else None


@st.cache_data(show_spinner=False)
def query(sql, params=None):
    return read_sql(sql, params=params)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def loaded_dataset():
    return read_json(LOADED)


def module_status(module):
    """(status, reasons) for the loaded dataset; READY when the warehouse came from the old build."""
    ld = loaded_dataset()
    if not ld:
        return "READY", []
    v = ld.get("modules", {}).get(module, "READY")
    status, reasons = (v, []) if isinstance(v, str) else (v["status"], v.get("reasons", []))
    if status != "READY" and not reasons:      # older load report: take the reasons from the readiness check
        rep = read_json(REPORTS / "readiness" / f"{Path(ld.get('mapping', '')).stem}.json") or {}
        reasons = (rep.get("modules", {}).get(module) or {}).get("reasons", [])
    return status, reasons


def mapping_of_loaded():
    ld = loaded_dataset()
    if not ld:
        return None
    try:
        return tomllib.loads((ROOT / ld["mapping"]).read_text(encoding="utf-8"))
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return None


def currency():
    m = mapping_of_loaded()
    return (m or {}).get("source", {}).get("currency", "$")


@st.cache_data(show_spinner=False)
def warehouse_summary():
    return read_sql(f"""SELECT
        (SELECT COUNT(*) FROM {W}.dim_customer) AS customers,
        (SELECT COUNT(*) FROM {W}.fact_sales) AS transactions,
        (SELECT COUNT(*) FROM {W}.fact_sales_items) AS lines,
        (SELECT SUM(total_net_amount) FROM {W}.fact_sales) AS revenue,
        (SELECT COUNT(*) FROM {W}.dim_product) AS products,
        (SELECT COUNT(*) FROM {W}.dim_location) AS stores,
        (SELECT MIN(transaction_date) FROM {W}.fact_sales) AS date_from,
        (SELECT MAX(transaction_date) FROM {W}.fact_sales) AS date_to""").iloc[0]


def scoring_cutoff():
    """Training cutoff: the churn model learned from behaviour up to this day and whether each customer
    then bought again in the following label window (which ends on the last day of data)."""
    s = warehouse_summary()
    return pd.Timestamp(s.date_to) - pd.Timedelta(days=SETTINGS["customer_scoring"]["label_window_days"])


def scoring_date():
    """Customers are scored on their behaviour up to the last day of data: the risk score is the chance
    of no purchase in the label window AFTER this day."""
    return pd.Timestamp(warehouse_summary().date_to).normalize()


@st.cache_data(show_spinner=False)
def weekly_sales():
    """Net sales, shopping trips and shoppers per week (Monday start)."""
    wk = read_sql(f"""SELECT date_trunc('week', transaction_date)::date AS week,
        COUNT(DISTINCT transaction_date::date) AS days, SUM(total_net_amount) AS revenue,
        COUNT(*) AS trips, COUNT(DISTINCT customer_id) AS shoppers
        FROM {W}.fact_sales GROUP BY 1 ORDER BY 1""")
    if len(wk) > 2:      # a first or last week cut short by the data period would look like a collapse
        wk = wk.iloc[(1 if wk.days.iloc[0] < 7 else 0):(len(wk) - 1 if wk.days.iloc[-1] < 7 else len(wk))]
    wk["week"] = pd.to_datetime(wk.week)
    return wk.reset_index(drop=True)


def load_module(rel_path, name):
    """Import a pipeline script as a module (its main() is not run)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------

def fmt_money(x, cur=None, short=True):
    cur = currency() if cur is None else cur
    if x is None or pd.isna(x):
        return "—"
    x = float(x)
    sign, x = ("−" if x < 0 else ""), abs(x)
    if short and x >= 1e6:
        return f"{sign}{cur}{x / 1e6:,.2f}M"
    if short and x >= 1e4:
        return f"{sign}{cur}{x / 1e3:,.1f}K"
    return f"{sign}{cur}{x:,.2f}" if x < 100 else f"{sign}{cur}{x:,.0f}"


def fmt_compact(x):
    """Short form for tiles: 1.44M, 140.9K, 68,057."""
    if x is None or pd.isna(x):
        return "—"
    x = float(x)
    if abs(x) >= 1e6:
        return f"{x / 1e6:,.2f}M"
    if abs(x) >= 1e5:
        return f"{x / 1e3:,.1f}K"
    return f"{x:,.0f}"


def fmt_int(x):
    return "—" if x is None or pd.isna(x) else f"{round(float(x)):,}"     # round, never cut off: 833.6 -> 834


def friendly_date(d):
    return pd.Timestamp(d).strftime("%d %b %Y")


# ---------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------

def style(fig, height=340, title=None, legend=False, y_title=None, x_title=None):
    layout = dict(
        height=height, template="plotly_white", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT, size=13, color=INK2),
        margin=dict(l=8, r=16, t=(88 if legend else 52) if title else (40 if legend else 16), b=18),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title_text=""),
        hoverlabel=dict(bgcolor="white", font=dict(color=INK, family=FONT, size=13), bordercolor=AXIS),
        hoverdistance=24,                                   # the pointer only has to be near a mark
        transition=dict(duration=550, easing="cubic-in-out"),   # charts morph when their data changes
        barcornerradius=4, bargap=0.35,
    )
    if title:
        layout["title"] = dict(text=title, x=0, xanchor="left", y=0.985, yref="container", yanchor="top",
                               font=dict(size=15, color=INK, family=HEADING_FONT))
    fig.update_layout(**layout)
    fig.update_xaxes(showgrid=False, linecolor=AXIS, tickfont_color=MUTED, zeroline=False,
                     title_text=x_title, title_font_color=INK2)
    fig.update_yaxes(gridcolor=GRID, linecolor=AXIS, tickfont_color=MUTED, zeroline=False,
                     title_text=y_title, title_font_color=INK2)
    return fig


def label_room(fig, values, axis="x", pad=0.3):
    """Widen a bar axis so the value labels drawn outside the bars are not cut off."""
    vals = [float(v) for v in values if v is not None and not pd.isna(v)]
    if vals:
        lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
        span = (hi - lo) or 1.0
        rng = [lo - (pad * span if lo < 0 else 0), hi + (pad * span if hi > 0 else 0)]
        (fig.update_xaxes if axis == "x" else fig.update_yaxes)(range=rng)
    return fig


def esc(text):
    """Escape $ for markdown: two dollar signs in one line would otherwise be read as a math formula."""
    return str(text).replace("$", "\\$")


def chart_motion(fig):
    """How a chart enters (see style.css): bars grow from their baseline, lines draw from the left,
    dots fade in; anything else fades."""
    kinds = {t.type for t in fig.data}
    if kinds == {"bar"}:
        horizontal = all(t.orientation == "h" for t in fig.data)
        vals = []
        for t in fig.data:
            seq = t.x if horizontal else t.y                 # a tuple or a numpy array
            vals += [float(v) for v in ([] if seq is None else seq) if v is not None and not pd.isna(v)]
        if vals and min(vals) >= 0:
            return "barsh" if horizontal else "barsv"
        if vals and max(vals) <= 0 and horizontal:
            return "barsn"                                   # all bars point left from zero
        return "fade"
    if kinds == {"scatter"}:
        return "lines" if any("lines" in (t.mode or "lines") for t in fig.data) else "dots"
    return "fade"


def show(fig, key=None, **kwargs):
    """Draw a chart. Its key becomes a CSS class (st-key-chart_<motion>_<key>) that the entrance animation
    uses; a stable key also lets the chart morph instead of reloading when its data changes."""
    if key is None:
        title = fig.layout.title.text if fig.layout.title and fig.layout.title.text else ""
        key = re.sub(r"\W+", "_", title.lower()).strip("_")[:48]
        if not key:
            st.session_state["_ba_chart_seq"] = key = st.session_state.get("_ba_chart_seq", 0) + 1
    return st.plotly_chart(fig, theme=None, width="stretch", config={"displayModeBar": False},
                           key=f"chart_{chart_motion(fig)}_{key}", **kwargs)


def not_available(module, what):
    """Explain why a result is missing instead of showing an empty page."""
    status, reasons = module_status(module)
    if status == "BLOCKED":
        st.warning(f"**{what} is not available for this dataset.** The data does not support it:\n\n"
                   + "\n".join(f"- {r}" for r in reasons), icon=":material/block:")
    else:
        st.info(f"**{what} has not been calculated yet.** Go to **Data & Run** and run the models.",
                icon=":material/info:")


def limited_note(module, skip=()):
    """One-line note when a model runs without some inputs (reasons starting with `skip` are shown elsewhere)."""
    status, reasons = module_status(module)
    reasons = [r for r in reasons if not r.startswith(tuple(skip))]
    if status == "LIMITED" and reasons:
        st.caption(":material/warning: **Limited for this dataset:** " + " · ".join(reasons))


# ---------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------

def _pid_alive(pid):
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259                                          # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def start_job(kind, label, script_args, cwd, **extra):
    """Run a pipeline script in its own process; output goes to a log file the app follows."""
    JOBS.mkdir(parents=True, exist_ok=True)
    log = JOBS / f"{kind}_{datetime.now():%Y%m%d_%H%M%S}.log"
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    proc = subprocess.Popen([sys.executable, str(RUN_JOB), str(log), str(cwd), sys.executable, *script_args],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=flags, close_fds=True)
    job = {"kind": kind, "label": label, "log": str(log), "pid": proc.pid,
           "started": time.time(), "handled": False, **extra}
    JOB_FILE.write_text(json.dumps(job, indent=2), encoding="utf-8")
    return job


def job_state():
    """The current / last job with its state: running, succeeded, failed or stopped."""
    job = read_json(JOB_FILE)
    if not job:
        return None
    try:
        text = Path(job["log"]).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    job["text"] = text
    marker = text.rfind("__EXIT__")
    if marker >= 0:
        code = int(text[marker:].split()[1])
        job["exit_code"] = code
        job["state"] = "succeeded" if code == 0 else "failed"
    elif _pid_alive(job["pid"]):
        job["state"] = "running"
    else:
        job["state"] = "stopped"
    job["elapsed"] = time.time() - job["started"]
    return job


def busy():
    j = job_state()
    return bool(j and j["state"] == "running")


def mark_handled():
    """After a job ends: forget cached data once, so every page shows the new results."""
    job = read_json(JOB_FILE)
    if job and not job.get("handled"):
        job["handled"] = True
        JOB_FILE.write_text(json.dumps(job, indent=2), encoding="utf-8")
        st.cache_data.clear()
        return True
    return False


def sync_job():
    j = job_state()
    if j and j["state"] != "running" and not j.get("handled"):
        mark_handled()


@st.cache_data(show_spinner=False)
def pipeline_steps():
    return [f"{folder}/{script}" for folder, script, *_ in load_module("run_full_pipeline.py", "pipeline").STEPS]


def job_progress(job):
    """(fraction done, current step text) parsed from the job's log."""
    lines = job["text"].splitlines()
    if job["kind"] == "pipeline":
        total = len(pipeline_steps())
        done = [l for l in lines if l.startswith(("Running ", "SKIPPED "))]
        current = done[-1] if done else "Starting"
        finished = len(done) - (1 if job["state"] == "running" and done else 0)
        return min(finished / total, 1.0), current
    if job["kind"] == "load":
        steps = [l for l in lines if l.startswith("Step ")]
        return (len(steps) - 1) / 5 if steps else 0.0, steps[-1] if steps else "Starting"
    return None, None


def fmt_elapsed(sec):
    m, s = divmod(int(sec), 60)
    return f"{m} min {s:02d} s" if m else f"{s} s"


# ---------------------------------------------------------------------
# background task panel
# ---------------------------------------------------------------------

@st.fragment(run_every="2s")
def live_job():
    job = job_state()
    if not job or job["state"] != "running":
        mark_handled()
        st.rerun(scope="app")
    with st.container(border=True):
        st.markdown(f"**:material/hourglass_top: {job['label']}** · running for {fmt_elapsed(job['elapsed'])}")
        frac, step = job_progress(job)
        if frac is not None:
            st.progress(frac, text=step)
        else:
            st.caption("Working… a large file can take a minute or two.")
        st.code("\n".join(job["text"].splitlines()[-12:]) or "starting…", language=None)
        st.caption("You can switch pages; the task keeps running in the background.")


def finished_job(job):
    took = fmt_elapsed(Path(job["log"]).stat().st_mtime - job["started"]) if Path(job["log"]).exists() else ""
    if job["kind"] == "readiness" and job["state"] in ("succeeded", "failed"):
        st.info(f"**Check finished** ({took}). The result is shown in step 2.", icon=":material/fact_check:")
    elif job["kind"] == "health" and "=== Summary" in job["text"]:   # exit code 1 = it found problems
        st.info(f"**Health check finished** ({took}). Results below.", icon=":material/fact_check:")
    elif job["state"] == "succeeded":
        st.success(f"**Finished:** {job['label']} ({took}).", icon=":material/check_circle:")
    elif job["state"] == "failed":
        st.error(f"**Failed:** {job['label']}. The log below shows why.", icon=":material/error:")
    else:
        st.warning(f"**Stopped:** {job['label']} ended without finishing (the app or computer may have "
                   f"been closed). Start it again.", icon=":material/warning:")
    with st.expander("Show the full log", expanded=job["state"] in ("failed", "stopped")):
        st.code("\n".join(job["text"].splitlines()[-300:]), language=None)


def job_panel(finished_kinds=None):
    """A running task shows on every page that calls this; a finished one only where it belongs."""
    job = job_state()
    if job and job["state"] == "running":
        live_job()
    elif job and (finished_kinds is None or job["kind"] in finished_kinds):
        finished_job(job)


# ---------------------------------------------------------------------
# Look and feel: page banners, section titles, cards, sidebar, footer
# ---------------------------------------------------------------------

ICONS = {   # our names -> Material Symbols Rounded glyphs (the icon font Streamlit already loads)
    "dashboard": "dashboard", "upload": "upload_file", "trending": "trending_up", "trending_down": "trending_down",
    "users": "groups", "dollar": "payments", "shield": "verified", "database": "database", "search": "search",
    "layers": "layers", "sliders": "tune", "activity": "monitoring", "target": "insights", "pie": "pie_chart",
    "tag": "sell", "calendar": "calendar_month", "cpu": "memory", "list": "list_alt", "person": "person_search",
    "table": "table_chart", "bar": "bar_chart", "price": "price_change", "stats": "query_stats",
    "spark": "auto_awesome", "health": "health_and_safety", "play": "play_circle", "check": "task_alt",
}

# Per-page jewel-tone themes: banner gradient stops, accent (text, buttons), accent2 (gradient partner, icon
# fills), deep (button gradient end), soft (tint behind accent text). Checked (contrast.py in the build notes):
# white banner text >= 6.0:1 on every stop, >= 4.6:1 on the glass chips and where the coloured glow passes
# behind it; accent text >= 5.0:1 on white and >= 4.5:1 on its soft tint; white on accent / deep >= 5.0:1
# (buttons); white icons on accent2 >= 5.1:1.
THEMES = {
    "overview":  {"stops": ("#0c1446", "#2b2a8f", "#4c2aa0", "#1b4fc4"), "accent": "#4338ca", "accent2": "#7c3aed",
                  "deep": "#312e81", "soft": "#eef0fe"},
    "data":      {"stops": ("#0b1a4a", "#1e3a8a", "#0f5b8f", "#2b3596"), "accent": "#1d4ed8", "accent2": "#0369a1",
                  "deep": "#1e3a8a", "soft": "#eaf1fe"},
    "forecast":  {"stops": ("#0a2a66", "#1747b5", "#0b5f9e", "#0e6577"), "accent": "#1d4ed8", "accent2": "#0e7490",
                  "deep": "#1e3a8a", "soft": "#e8f2fd"},
    "customers": {"stops": ("#2a1468", "#5b21b6", "#7e22ce", "#9d1a7f"), "accent": "#6d28d9", "accent2": "#a21caf",
                  "deep": "#4c1d95", "soft": "#f3eefe"},
    "profit":    {"stops": ("#053b2e", "#065c45", "#08655a", "#0d5868"), "accent": "#047857", "accent2": "#0f766e",
                  "deep": "#064e3b", "soft": "#e5f6ef"},
    "quality":   {"stops": ("#5c1d08", "#8f2f10", "#933d0a", "#922727"), "accent": "#b45309", "accent2": "#c2410c",
                  "deep": "#7c2d12", "soft": "#fdf1e3"},
    "health":    {"stops": ("#032f36", "#064e57", "#0b5560", "#14476b"), "accent": "#0f766e", "accent2": "#0e7490",
                  "deep": "#115e59", "soft": "#e2f5f3"},
}


def _rgb(hex_color):
    """'#4338ca' -> '67 56 202' (for rgb(var(--x) / alpha) in CSS)."""
    h = hex_color.lstrip("#")
    return " ".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


def _theme_vars(t):
    return (f"--accent: {t['accent']}; --accent-2: {t['accent2']}; --accent-deep: {t['deep']}; "
            f"--accent-soft: {t['soft']}; --accent-rgb: {_rgb(t['accent'])}; --accent2-rgb: {_rgb(t['accent2'])}; "
            + "; ".join(f"--h{i}: {s}" for i, s in enumerate(t["stops"], 1)))


def glyph(name):
    """An icon from the Material Symbols font (inline SVG would be stripped by st.html's sanitizer)."""
    return f'<span class="ba-ms" aria-hidden="true">{ICONS.get(name, name)}</span>'


def inject_css():
    # cards take the colours of the theme named in their card_head (see card_head)
    cards = "\n".join(
        f'[class*="st-key-card"]:has(.ba-card-head[data-theme="{k}"]) {{ --card-accent: {t["accent"]}; '
        f'--card-accent-2: {t["accent2"]}; --card-rgb: {_rgb(t["accent"])}; --card-soft: {t["soft"]}; }}'
        for k, t in THEMES.items())
    st.html(f"<style>{Path(__file__).with_name('style.css').read_text(encoding='utf-8')}\n{cards}</style>")


def inject_fx():
    """The interface motion script (app/fx.js: rolling numbers, scroll reveal, spotlight, ripple). It runs once
    per browser tab; its container is hidden."""
    with st.container(key="ba_fx"):
        st.html(f"<script>{Path(__file__).with_name('fx.js').read_text(encoding='utf-8')}</script>",
                unsafe_allow_javascript=True)


def page_header(theme, title, subtitle, icon, eyebrow=None, chips=(), ticker=None, ticker_label="Answers"):
    """Coloured banner at the top of a page; also sets the page's theme colours.
    subtitle may contain simple HTML (<b>); title, eyebrow, chips and ticker lines are escaped.
    ticker: lines that take turns in a small rotating strip under the subtitle."""
    t = THEMES[theme]
    eyebrow_html = f'<div class="ba-hero-eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else ""
    chip_html = "".join(f'<span class="ba-chip">{html.escape(str(x))}</span>' for x in chips if x)
    ticker_html, ticker_css = "", ""
    if ticker:
        n = len(ticker)
        lines = "".join(f"<span>{html.escape(x)}</span>" for x in ticker)
        lines += f'<span aria-hidden="true">{html.escape(ticker[0])}</span>'      # seamless loop
        step_pct, move = 100 / n, 4                                             # each line holds, then slides up
        frames = [f"0% {{ transform: translateY(0); }}"]
        for i in range(1, n + 1):
            frames.append(f"{i * step_pct - move:.2f}% {{ transform: translateY(-{(i - 1) * 1.5}em); }}")
            frames.append(f"{i * step_pct:.2f}% {{ transform: translateY(-{i * 1.5}em); }}")
        ticker_css = f"@keyframes ba-ticker-{n} {{ {' '.join(frames)} }}"
        ticker_html = (f'<div class="ba-ticker"><span class="ba-ticker-label">{html.escape(ticker_label)}</span>'
                       f'<span class="ba-ticker-win"><span class="ba-ticker-list" style="animation-name: ba-ticker-{n}; '
                       f'animation-duration: {n * 3.4:.1f}s">{lines}</span></span></div>')
    # html:root outranks the defaults in style.css, which load later in the page
    st.html(f"""<style>html:root {{ {_theme_vars(t)}; }} {ticker_css}</style>
<div class="ba-hero">
  <div class="ba-hero-fx" aria-hidden="true">
    <span class="ba-orb ba-orb-a"></span><span class="ba-orb ba-orb-b"></span><span class="ba-orb ba-orb-c"></span>
    <span class="ba-hero-dots"></span><span class="ba-hero-shine"></span>
  </div>
  <div class="ba-watermark">{glyph(icon)}</div>
  <div class="ba-hero-row">
    <div class="ba-hero-icon">{glyph(icon)}</div>
    <div>{eyebrow_html}<div class="ba-hero-title" role="heading" aria-level="1">{html.escape(title)}</div></div>
  </div>
  <div class="ba-hero-sub">{subtitle}</div>
  {ticker_html}
  {f'<div class="ba-chips">{chip_html}</div>' if chip_html else ''}
</div>""")


def section(title, subtitle=None, icon="layers"):
    sub = f'<div class="ba-section-sub">{subtitle}</div>' if subtitle else ""
    st.html(f'<div class="ba-section"><div class="ba-section-icon">{glyph(icon)}</div><div>'
            f'<div class="ba-section-title" role="heading" aria-level="2">{html.escape(title)}</div>{sub}</div></div>')


def step(number, title, subtitle=None, state=None):
    """A numbered step title. state: "done" (green tick), "current" (the next thing to do) or None."""
    sub = f'<div class="ba-section-sub">{subtitle}</div>' if subtitle else ""
    badge = {"done": '<span class="ba-step-badge ba-badge-done">Done</span>',
             "current": '<span class="ba-step-badge ba-badge-next">Next</span>'}.get(state, "")
    mark = glyph("done") if state == "done" else str(number)
    st.html(f'<div class="ba-section ba-step{f" ba-step-{state}" if state else ""}"><div class="ba-step-num">{mark}</div>'
            f'<div><div class="ba-section-title" role="heading" aria-level="2">{html.escape(title)}{badge}</div>'
            f'{sub}</div></div>')


def card_head(title, icon, theme):
    """Title row of a card; the card (st.container(key="card_...")) takes this theme's colours."""
    st.html(f'<div class="ba-card-head" data-theme="{theme}"><div class="ba-card-chip">{glyph(icon)}</div>'
            f'<div class="ba-card-title">{html.escape(title)}</div></div>')


def ring(fraction, big, small, color, track):
    """A round meter (HTML) that fills up when it scrolls into view. Colour carries state; the text says it."""
    p = max(0.0, min(1.0, float(fraction))) * 100
    return (f'<div class="ba-ring" style="--p: {p:.1f}; --ring: {color}; --ring-track: {track}" role="img" '
            f'aria-label="{html.escape(big)} {html.escape(small)}"><div><div class="ba-ring-big">{html.escape(big)}'
            f'</div><div class="ba-ring-small">{html.escape(small)}</div></div></div>')


def status_bar(parts):
    """One bar split into coloured parts, with a labelled legend: parts = [(label, count, colour), ...]."""
    parts = [(lbl, n, col) for lbl, n, col in parts if n]
    bar = "".join(f'<span style="flex: {n}; background: {col}" title="{html.escape(lbl)}: {n}"></span>'
                  for lbl, n, col in parts)
    legend = "".join(f'<span><i style="background: {col}"></i><b>{n}</b> {html.escape(lbl)}</span>'
                     for lbl, n, col in parts)
    return f'<div class="ba-segbar">{bar}</div><div class="ba-seg-legend">{legend}</div>'


def sidebar_card(name, meta, job, label="Loaded dataset", status=None):
    """The card at the bottom of the sidebar. status = (text, ok) replaces the job line (the Tata app has no jobs)."""
    dot = '<span class="ba-dot{live}" style="background:{c}; color:{c}"></span>'
    if status:
        status = dot.format(live="", c=GOOD if status[1] else CRITICAL) + html.escape(status[0])
    elif job and job["state"] == "running":
        status = (dot.format(live=" ba-dot-live", c=WARNING) + f'{html.escape(job["label"])} · '
                  f'{fmt_elapsed(job["elapsed"])}')
    elif job and job["state"] == "failed":
        status = dot.format(live="", c=CRITICAL) + f'Last task failed: {html.escape(job["label"])}'
    else:
        status = dot.format(live="", c=GOOD) + "Up to date"
    st.html(f'<div class="ba-side-card"><div class="ba-side-label">{html.escape(label)}</div>'
            f'<div class="ba-side-value">{html.escape(name)}</div><div class="ba-side-meta">{html.escape(meta)}</div>'
            f'<div class="ba-side-status">{status}</div></div>')


def footer(name="Business Agent", about="demand, customers and profit in one place",
           note="Every figure is re-validated against the raw data after each run"):
    st.html(f'<div class="ba-footer"><span><b>{html.escape(name)}</b> · v1.0 · {html.escape(about)}</span>'
            f'<span>{html.escape(note)}</span></div>')
