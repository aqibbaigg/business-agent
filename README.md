# Business Agent

A working star-schema warehouse in PostgreSQL, built from real public retail
data, with three ML branches (demand forecasting, customer scoring, profit
optimization) and a Power BI export on top.

## The data: The Complete Journey (one real source, nothing simulated)

`scripts/build_from_complete_journey.py` builds the warehouse from
**dunnhumby / 84.51° "The Complete Journey"**: 1.44M real sale lines from
2,467 households shopping at a US grocery retailer, 2017-01-01 to 2018-01-01
(amounts in US dollars). The warehouse loads **2,451** of them: the 16
households whose first purchase falls in the final 60 days (after the
customer-scoring cutoff, 2017-11-02) have no history to score, so they and
their 381 lines ($1,190.74, 0.03% of sales) are dropped at build time. That
keeps one customer count across the warehouse, validation report and models.
The raw files live in
`data/real_sources/complete_journey/` and are downloaded automatically if
missing.

Every value is one of four types:

| Type | Meaning |
|---|---|
| **Real** | Copied from the source: households, baskets, dates, stores, products, quantities, sales value, and three real discount fields (loyalty card, coupon match, manufacturer coupon) |
| **Derived** | Calculated exactly from real values: shelf price, discount %, basket totals, spend tier |
| **Estimate** | The minimum-cost estimate below. Every such column starts with `estimated_` or `est_` |
| **Empty** | The source has no such field. Left NULL, never filled with a placeholder |

**Cost and profit.** The source has no cost. The real-cost columns
(`standard_cost`, `unit_cost`, `gross_profit`, `total_cost`,
`total_gross_profit`) stay empty, reserved for real cost data. Instead, a
labeled estimate lives in separate columns:

```
estimated_max_unit_cost    = 5th-percentile net price the product sold at
                             (products with 10+ sales; retailers rarely sell below cost)
estimated_min_gross_profit = net_sales - quantity x estimated_max_unit_cost
                             -> "profit was AT LEAST this much"
```

It covers 86.5% of revenue; the estimated minimum gross margin is about 21%.
A **low** minimum margin usually means a product is rarely discounted (no price
evidence), not that its real margin is low — so no report flags low margins
from it.

**Everything stays in sync.** Line gross − discount = net sales; net sales −
estimated cost = estimated minimum profit; every basket total equals the sum of
its lines. The loader runs 24 checks before writing anything, the schema's
CHECK constraints enforce the same rules inside PostgreSQL, and
`scripts/check_database.py` re-checks them any time.

**Not in the source** (tables kept, left empty): store geography, supplier
names, customer names, sales reps, payment status, purchase orders, inventory,
expenses. Demographics exist for about a third of households.

**Cleaning:** removed 11,275 zero/negative lines, 32 lines with unknown
products, and 17,401 non-merchandise lines (fuel, whose "quantity" is a pump
reading, plus coupon and store-service lines).

The previous UCI Online Retail + Superstore setup is kept in
`scripts/build_from_real_data.py` and `data/real_sources/` in case it's ever
needed; the pipeline no longer uses it.

## Storage: PostgreSQL

All data lives in a local PostgreSQL database (`business_agent`). Every script goes
through `db.py` (`read_table` / `read_sql` / `write_table`).

- **`business_agent` schema** — the warehouse (`dim_*` / `fact_*`, defined in
  `sql/schema.sql`, with primary keys, foreign keys and CHECK rules). System of record.
- **`business_agent_analytics` schema** — ML features and reports, fully
  regenerated on every pipeline run.
- `sql/input_warehouse/` and `sql/results_analytics/` hold one reference
  script per table (definition + handy queries) for pgAdmin.
- Still files by design: raw sources, trained models (`models/*.pkl`),
  model-evaluation JSONs (`reports/`), and CSV snapshots for Power BI
  (`bi_analytics/exports/`).

## How to run it

### The easy way: the web app

Double-click **`start_app.bat`** (or run `streamlit run app/app.py` from this
folder). It opens in your browser at http://localhost:8501.

**DriveSight is a separate app**: an independent case study of Tata Motors built on public stock-exchange filings and VAHAN registrations (not affiliated with or endorsed by Tata Motors). Double-click **`start_drivesight.bat`** (or run
`streamlit run app/tata_app.py --server.port 8502`), at http://localhost:8502. Refresh its data once a
month with **`refresh_drivesight.bat`**. Both apps can run at the same time.

