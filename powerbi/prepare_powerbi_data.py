"""
Business Agent — BI Analytics
Prepare Power BI Data Layer

Copies the star-schema tables and the key outputs from every ML module
into one folder (data_for_powerbi/), so Power BI Desktop has a single,
clean place to import from — rather than reaching into data/ and reports/
separately and picking up intermediate/working files it doesn't need.

Run this any time the underlying data or model outputs are refreshed;
then in Power BI Desktop, use "Refresh" to pull the latest versions in.
"""

import shutil
import os

DATA_DIR = "../data"
REPORTS_DIR = "../reports"
OUT_DIR = "data_for_powerbi"

# (source_dir, filename, destination_filename) — destination names are
# deliberately Power-BI-friendly (no underscores-as-only-separator issue,
# consistent prefixing so the field list in Power BI reads cleanly)
FILES_TO_INCLUDE = [
    # Core star schema — dimensions
    (DATA_DIR, "dim_date.csv", "Dim_Date.csv"),
    (DATA_DIR, "dim_location.csv", "Dim_Location.csv"),
    (DATA_DIR, "dim_customer.csv", "Dim_Customer.csv"),
    (DATA_DIR, "dim_supplier.csv", "Dim_Supplier.csv"),
    (DATA_DIR, "dim_product.csv", "Dim_Product.csv"),
    # Core star schema — facts
    (DATA_DIR, "fact_sales.csv", "Fact_Sales.csv"),
    (DATA_DIR, "fact_sales_items.csv", "Fact_SalesItems.csv"),
    (DATA_DIR, "fact_purchases.csv", "Fact_Purchases.csv"),
    (DATA_DIR, "fact_inventory.csv", "Fact_Inventory.csv"),
    (DATA_DIR, "fact_expenses.csv", "Fact_Expenses.csv"),
    # Profit Optimization outputs
    (REPORTS_DIR, "profit_by_category.csv", "ML_Profit_ByCategory.csv"),
    (REPORTS_DIR, "profit_by_product.csv", "ML_Profit_ByProduct.csv"),
    (REPORTS_DIR, "profit_by_segment.csv", "ML_Profit_BySegment.csv"),
    (REPORTS_DIR, "high_revenue_high_discount_products.csv", "ML_Profit_HighDiscountOpportunities.csv"),
    (REPORTS_DIR, "margin_leakage_report.csv", "ML_Profit_MarginLeakage.csv"),
    (REPORTS_DIR, "discount_optimization_recommendations.csv", "ML_Profit_DiscountRecommendations.csv"),
    (REPORTS_DIR, "price_elasticity_by_category.csv", "ML_Profit_PriceElasticity.csv"),
    (REPORTS_DIR, "monthly_margin_waterfall.csv", "ML_Profit_MarginWaterfall.csv"),
    # Customer Scoring outputs
    (REPORTS_DIR, "customer_scorecard.csv", "ML_CustomerScorecard.csv"),
    # Demand Forecast outputs
    (REPORTS_DIR, "demand_forecast_output.csv", "ML_DemandForecast.csv"),
]


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    copied, missing = [], []

    for src_dir, filename, dest_name in FILES_TO_INCLUDE:
        src_path = os.path.join(src_dir, filename)
        dest_path = os.path.join(OUT_DIR, dest_name)
        if os.path.exists(src_path):
            shutil.copy2(src_path, dest_path)
            copied.append(dest_name)
        else:
            missing.append(filename)

    print(f"Copied {len(copied)} files into {OUT_DIR}/:")
    for f in copied:
        print(f"  - {f}")

    if missing:
        print(f"\nMissing (run the corresponding module first): {missing}")

    print(f"\nPoint Power BI Desktop's 'Get Data > Folder' or 'Get Data > Text/CSV' "
          f"at: {os.path.abspath(OUT_DIR)}")


if __name__ == "__main__":
    main()
