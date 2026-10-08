# Business Agent — Power BI Setup Guide
## BI Analytics layer (per your flowchart)

This is a build guide, not a script — Power BI Desktop is a Windows GUI app,
so these steps are done by hand in the app. Budget ~2-3 hours for a first pass.

---

## 1. Get the data in

> **Data note (The Complete Journey):** revenue, units and discounts are real.
> Real cost is not in the source, so every profit and margin figure is the
> labeled **estimated minimum** (`est_min_...` / `estimated_min_...` columns):
> real profit is at least this much. Label visuals that way. Amounts are in
> US dollars. There is no inventory data, so the inventory visuals are left out.
> `fact_sales_flat.csv` has about 1.44M rows (a few hundred MB); connecting
> Power BI straight to PostgreSQL (**Get Data → PostgreSQL database**) avoids
> handling that file at all.

1. Run the full pipeline from the project root (regenerates all three ML
   modules and the Power BI exports in the correct dependency order):
   ```
   python run_full_pipeline.py
   ```
   (or run each script individually if you only need to refresh one piece —
   see the README in each ml/ subfolder)

2. Open Power BI Desktop → **Get Data → Folder** → point at `bi_analytics/exports/`
3. Click **Combine & Transform** — Power BI will list every CSV as a separate table.
   Load all of them.

---

## 2. Build the data model (Model view)

You have two kinds of tables:
- **`dim_date`** — the one true date table
- **Everything else** — pre-flattened fact/output tables (deliberately joined
  ahead of time in `export_powerbi_datasets.py`, so you don't need to recreate
  product/customer joins inside Power BI)

Create these relationships (drag from one field to the other in Model view):

| From table | Field | To table | Field | Type |
|---|---|---|---|---|
| `fact_sales_flat` | transaction_date | `dim_date` | date_key | Many-to-one |
| `customer_scorecard` | customer_id | `fact_sales_flat` | customer_id | One-to-many |
| `demand_forecast_output` | product_id | `fact_sales_flat` | product_id | One-to-many |

Mark `dim_date` as a **Date Table**: select it → Table tools → Mark as Date Table
→ pick `date_key`. This unlocks time-intelligence DAX functions (SAMEPERIODLASTYEAR, etc.)

---

## 3. Key DAX measures to create

Create a new blank table called `_Measures` (Modeling → New Table → `_Measures = {1}`)
to keep all measures organized in one place instead of scattered across tables.

```dax
Total Revenue = SUM(fact_sales_flat[net_sales])

-- Estimated minimum profit, on the revenue that has a cost estimate
Est. Min Gross Profit = SUM(fact_sales_flat[estimated_min_gross_profit])

Revenue With Cost Estimate =
CALCULATE([Total Revenue], NOT ISBLANK(fact_sales_flat[estimated_max_line_cost]))

Est. Min Margin % =
DIVIDE([Est. Min Gross Profit], [Revenue With Cost Estimate], 0)

Total Discount Given = SUM(fact_sales_flat[retailer_discount_amount])

Discount Rate % =
DIVIDE([Total Discount Given], SUM(fact_sales_flat[gross_amount]), 0)

Total Units Sold = SUM(fact_sales_flat[quantity])

Revenue LY = CALCULATE([Total Revenue], SAMEPERIODLASTYEAR(dim_date[date_key]))

Revenue YoY % = DIVIDE([Total Revenue] - [Revenue LY], [Revenue LY], 0)

High Risk Customer Count =
CALCULATE(
    DISTINCTCOUNT(customer_scorecard[customer_id]),
    customer_scorecard[risk_tier] = "High"
)

Total Projected Min CLV = SUM(customer_scorecard[projected_min_clv])

Forecasted Demand 30d = SUM(demand_forecast_output[forecast_30d])

Forecasted Demand 90d = SUM(demand_forecast_output[forecast_90d])

Priority Follow-up Customers =
CALCULATE(
    DISTINCTCOUNT(customer_scorecard[customer_id]),
    customer_scorecard[priority_flag] = TRUE
)
```

---

## 4. Recommended pages (in build order)

### Page 1 — Executive Overview
The one page ownership actually looks at daily.
- KPI cards: Total Revenue, Est. Min Margin %, Discount Rate %, Total Discount Given
  (the data covers one year, so Revenue YoY % has nothing to compare against)
- Line chart: Revenue & Est. Min Gross Profit by month (from `fact_sales_flat` + `dim_date`)
- Bar chart: Revenue by Category with Est. Min Margin % (from `profit_by_category`)
- Card: High Risk Customer Count — the number that should trigger a conversation
  if it spikes

### Page 2 — Profit Intelligence
- Table: `profit_by_product`, sorted by revenue, showing discount_rate_pct and
  est_min_margin_pct. Don't colour low minimum margins red: a low minimum
  usually means the product is rarely discounted (no price evidence), not that
  its real margin is low
- Table: `high_revenue_high_discount_products` — the biggest real discount spend;
  this IS your optimization worklist
- Table: `margin_leakage_report` — every row already passed the significance test
- Waterfall/line chart: `monthly_margin_waterfall` (label it clearly as directional,
  per the caveat in ml/profit_optimization/README notes — don't let viewers read
  false precision into it)

### Page 3 — Customer Intelligence
- Scatter chart: `customer_scorecard` — x = monetary_net, y = churn_risk_score,
  size = projected_min_clv, color = risk_tier. This single chart visually IS the
  priority list — high-value, high-risk customers sit in the top-right.
- Table: `customer_scorecard` filtered to priority_flag = TRUE, sorted by
  value_at_risk, with customer_code visible (households are anonymized; there
  are no names or sales reps). risk_tier High = top 10% by churn risk
- Donut chart: customer count by `rfm_segment` (from `customer_segments`)
- KPI cards: Total Projected Min CLV, High Risk Customer Count

### Page 4 — Demand
- Bar chart: `demand_forecast_output`, top 15 products by forecast_90d
  (forecasts cover the top 200 products by revenue)
- Inventory visuals are left out: the source has no stock data, so
  `fact_inventory_flat` is empty

### Page 5 — Discount & Pricing Watch
- Table: `discount_optimization_recommendations`
- Table: `price_elasticity_by_category`. With real promotion discounts, most
  large categories now have a significant elasticity; small categories are
  marked "insufficient data". Keep the callout that these are estimates to test,
  not settled answers

---

## 5. If the warehouse is rebuilt from a different data source

Re-point the folder connection (or re-run `export_powerbi_datasets.py` against
the new data first, then refresh in Power BI). If that data includes cost, the
reserved real-cost columns (`unit_cost`, `gross_profit`) get filled and the
profit measures can switch from the `estimated_min_...` columns to them.