#### DriveSight online (any device, PC can be off)

The online copy runs on **Streamlit Community Cloud** (free; private, viewers invited by email) and reads a copy of
the Tata data (schema `tata_market` only) in a free cloud PostgreSQL database (**Neon**). Vercel cannot run it: a
Streamlit app needs a server that stays on with a live connection.

1. Neon: create a project, copy its connection string, and add one line to `.env` (never committed):
   `CLOUD_DATABASE_URL=postgresql://<user>:<password>@<host>/neondb?sslmode=require`
2. `python tata_motors/publish_cloud.py` copies the Tata tables up and compares row counts. After that, every
   `refresh_drivesight.bat` publishes automatically once its checks have passed.
3. Push this repository to a **private** GitHub repository.
4. share.streamlit.io: Create app → the repository, branch `main`, main file `app/tata_app.py`; Advanced settings:
   the newest Python offered (3.14 matches this PC; 3.12+ needed); Secrets: `.streamlit/secrets.toml.example`
   with your Neon values. `app/requirements.txt` (next to the entrypoint) is the only list of libraries installed.
5. Share → invite viewers by email.

The grocery app's pages:

| Page | What it does |
|---|---|
| **Data & Run** (input) | Pick a saved dataset or upload a CSV / Excel / Parquet file, match its columns (guessed for you), check it, load it, run all models, with live progress |
| **Overview** | What is loaded, what each model can do with it, headline results |
| **Demand Forecast** | Next 7 / 30 / 90 days per product with likely ranges, history vs forecast, a what-if box for planned promotions / discounts, accuracy |
| **Customers** | Churn risk, segments, lifetime value; look up any customer; download the call list |
| **Profit & Pricing** | Margins by category, a discount what-if with profit and break-even margin, advice for every category, price sensitivity, margin leakage |
| **Data Quality** | Validation results, database health check, readiness of every dataset |
| **Model Health** | Can you trust the models? Each against a simple rule, whether its ranges and chances hold, whether today's data looks like what it learned from, and every run's headline numbers |

Long tasks (loading, running the models) run in the background: you can keep
using the app, and every page refreshes when they finish.

### From the command line

```powershell
# One-time setup: copy .env.example to .env and set PGPASSWORD
pip install -r requirements.txt           # exact package versions (requirements-dev.txt adds pytest)
cd scripts
python check_dataset_readiness.py --all                                    # what each dataset supports
python load_dataset.py ..\config\mappings\complete_journey.toml --reset    # load the warehouse (~2-3 min)
cd ..
python run_full_pipeline.py               # validation, all models, model health, Power BI export (if on), final checks (~15 min)
python scripts/check_database.py          # health check: expect 0 failed
```

`--reset` drops the warehouse and rebuilds it from the raw files — this
**erases any rows added to the database since**. Without `--reset` the loader
refuses to touch a warehouse that already holds data.

### Tests

```powershell
pip install -r requirements-dev.txt
pytest                    # 82 tests; the 11 marked "db" need PostgreSQL and a finished pipeline run
pytest -m "not db"        # the 71 that need no database (model logic, app helpers, colour contrast, wiring)
```

The database tests also run `scripts/check_database.py` and open every app page
headless. A guard test fails if `app/style.css` or `app/fx.js` ever contains
text that Streamlit's HTML sanitizer would silently drop.

## What's here

