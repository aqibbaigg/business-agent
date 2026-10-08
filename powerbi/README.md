# Business Agent — Power BI Build Guide

This is the BI Analytics branch of your flowchart, sitting alongside the
three ML Analytics branches (Demand Forecast, Customer Scoring, Profit
Optimization) — all reading from the same Data Processing layer.

## 1. Generate the data

```bash
cd powerbi
python3 prepare_powerbi_data.py
```

This copies 20 clean, consistently-named CSVs into `data_for_powerbi/`,
combining the core star schema with the output of every ML module. Re-run
this any time you refresh the underlying data or re-run a model.

## 2. Import into Power BI Desktop

1. Open Power BI Desktop → **Get Data > Folder**
2. Point it at the `data_for_powerbi` folder
3. In the preview, choose **Transform Data** (not "Combine") so each CSV
   loads as its own separate table — these are 20 distinct tables, not
   files meant to be stacked into one
4. Load all 20 tables

## 3. Build the data model (relationships)

Go to **Model view** and create these relationships (drag from the "many"
side fact table to the "one" side dimension table):

```
Fact_Sales[customer_id]         → Dim_Customer[customer_id]
Fact_Sales[location_id]         → Dim_Location[location_id]
Fact_Sales[transaction_date]    → Dim_Date[date_key]
Fact_SalesItems[transaction_id] → Fact_Sales[transaction_id]
Fact_SalesItems[product_id]     → Dim_Product[product_id]
Fact_Purchases[supplier_id]     → Dim_Supplier[supplier_id]
Fact_Purchases[product_id]      → Dim_Product[product_id]
Fact_Inventory[product_id]      → Dim_Product[product_id]
ML_DemandForecast[product_id]   → Dim_Product[product_id]
ML_CustomerScorecard[customer_id] → Dim_Customer[customer_id]
```

All relationships should be **one-to-many**, filter direction **single**
(the default). Power BI usually auto-detects most of these on import —
just verify them.

**Mark Dim_Date as the official date table:** select Dim_Date →
**Table tools > Mark as Date Table** → choose `date_key`. This is required
for the MoM/YoY measures in `dax_measures.txt` to work.

## 4. Add the DAX measures

Open `dax_measures.txt` and paste each measure in — Home > New Measure,
with the table it's grouped under selected first. ~20 measures, organized
by which dashboard page they belong to.

## 5. Build the four dashboard pages

This mirrors your flowchart's convergence point (Owner Dashboard) and the
three ML branches feeding into it:

### Page 1: Executive Overview (the "Owner Dashboard" itself)
- KPI cards across the top: Total Revenue, Total Gross Profit, Overall
  Margin %, Active Customers, Revenue MoM %, Revenue YoY %
- Line chart: Total Revenue and Total Gross Profit by month (Dim_Date)
- Bar chart: Revenue by Category (ML_Profit_ByCategory)
- A "needs attention" strip: Margin Leakage Count, High Risk Customer
  Count, Dead Stock Value — the three things the owner should check first

### Page 2: Profit Intelligence
- Bar chart: Gross Profit by Category, sorted descending
  (ML_Profit_ByCategory) — this is where the Steel Rebar concentration
  becomes immediately visible
- Scatter chart: Revenue (x-axis) vs. Margin % (y-axis) by product
  (ML_Profit_ByProduct) — high-revenue/low-margin products cluster in the
  bottom-right, easy to spot visually
- Table: ML_Profit_MarginLeakage (product, trend, driver) — should stay
  small and easy to scan
- Table: ML_Profit_DiscountRecommendations, with a slicer on
  `significant_at_5pct` so the owner can filter to only evidence-backed
  recommendations if they want

### Page 3: Customer Intelligence
- KPI cards: High Risk Customer Count, Total Projected CLV, Avg Churn
  Risk Score, Priority Follow-Up Count
- Bar chart: customer count by `rfm_segment` (ML_CustomerScorecard)
- Table: the priority follow-up list — filter ML_CustomerScorecard where
  `priority_flag = TRUE`, columns: customer_name, sales_rep, monetary_net,
  churn_risk_score, rfm_segment
- Scatter chart: churn_risk_score (x) vs. projected_clv (y) — high-risk,
  high-CLV customers land in the top-right, the most urgent quadrant

### Page 4: Demand & Inventory
- Line chart: Forecast Demand (30-day and 90-day measures) by product
  category, using ML_DemandForecast joined to Dim_Product
- KPI cards: Current Inventory Value, Dead Stock Value, Dead Stock SKU
  Count
- Table: top 10 products by forecast_90d (ML_DemandForecast) — what to
  make sure is in stock
- Table: dead-stock products (Fact_Inventory filtered to
  days_since_last_sale > 90 at the latest snapshot) — what to consider
  discounting or discontinuing

## 6. Refresh workflow going forward

Whenever new data comes in or a model gets re-run:
1. Re-run the relevant Python script(s) (e.g. `churn_model.py` after new
   sales data lands)
2. Re-run `prepare_powerbi_data.py`
3. In Power BI Desktop: **Home > Refresh**

Once the pipeline runs on a schedule (rather than manual
re-runs), this is also the natural point to publish to the Power BI
Service and set up a scheduled refresh — worth doing once the pipeline is
stable, not before.
