import html
import json
import re
import tomllib
import warnings
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import common as c

from mapping_builder import (ADVANCED, CALC, FIELDS, FRIENDLY, NONE, OPTIONAL, PROFIT_CALC,  # noqa: E402
                             PROFIT_COLUMN, REQUIRED, build_spec, cleaning_rules, suggest, write_mapping)


# ---------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------

def saved_mappings():
    out = {}
    for p in sorted(c.MAPPINGS.glob("*.toml")):
        try:
            m = tomllib.loads(p.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError):
            continue
        if m.get("source", {}).get("expected_verdict"):      # test fixtures are not offered
            continue
        out[str(p)] = m
    return out


def save_upload(f):
    c.UPLOADS.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.\-]+", "_", f.name)
    path = c.UPLOADS / name
    if not path.exists() or path.stat().st_size != f.size:
        path.write_bytes(f.getbuffer())
    return path


@st.cache_data(show_spinner=False)
def read_sample(path, size):
    """First rows of an uploaded file (size is only part of the cache key)."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        for enc in ("utf-8", "latin-1"):
            try:
                return pd.read_csv(path, nrows=5000, encoding=enc, low_memory=False), (None if enc == "utf-8" else enc)
            except UnicodeDecodeError:
                continue
    if path.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(path, nrows=5000), None
    return pd.read_parquet(path).head(5000), None


# ---------------------------------------------------------------------
# readiness report
# ---------------------------------------------------------------------

def render_readiness(rep, mapping_path):
    checked = datetime.fromisoformat(rep["checked_at"])          # local time, as the gate writes it
    stale = Path(mapping_path).stat().st_mtime > checked.timestamp()
    if rep["verdict"] == "CAN LOAD":
        n = rep["module_counts"]
        st.success(f"**Can be loaded.** {n['READY']} models ready, {n['LIMITED']} limited, {n['BLOCKED']} blocked "
                   f"· checked {checked:%d %b %Y, %H:%M}", icon=":material/check_circle:")
    else:
        st.error("**Cannot be loaded.** Fix these, then check again:\n\n"
                 + "\n".join(f"- {x}" for x in rep.get("failures", [])), icon=":material/block:")
    if stale:
        st.warning("The column mapping was changed after this check. Check again before loading.",
                   icon=":material/update:")

    ct = rep.get("content")
    if ct:
        k = st.columns(5)
        k[0].metric("Usable rows", c.fmt_compact(ct["rows"]), icon=":material/table_rows:", help=c.fmt_int(ct["rows"]))
        k[1].metric("Transactions", c.fmt_compact(ct["transactions"]), icon=":material/receipt_long:",
                    help=c.fmt_int(ct["transactions"]))
        k[2].metric("Customers", c.fmt_int(ct["customers"]), icon=":material/group:")
        k[3].metric("Products", c.fmt_compact(ct["products"]), icon=":material/inventory_2:", help=c.fmt_int(ct["products"]))
        k[4].metric("Days of data", c.fmt_int(ct["span_days"]), icon=":material/date_range:", help=f"{ct['date_from']} to {ct['date_to']}")
    if rep.get("cleaning"):
        st.markdown("**Rows removed by the cleaning rules**")
        st.table(pd.DataFrame({"Rule": [x["rule"] for x in rep["cleaning"]],
                               "Rows removed": [c.fmt_int(x["rows_removed"]) for x in rep["cleaning"]]}),
                 hide_index=True, border="horizontal")
    for w in rep.get("warnings", []):
        st.warning(w, icon=":material/warning:")

    if rep.get("modules"):
        st.markdown("**What each model can do with this data**")
        for key, r in rep["modules"].items():
            a, b, d = st.columns([2, 1.2, 5])
            a.markdown(c.MODULE_NAMES.get(key, key))
            b.markdown(c.STATUS_BADGE[r["status"]])
            d.caption(" · ".join(r["reasons"]) if r["reasons"] else "All needed inputs are present.")

    with st.expander("Column mapping details"):
        rows = [{"Field": FRIENDLY.get(f, f), "Required": "yes" if FIELDS.get(f, {}).get("required") else "",
                 "Status": d.get("status"), "Comes from": d.get("source", ""),
                 "Unreadable values": c.fmt_int(d["unparseable"]) if d.get("unparseable") is not None else ""}
                for f, d in rep.get("fields", {}).items()]
        st.table(pd.DataFrame(rows), hide_index=True, border="horizontal")


# ---------------------------------------------------------------------
# upload + column mapping
# ---------------------------------------------------------------------

def upload_form():
    f = st.file_uploader("Sales file: one row per product per transaction", type=["csv", "xlsx", "parquet"])
    if not f:
        st.caption("It needs at least: a transaction / invoice ID, a date, a customer ID, a product ID, "
                   "a quantity, and a sales amount (or a unit price to calculate it from).")
        return
    path = save_upload(f)
    df, enc = read_sample(str(path), path.stat().st_size)
    cols = list(df.columns)
    st.caption(f"Saved as `{path.relative_to(c.ROOT)}` · first rows:")
    st.dataframe(df.head(5), hide_index=True)

    guess = suggest(cols)
    choices = {}
    st.markdown("##### Match your columns")
    st.caption("Our best guesses are filled in. Change any that are wrong; leave a field as "
               f"“{NONE}” if your file doesn't have it.")

    def pick(field, container, extra=()):
        options = [NONE, *cols, *extra]
        default = guess.get(field, NONE)
        label = FRIENDLY[field] + (" *" if field in REQUIRED else "")
        choices[field] = container.selectbox(label, options, index=options.index(default),
                                             key=f"map_{field}_{path.name}", help=FIELDS[field]["description"])

    st.markdown("**Required** (marked *)")
    g = st.columns(3)
    for i, field in enumerate(REQUIRED):
        pick(field, g[i % 3], extra=(CALC,) if field == "net_sales" else ())

    date_fmt = ""
    if choices["transaction_date"] != NONE:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            date_fmt = st.text_input("Date format (optional)", key=f"datefmt_{path.name}",
                                     help="Leave empty to detect it automatically. Examples: %Y-%m-%d (2017-01-31), "
                                          "%d/%m/%Y (31/01/2017), %m/%d/%Y (01/31/2017)")
            parsed = pd.to_datetime(df[choices["transaction_date"]], format=date_fmt or None, errors="coerce")
        ok = parsed.notna().mean() * 100
        example = df[choices["transaction_date"]].dropna().astype(str).iloc[0] if df[choices["transaction_date"]].notna().any() else ""
        if ok >= 99:
            st.caption(f":material/check: {ok:.0f}% of the sample dates are understood "
                       f"(“{example}” → {parsed.dropna().iloc[0]:%d %b %Y})")
        else:
            st.warning(f"Only {ok:.0f}% of the sample dates could be read (e.g. “{example}”). "
                       f"Enter the date format above.", icon=":material/event_busy:")

    st.markdown("**Optional:** more fields unlock more models (discount → discount advice, "
                "category → price sensitivity, real cost → real profit)")
    g = st.columns(3)
    for i, field in enumerate(OPTIONAL):
        pick(field, g[i % 3], extra=(PROFIT_CALC,) if field == "unit_cost" else ())
    if choices["unit_cost"] == PROFIT_CALC:
        options = [NONE, *cols]
        default = guess.get(PROFIT_COLUMN, NONE)
        choices[PROFIT_COLUMN] = st.selectbox("Profit column (unit cost = (sales − profit) ÷ quantity)", options,
                                              index=options.index(default), key=f"profitcol_{path.name}")
    disc_mode = "amount"
    if choices["discount_amount"] != NONE:
        sample = pd.to_numeric(df[choices["discount_amount"]], errors="coerce")
        guess_mode = 1 if sample.max() <= 1 else 0
        disc_mode = ["amount", "rate", "percent"][
            ["a money amount", "a rate from 0 to 1 (0.2 = 20%)", "a percentage (20 = 20%)"].index(
                st.radio("The discount column holds", ["a money amount", "a rate from 0 to 1 (0.2 = 20%)",
                                                       "a percentage (20 = 20%)"],
                         index=guess_mode, horizontal=True, key=f"discmode_{path.name}"))]
    with st.expander("More optional fields"):
        g = st.columns(3)
        for i, field in enumerate(ADVANCED):
            pick(field, g[i % 3])

    st.markdown("##### Cleaning and naming")
    a, b = st.columns(2)
    drop_bad = a.checkbox("Remove lines with zero or negative quantity or sales (returns, samples)", value=True,
                          key=f"dropbad_{path.name}")
    guest = b.text_input("Guest / unknown customer ID to remove (optional)", key=f"guest_{path.name}",
                         help="Some files use one ID such as 0 or GUEST for all anonymous sales. Removing it "
                              "stops them becoming one giant fake customer.")
    a, b = st.columns([3, 1])
    name = a.text_input("Dataset name *", value=Path(f.name).stem.replace("_", " ").title(), key=f"name_{path.name}")
    cur = b.text_input("Currency symbol", value="$", key=f"cur_{path.name}")

    spec, problems = build_spec(choices, df, disc_mode, date_fmt)
    if not name.strip():
        problems.append("Give the dataset a name.")
    cleaning = cleaning_rules(drop_bad, guest)

    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "my_dataset"
    if slug in c.BUILT_IN_MAPPINGS:
        slug += "_upload"
    target = c.MAPPINGS / f"{slug}.toml"
    overwrite = True
    if target.exists():
        overwrite = st.checkbox(f"A saved dataset called “{slug}” already exists. Replace its column mapping?",
                                key=f"overwrite_{path.name}")
    for p in problems:
        st.error(p, icon=":material/priority_high:")
    if st.button("Save and use this dataset", type="primary", disabled=bool(problems) or not overwrite):
        write_mapping(target, name.strip(), str(path.relative_to(c.ROOT)).replace("\\", "/"), enc,
                      cur.strip() or "$", spec, cleaning)
        st.session_state["pending_mapping"] = str(target)
        st.rerun()


# ---------------------------------------------------------------------
# page
# ---------------------------------------------------------------------

c.page_header(
    "data", "Data & Run",
    "Bring in sales data and run every model on it in four steps. "
    "Each step tells you what it found before you go on.",
    icon="upload", eyebrow="Your data in", chips=["1 · Choose", "2 · Check", "3 · Load", "4 · Run"])

if "pending_mapping" in st.session_state:          # a mapping was just saved: select it
    st.session_state["mapping_select"] = st.session_state.pop("pending_mapping")
    st.session_state["source_mode"] = "Use a saved dataset"
    st.toast("Dataset saved. Next: check it (step 2).", icon=":material/check:")

c.job_panel(finished_kinds=("readiness", "load", "pipeline"))

st.session_state.setdefault("source_mode", "Use a saved dataset")
c.step(1, "Choose your data", "A saved dataset, or upload your own file",
       state="done" if st.session_state["source_mode"] == "Use a saved dataset" else "current")
mode = st.segmented_control("Source", ["Use a saved dataset", "Upload a new file"], key="source_mode",
                            required=True, label_visibility="collapsed")
saved = saved_mappings()
if mode == "Upload a new file":
    upload_form()
    st.stop()

if not saved:
    st.info("No saved datasets yet. Upload a file first.")
    st.stop()
if st.session_state.get("mapping_select") not in saved:
    loaded = c.loaded_dataset()
    current = str(c.ROOT / loaded["mapping"]) if loaded else None
    st.session_state["mapping_select"] = current if current in saved else next(iter(saved))
sel = st.selectbox("Dataset", list(saved), key="mapping_select",
                   format_func=lambda p: saved[p]["source"].get("name", Path(p).stem))
m = saved[sel]
src_file = c.ROOT / m["source"]["file"]
st.caption(f"File: `{m['source']['file']}`" + ("" if src_file.exists() else " · :red[file not found]")
           + f" · column mapping: `{Path(sel).relative_to(c.ROOT)}`")

# where this dataset stands: checked? loaded? models run since the load?
rep = c.read_json(c.REPORTS / "readiness" / f"{Path(sel).stem}.json")
can_load = bool(rep) and rep.get("verdict") == "CAN LOAD" and \
    Path(sel).stat().st_mtime <= datetime.fromisoformat(rep["checked_at"]).timestamp()
loaded = c.loaded_dataset()
loaded_here = bool(loaded) and (c.ROOT / loaded["mapping"]).resolve() == Path(sel).resolve()
vr = c.read_json(c.REPORTS / "validation_report.json")
ran = loaded_here and bool(vr) and pd.Timestamp(vr["generated_at"]) >= pd.Timestamp(loaded["loaded_at"])

c.step(2, "Check the data", "Reads the file, applies the column mapping and cleaning rules, and tells you "
                              "what each model can do with it. Nothing is changed.",
       state="done" if can_load else "current")
if st.button("Check this dataset", type="primary", disabled=c.busy(), icon=":material/fact_check:"):
    c.start_job("readiness", f"Checking “{m['source'].get('name')}”", ["check_dataset_readiness.py", sel],
                c.ROOT / "scripts", mapping=sel)
    st.rerun()
if rep:
    render_readiness(rep, sel)

c.step(3, "Load it", "Puts the checked data into the database",
       state="done" if loaded_here else "current" if can_load else None)
current_name = loaded["dataset"] if loaded else "The Complete Journey"
if not can_load:
    st.caption("Available after a successful check (step 2).")
st.caption(f"Currently loaded: **{current_name}**. Loading replaces it; the models then need to be run again.")
confirm = st.checkbox(f"Replace “{current_name}” with “{m['source'].get('name')}”", disabled=not can_load)
if st.button("Load dataset", disabled=not (can_load and confirm) or c.busy(), icon=":material/upload:"):
    c.start_job("load", f"Loading “{m['source'].get('name')}”", ["load_dataset.py", sel, "--reset"],
                c.ROOT / "scripts", mapping=sel)
    st.rerun()

export_on = c.SETTINGS.get("pipeline", {}).get("power_bi_export", True)
n_steps = len(c.pipeline_steps()) - (0 if export_on else 1)
c.step(4, "Run the models", f"Runs {n_steps} steps on <b>{html.escape(current_name)}</b>: "
                              "forecast, customer scoring, profit analysis, "
                              + ("Power BI export and the final checks. " if export_on else
                                 "and the final checks (the Power BI export is switched off for now). ") +
                              "About 15 minutes for 1.4 million sales lines; you can keep using the app meanwhile.",
       state="done" if ran else "current" if loaded_here else None)
if st.button("Run all models", type="primary", disabled=c.busy(), icon=":material/play_arrow:"):
    c.start_job("pipeline", "Running all models", ["run_full_pipeline.py"], c.ROOT)
    st.rerun()