```
business_agent/
├── start_app.bat                 # Starts the grocery web app (double-click)
├── start_drivesight.bat          # Starts DriveSight, the Tata Motors case study app (app/tata_app.py)
├── refresh_drivesight.bat        # Monthly DriveSight refresh: new filings, VAHAN exports, rebuild, checks
├── app/                          # Web app: app.py (entry), views/ (one file per page),
│                                 #   common.py (data, charts, background tasks), mapping_builder.py
├── config/
│   ├── data_contract.toml        # Fields every dataset must / may have
│   ├── mappings/                 # One file per dataset: which column supplies each field
│   └── pipeline_settings.toml    # Every model setting in one place
├── db.py                         # PostgreSQL access layer used by every script
├── settings.py                   # Reads config/pipeline_settings.toml
├── .env.example                  # Connection settings template (copy to .env)
├── run_full_pipeline.py          # Runs every step after the warehouse load (adapts to the dataset)
├── sql/
│   ├── schema.sql                # Warehouse star schema (PostgreSQL DDL + CHECK rules)
│   ├── input_warehouse/          # Reference script per warehouse table
│   └── results_analytics/        # Reference script per analytics table
├── scripts/
│   ├── check_dataset_readiness.py      # Gate: can this dataset be loaded, what can each model do?
│   ├── load_dataset.py                 # Loads any mapped dataset into the warehouse
│   ├── build_from_complete_journey.py  # Original Complete Journey loader (kept as a fallback)
│   ├── build_from_real_data.py         # Previous UCI + Superstore loader (not used)
│   ├── validate_and_explore.py         # First pipeline step: integrity, sync, signals
│   ├── model_health.py                 # After the models: accuracy vs a rule, honest ranges, input drift
│   ├── validate_data_sync.py           # Last pipeline step: 20 reconciliation checks
│   └── check_database.py               # Health check of warehouse + analytics
├── ml/                           # demand_forecast, customer_scoring, profit_optimization
├── bi_analytics/                 # Power BI export
├── docs/POWER_BI_SETUP_GUIDE.md  # Data model, DAX measures, page layouts
├── data/real_sources/            # complete_journey/ (current), UCI + Superstore (previous)
├── models/                       # Trained model files
└── reports/                      # Model-evaluation JSONs
```

## Demand Forecasting (`ml/demand_forecast/`)

```
feature_engineering.py   # top 200 products x complete weeks: lags, rolling stats, calendar, real price/discount,
                         # promotions (stores with the product on display / in the mailer) when the dataset has them
train_and_evaluate.py    # baselines vs LightGBM/XGBoost, 4-fold walk-forward backtest
generate_forecast.py     # recursive 7/30/90-day forecast per product
```

**Result on The Complete Journey:** LightGBM beat both baselines —
MAE 8.6 units/week vs 12.3 for the 4-week moving average and 14.0 for
"repeat last week", across a 4-fold walk-forward backtest. Scope is the top
200 products by revenue (68K products exist, most selling a few times a
year), over 40 complete weeks after lag warm-up.

**Promotions.** The Complete Journey's `promotions.rds` (20.9M rows, product x
store x week) is loaded as `fact_promotions_weekly` (972,653 product-weeks):
how many stores had each product on display and in the weekly mailer. Shops
plan promotions ahead, so the forecast uses them. Tested before adding: one
week ahead MAE 9.2 -> 8.6; 30-day total error 55 -> 46 units even when future
promotions are unknown. (Campaigns and coupons were also tested in the churn
model: no gain, not added.)

**Future weeks: the usual level, or your plan.** For weeks ahead the forecast
assumes each product's usual promotion level and discount: its average over
the last 12 weeks (`generate_forecast.USUAL_LEVEL_COLS`). The discount used to
be copied from the last week, which is often a deal week; assuming that deep
discount for 12 weeks inflated the forecast. Switching to the usual level cut
the 30-day total error from 46 to 39 units (90-day 158 -> 117) and the median
30-day range from 1.85x to 1.17x the forecast in testing. After a heavily
promoted holiday season the usual level is high, so early-2018 forecasts
assume promotions continue. Holiday weeks as inputs were tested too: no gain
(one-week MAE 8.594 -> 8.603), not added.

A shop knows its promotions in advance, so the Forecast page has a **what-if
box**: pick weeks, stores on display, stores in the mailer and a discount, and
it re-runs that product's forecast with the plan
(`forecast_product(..., planned=...)`; nothing is saved). Its ranges come from
a second backtest that is told the real promotions and discount ahead
(`quantiles_planned` in the model bundle): the 30-day total was then off by
29 units on average instead of 39, and the 80% ranges still caught 80% / 79% /
79% of real totals. A plan no past week of that product resembles gets a
"never tried" warning.

Two forecast safeguards: the calendar moves forward with each forecast week,
and a forecast week is capped at the product's best week on record (recursive
forecasts can otherwise compound, e.g. a product ending on its holiday peak).

