"""
Business Agent — web app

Start it from the business_agent folder (or double-click start_app.bat):
    streamlit run app/app.py

Pages
  Overview          what is loaded, what each model can do with it, headline results
  Data & Run        INPUT: pick or upload a dataset, map its columns, check it, load it, run the models
  Demand Forecast   next 7 / 30 / 90 days per product, with history
  Customers         churn risk, segments and lifetime value; look up any customer
  Profit & Pricing  margins, price sensitivity, a discount what-if simulator, margin leakage
  Data Quality      validation results and the database health check
  Tata Motors       Sales & Trends, Market Share, Forecast, Data Quality: Tata's monthly sales from stock-exchange
                    filings (schema tata_market, built by tata_motors/run_tata_pipeline.py; see app/tata.py)

Look and feel: app/style.css (cards, sidebar, buttons, animations), app/fx.js (rolling numbers, scroll
reveal, spotlight, ripple), common.page_header / section / step (coloured banners and titles),
.streamlit/config.toml (theme colours and fonts).
"""

import streamlit as st

import common as c

st.set_page_config(page_title="Business Agent", page_icon=str(c.STATIC / "logo_mark.svg"), layout="wide",
                   initial_sidebar_state="expanded")
c.inject_css()
c.inject_fx()
st.session_state["_ba_chart_seq"] = 0          # numbering of untitled charts restarts every run (stable keys)
st.logo(str(c.STATIC / "logo_wordmark.svg"), size="large", icon_image=str(c.STATIC / "logo_mark.svg"))
c.sync_job()

pages = {
    "": [st.Page("views/overview.py", title="Overview", icon=":material/dashboard:", default=True)],
    "Input": [st.Page("views/data_run.py", title="Data & Run", icon=":material/upload_file:")],
    "Results": [
        st.Page("views/forecast.py", title="Demand Forecast", icon=":material/trending_up:"),
        st.Page("views/customers.py", title="Customers", icon=":material/groups:"),
        st.Page("views/profit.py", title="Profit & Pricing", icon=":material/payments:"),
    ],
    "Checks": [st.Page("views/quality.py", title="Data Quality", icon=":material/verified:"),
               st.Page("views/health.py", title="Model Health", icon=":material/health_and_safety:")],
    "Tata Motors": [
        st.Page("views/tata_executive.py", title="Executive Insights", icon=":material/space_dashboard:"),
        st.Page("views/tata_sales.py", title="Sales & Trends", icon=":material/directions_car:"),
        st.Page("views/tata_market.py", title="Market Share", icon=":material/pie_chart:"),
        st.Page("views/tata_models.py", title="Model Mix", icon=":material/category:"),
        st.Page("views/tata_financials.py", title="Financials", icon=":material/account_balance:"),
        st.Page("views/tata_growth.py", title="Growth Opportunities", icon=":material/rocket_launch:"),
        st.Page("views/tata_forecast.py", title="Forecast", icon=":material/insights:"),
        st.Page("views/tata_quality.py", title="Data Quality", icon=":material/fact_check:"),
    ],
}
nav = st.navigation(pages, expanded=True)        # every page listed: with 13 pages Streamlit would hide some ("View 3 more")

job = c.job_state()
with st.sidebar:
    ld = c.loaded_dataset()
    s = c.warehouse_summary()
    c.sidebar_card(ld["dataset"] if ld else "The Complete Journey",
                   f"{c.friendly_date(s.date_from)} – {c.friendly_date(s.date_to)} · {c.fmt_int(s.customers)} customers",
                   job)

if job and job["state"] == "running" and job["kind"] in ("load", "pipeline") and nav.title != "Data & Run":
    st.info(f":material/hourglass_top: **{job['label']}** is in progress. The results below are from the last "
            f"completed run and will update when it finishes. Follow it on **Data & Run**.")

nav.run()
c.footer()
