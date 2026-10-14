import re
from datetime import datetime

import pandas as pd
import streamlit as st

import common as c

vr = c.read_json(c.REPORTS / "validation_report.json")
c.page_header(
    "quality", "Data Quality",
    "Proof that the numbers add up: every result is checked against the raw data after each run.",
    icon="shield", eyebrow="Validation · health · readiness",
    chips=[f"Last validation: {vr['overall_status']}" if vr else None,
           f"{vr['summary']['passed']} of {vr['summary']['checks']} checks passed" if vr else None,
           f"{pd.Timestamp(vr['generated_at']):%d %b %Y, %H:%M}" if vr else None])

c.job_panel(finished_kinds=("health",))

# --- final validation ----------------------------------------------------------
c.section("Final validation", "Re-run automatically after every model run", icon="check")
if not vr:
    st.info("No validation report yet. Run the models on **Data & Run**.", icon=":material/info:")
else:
    s = vr["summary"]
    good = vr["overall_status"].startswith("PASS")
    (st.success if good else st.error)(
        f"**{vr['overall_status']}** · {pd.Timestamp(vr['generated_at']):%d %b %Y, %H:%M}",
        icon=":material/verified:" if good else ":material/error:")
    left, right = st.columns([1, 4.2], vertical_alignment="center")
    with left.container(key="card_ring"):                  # the ring carries the total number of checks
        frac = s["passed"] / s["checks"] if s["checks"] else 0
        color, track = ((c.GOOD, "#dcf3dc") if not s["failed"] and not s["warnings"] else
                        (c.WARNING, "#fdf0d2") if not s["failed"] else (c.CRITICAL, "#f8dddd"))
        st.html(c.ring(frac, f"{frac:.0%}", f"{s['passed']} of {s['checks']} passed", color, track))
    k = right.columns(4)
    k[0].metric("Passed", s["passed"], icon=":material/check_circle:")
    k[1].metric("Warnings", s["warnings"], icon=":material/warning:")
    k[2].metric("Failed", s["failed"], icon=":material/cancel:")
    k[3].metric("Skipped", s.get("skipped", 0), icon=":material/skip_next:", help="Checks of models this dataset can't support, and of the Power BI files while the "
                                                     "export is switched off")
    sections = {1: "Invoices vs line items", 2: "Power BI sales file", 3: "Discount metrics", 4: "Forecast products"}
    checks = pd.DataFrame(vr["checks"])
    checks["Area"] = checks.section.map(sections)
    show = st.pills("Show", ["FAIL", "WARN", "SKIP", "PASS"], selection_mode="multi",
                    default=["FAIL", "WARN", "SKIP", "PASS"])
    view = checks[checks.status.isin(show or [])][["status", "Area", "check", "detail"]].rename(
        columns={"status": "Result", "check": "Check", "detail": "Detail"})
    st.table(view, hide_index=True, border="horizontal")
    sec = vr.get("sections", {})
    inv = sec.get("1_invoices", {})
    if inv:
        cur = c.currency()
        money = lambda v: f"{cur}{float(v):,.2f}"  # noqa: E731  (exact to the cent, as the check is)
        st.caption(c.esc(f"Revenue reconciles exactly three ways: invoices {money(inv['invoice_revenue'])} = sales "
                         f"lines {money(inv['line_revenue'])} = reports {money(inv['pipeline_revenue'])}."))

# --- loaded dataset ------------------------------------------------------------------
ld = c.loaded_dataset()
c.section("What the loaded dataset contains", "Which fields are real, calculated or missing", icon="database")
if not ld:
    st.caption("Loaded with the original build script: no field report is available.")
else:
    st.caption(f"**{ld['dataset']}** · loaded {pd.Timestamp(ld['loaded_at']):%d %b %Y, %H:%M} · "
               f"{ld['sync_checks_passed']} load checks passed")
    nice = {"mapped": "from the file", "derived": "calculated", "not mapped": "not in this dataset"}
    rows = [{"Field": f.replace("_", " "), "Source": nice.get(v, v)} for f, v in ld["fields"].items()]
    a, b = st.columns([2, 3])
    with a:
        st.table(pd.DataFrame(rows), hide_index=True, border="horizontal")
    with b:
        notes = ld.get("placeholders", {})
        if notes.get("category"):
            st.warning(notes["category"], icon=":material/warning:")
        keys = notes.get("keys", {})
        if keys:
            st.markdown("**IDs:** " + " · ".join(f"{k_}: {v}" for k_, v in keys.items()))
        conf = notes.get("product_attribute_conflicts")
        if conf:
            st.markdown("**Products with more than one name / attribute in the file** (the most common one was "
                        "kept): " + ", ".join(f"{k_} {v:,}" for k_, v in conf.items()))
        st.markdown("**Rows per table:**")
        st.table(pd.DataFrame([(t, c.fmt_int(n)) for t, n in ld["rows"].items()], columns=["Table", "Rows"]),
                 hide_index=True, border="horizontal")

# --- health check ---------------------------------------------------------------------
c.section("Database health check", "Checks every table, key and money rule in the database right now "
                                   "(under a minute)", icon="health")
if st.button("Run health check", disabled=c.busy(), icon=":material/health_and_safety:"):
    c.start_job("health", "Database health check", ["check_database.py"], c.ROOT / "scripts")
    st.rerun()
job = c.job_state()
if job and job["kind"] == "health" and job["state"] != "running":
    m = re.search(r"Summary: (\d+) passed, (\d+) warnings, (\d+) failed", job["text"])
    if m:
        p, w, f = map(int, m.groups())
        (st.success if f == 0 else st.error)(
            f"**{p} passed, {w} warnings, {f} failed** · {datetime.fromtimestamp(job['started']):%d %b %Y, %H:%M}",
            icon=":material/check_circle:" if f == 0 else ":material/error:")
        issues = [l.strip() for l in job["text"].splitlines() if l.strip().startswith(("[FAIL]", "[WARN]"))]
        for line in issues:
            (st.error if line.startswith("[FAIL]") else st.warning)(line[7:].strip())

# --- readiness of every saved dataset ---------------------------------------------------
c.section("Readiness of saved datasets", "What each dataset can do, from its last check", icon="list")
rows = []
for p in sorted((c.REPORTS / "readiness").glob("*.json")):
    r = c.read_json(p)
    if not r or "verdict" not in r:
        continue
    mapping = c.MAPPINGS / f"{p.stem}.toml"
    if mapping.exists() and "expected_verdict" in mapping.read_text(encoding="utf-8"):
        continue                                     # test fixtures are not shown
    n = r.get("module_counts", {})
    count = lambda k: str(n[k]) if k in n else "—"   # noqa: E731
    rows.append({"Dataset": r.get("dataset", p.stem), "Verdict": r["verdict"], "Ready": count("READY"),
                 "Limited": count("LIMITED"), "Blocked": count("BLOCKED"),
                 "Checked": pd.Timestamp(r["checked_at"]).strftime("%d %b %Y, %H:%M")})
if rows:
    st.table(pd.DataFrame(rows), hide_index=True, border="horizontal")
else:
    st.caption("No dataset has been checked yet.")