**Likely ranges.** Every forecast (each week, and the 7/30/90-day totals) has
an 80% range. `train_and_evaluate.py` re-runs the whole 12-week forecast from
4 past start weeks, each with a model trained only on earlier weeks, and sizes
the range from how far real sales landed (slower and faster sellers
separately). Checked on start weeks left out of the sizing, the ranges caught
79% / 80% / 79% of real 7 / 30 / 90-day sales. Median 30-day range ≈ 1.3×
the forecast (future promotions are unknown; the what-if box narrows it when
they are planned). Weekly forecasts: `demand_forecast_weekly`.
With one year of history the model can't learn yearly seasonality, so treat
forecasts for strongly seasonal products after a holiday peak with caution.

## Customer Scoring (`ml/customer_scoring/`)

```
feature_engineering.py   # RFM + behavioral features, time-based churn label
churn_model.py           # Logistic Regression / Random Forest / XGBoost + SHAP
segmentation.py          # RFM segments + K-Means clustering
clv_estimation.py        # formula-based CLV projection (minimum, from estimated profit)
generate_scorecard.py    # one row per household + priority follow-up flag
```

- **Churn = no purchase in the 60 days after the cutoff** (the usual grocery
  window). The cutoff is calculated from the data (last sale − 60 days =
  2017-11-02), not typed in. 229 of 2,451 households (9.3%) churn. The earlier
  120-day window left only 4.4% churners — too few for the model to learn from.
- **Scores look forward.** The model learns from behaviour up to the cutoff;
  every household is then scored on its behaviour up to the **last day of data
  (2018-01-01)**, rows the model never trained on (`customer_features_current`).
  So `churn_risk_score` = chance of no purchase in the next 60 days: about 208
  households (8.5%) expected. Segments and CLV use the same current features.
  Tenure is capped at the longest value seen at the cutoff: it counts from the
  first purchase *in the data*, so without the cap 2,158 households would look
  older on the scoring date than anyone in training, lowering every score.
- **Every score has its reasons** (`customer_churn_reasons`): how much each of
  7 factors (how often and how much they buy, recent trend, recency, tenure,
  departments, discount use, visit regularity) pushes the risk up or down
  compared with an average household — exact coefficient × standardised value
  for logistic regression, SHAP values for tree models.
- The spend-tier feature is calculated from spend **inside the feature window
  only**; a full-year tier would include the label window and leak the answer.
- Models are compared with 5-fold cross-validation (every household predicted
  once) and chosen by PR-AUC, which suits rare events; Logistic Regression wins.
  Its probabilities are calibrated, so `churn_risk_score` is a real probability.
- Risk tiers come from the ranking: **High = top 10%** (the call list),
  Medium = next 20%, Low = the rest. How reliable the list is (cross-validated):

  | Call list | Households | Really churned | Catches |
  |---|---|---|---|
  | Top 5% | 123 | 54% | 29% of all churners |
  | **Top 10% (High)** | **245** | **46%** | **49%** |
  | Top 20% | 490 | 33% | 71% |

  Random guessing would be right 9% of the time.
- Priority follow-up = above-median spend **and** High/Medium risk (30
  households), sorted by `value_at_risk` (spend × churn probability).
- Top churn drivers: estimated minimum profit, frequency, order-count trend, recency.

## Profit Optimization (`ml/profit_optimization/`)

```
profit_intelligence.py           # revenue, real discount, estimated minimum profit by category/segment/product;
                                 # high-revenue high-discount list; monthly minimum-profit bridge
price_elasticity.py              # elasticity per category (product + week effects, clustered errors)
discount_optimization.py         # discount advice judged by profit (break-even margin per category)
margin_leakage.py                # products whose estimated minimum margin is declining significantly
generate_profit_recommendations.py  # one prioritized action list
```

**Result on The Complete Journey:**
- Real promotion discounts give real price signal: **9 of 12 estimable
  categories have a significant elasticity** (e.g. GROCERY −2.8, MEAT −1.2,
  PRODUCE −0.9).
