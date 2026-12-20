"""
DriveSight — automotive sales intelligence web app: an independent case study of Tata Motors built on public
stock-exchange filings and VAHAN registrations (not affiliated with or endorsed by Tata Motors). Separate from the
grocery Business Agent (app/app.py).

Start it from the business_agent folder (or double-click start_drivesight.bat):
    streamlit run app/tata_app.py --server.port 8502

Pages
  Executive Insights    the main findings of every page on one screen, with plain-language observations
  Sales & Trends        monthly sales since 2015, financial years, strong months, electric vehicles
  Market Share          among the makers that file monthly figures, and the whole market (VAHAN registrations)
  Model Mix             which model families Tata sells, and how that has changed
  Financials            revenue and profit of each business, any quarter
  Growth Opportunities  where Tata is losing or winning sales, to whom, and why profit moved
  Forecast              the next 12 months, with ranges and how accurate past forecasts were
  Data Quality          where every number comes from, the checks on every figure, the monthly refreshes

Data: schema tata_market, built by tata_motors/run_tata_pipeline.py or the monthly refresh tata_motors/refresh.py
(refresh_drivesight.bat). Shared page helpers: app/tata.py. Look and feel shared with the grocery app (app/common.py,
style.css, fx.js, .streamlit/config.toml).
"""

import streamlit as st

import common as c
import tata as t

t.secrets_to_env()                             # Streamlit Community Cloud: database settings from the Secrets box
st.set_page_config(page_title="DriveSight", page_icon=str(c.STATIC / "logo_mark.svg"), layout="wide",
                   initial_sidebar_state="expanded")
c.inject_css()
c.inject_fx()
st.session_state["_ba_chart_seq"] = 0          # numbering of untitled charts restarts every run (stable keys)
st.logo(str(c.STATIC / "logo_drivesight_wordmark.svg"), size="large", icon_image=str(c.STATIC / "logo_mark.svg"))

pages = {
    "": [st.Page("views/tata_executive.py", title="Executive Insights", icon=":material/space_dashboard:",
                 default=True)],
    "Sales": [
        st.Page("views/tata_sales.py", title="Sales & Trends", icon=":material/directions_car:"),
        st.Page("views/tata_market.py", title="Market Share", icon=":material/pie_chart:"),
        st.Page("views/tata_models.py", title="Model Mix", icon=":material/category:"),
    ],
    "Profit & growth": [
        st.Page("views/tata_financials.py", title="Financials", icon=":material/account_balance:"),
        st.Page("views/tata_growth.py", title="Growth Opportunities", icon=":material/rocket_launch:"),
    ],
    "Outlook": [st.Page("views/tata_forecast.py", title="Forecast", icon=":material/insights:")],
    "Checks": [st.Page("views/tata_quality.py", title="Data Quality", icon=":material/fact_check:")],
}
nav = st.navigation(pages, expanded=True)


def data_card():
    """What the Tata data reaches and whether its checks passed."""
    if not t.ready():
        c.sidebar_card("Not built yet", "Run tata_motors/run_tata_pipeline.py", None, label="Case study data",
                       status=("Waiting for the first build", False))
        return
    last = t.sql(f"SELECT MAX(month) AS m FROM {t.SCHEMA}.wholesale_monthly WHERE symbol = 'TATA' "
                 "AND measure = 'pv_domestic' AND units IS NOT NULL").m.iloc[0]
    checks = t.sql("SELECT COUNT(*) AS n FROM information_schema.tables WHERE table_schema = :s "
                   "AND table_name = 'validation_checks'", {"s": t.SCHEMA})
    failed = int(t.sql(f"SELECT COUNT(*) AS n FROM {t.SCHEMA}.validation_checks WHERE status = 'FAIL'").n.iloc[0]) \
        if int(checks.n.iloc[0]) else 0
    c.sidebar_card(f"Sales to {last:%b %Y}", f"Built {t.last_load():%d %b %Y}", None, label="Case study data",
                   status=("Every check passed" if not failed else f"{failed} check(s) failed: see Data Quality",
                           not failed))


with st.sidebar:
    data_card()

nav.run()
c.footer("DriveSight", "automotive sales intelligence · a Tata Motors case study",
         "Independent case study from public filings and VAHAN data; not affiliated with or endorsed by Tata Motors")