- **Discount advice is judged by profit, not revenue.** A 2-point discount cut
  raises the price paid, loses some units, and the units not sold no longer
  cost anything. The cut raises profit when the margin is below the
  **break-even margin** (about 1 / |elasticity|, the textbook profit-maximising
  markup). Our cost is the highest plausible cost, so our margin is a minimum
  and a profit gain is an upper limit. Result: reduce at any margin in DRUG GM,
  PRODUCE, DELI, PASTRY, SEAFOOD-PCKGD (revenue rises too); **reduce if your
  margin is below 80% / 78%** in MEAT / NUTRITION (practically always); **below
  34% / 32%** in GROCERY / MEAT-PCKGD (depends on real cost; up to +$24.9K /
  +$1.8K profit a year). The revenue-only rule said "hold" for these four (70%
  of revenue). Tested first: the advice of all 9 categories stayed the same
  with the elasticity's 95% interval and with each half of the year on its own.
  A 0-5 point "best cut size" sweep was rejected (it always chose the largest
  cut, an artefact of one constant elasticity). With real cost the conditions
  are decided automatically. Caveat: each category is judged alone; deep
  GROCERY deals may also bring shoppers in for other categories.
- `high_revenue_high_discount_products` replaces the old low-margin list: the
  top-500-revenue products with above-median real discount rates (250 products)
  — the biggest real discount spend.
- `margin_leakage.py` flags 36 of the top 300 products with a significant
  decline in estimated minimum margin, each attributed to a lower selling price
  or deeper discounting. A cost driver can't be detected without real cost data.

## Model Health (`scripts/model_health.py`)

Runs after the models, every run, and writes `model_health_checks` and
`model_input_drift`. For the demand forecast and the churn model it checks:

- **Better than a simple rule?** Forecast: units off per week vs "repeat
  last week" (8.6 vs 14.0), overall and in the latest test weeks. Churn:
  PR-AUC vs random picking (0.44 vs 0.09, 4.7x); 46% of the riskiest 10%
  really left.
- **Honest ranges and chances?** 80% forecast ranges caught 79 / 80 / 79%;
  churn scores add up to 8.5% expected leavers vs 9.3% seen in training.
- **Is today's data like what it learned from?** Per input: PSI (10 bins
  cut on the training data; under 0.10 the same, over 0.25 very different),
  the share of rows outside the training range, and how much the model relies
  on the input. Differences that come from how a model is built carry a note
  (the forecast's calendar moves past its training weeks; future weeks use
  usual-level promotions and the forecast's own smoother history; churn
  tenure is capped). An input outside its training range is a **Problem**
  unless it is the calendar. Tested: random halves of the same data are never
  flagged (largest PSI 0.04), and the Step 1 tenure bug planted back in is
  flagged at once (88% of households outside the training range). Re-scoring
  with one input changed was tried as an "effect on the score" measure and
  rejected: it moved on yes/no inputs even when nothing had changed.

Each run's headline numbers are appended to `reports/model_health_history.jsonl`,
so later runs can be compared. The Overview page shows one line per model.

## BI Analytics (`bi_analytics/`, `docs/`)

`export_powerbi_datasets.py` writes flat CSVs to `bi_analytics/exports/` for
Power BI's **Get Data → Folder**. `fact_sales_flat.csv` has 1.44M rows (about
240 MB); Power BI can also connect straight to PostgreSQL and skip the file.
`docs/POWER_BI_SETUP_GUIDE.md` has the data model, DAX measures and page layouts.

The export needs a few GB of free memory, so it is **switched off for now**
(`power_bi_export = false` under `[pipeline]` in `config/pipeline_settings.toml`)
while the models are being upgraded. The pipeline then skips it, the CSVs
already in `bi_analytics/exports/` stay as they are (from the last export), and
the final sync check reports its Power BI file checks as SKIP. Set it to `true`
to export again.

## Remaining roadmap

1. **Actionable results** — done: forward-looking churn scores with reasons,
   forecast ranges, git, pinned requirements, automated tests.
2. **The AI layer** — "Ask Business Agent" chat (Claude with read-only tools over
   the analytics tables, so every number comes from the database) and an AI
   Advisor weekly brief.
3. **Ready for clients** — login and roles, scheduled runs and incremental
   loads, email digest, PDF reports, Docker deployment.
4. **More accuracy and value** — promotions in the forecast, a what-if
   box for planned promotions / discounts (holidays tested, no gain), and a
   model health page, profit-aware discount advice: done. Next: basket
   analysis, real cost upload, reorder planner.
