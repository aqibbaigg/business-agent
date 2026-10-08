-- =====================================================================
-- Table   : business_agent_analytics.demand_features
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Weekly features for the top 200 products: sales, real price and discount, lags, rolling averages, calendar, category.
-- Filled by: ml/demand_forecast/feature_engineering.py
-- Rows at generation: 8,000
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.demand_features (
    product_id BIGINT,
    week_start TIMESTAMP,
    quantity double precision,
    net_sales double precision,
    est_min_gross_profit double precision,
    avg_unit_price double precision,
    avg_discount_pct double precision,
    month INTEGER,
    quarter INTEGER,
    year INTEGER,
    estimated_max_unit_cost double precision,
    list_price double precision,
    lag_1 double precision,
    lag_2 double precision,
    lag_3 double precision,
    lag_4 double precision,
    lag_8 double precision,
    lag_12 double precision,
    roll_mean_4 double precision,
    roll_std_4 double precision,
    roll_mean_8 double precision,
    roll_std_8 double precision,
    roll_mean_12 double precision,
    roll_std_12 double precision,
    week_index BIGINT,
    "cat_DELI" BIGINT,
    "cat_DRUG GM" BIGINT,
    "cat_GROCERY" BIGINT,
    "cat_MEAT" BIGINT,
    "cat_MEAT-PCKGD" BIGINT,
    "cat_PASTRY" BIGINT,
    "cat_PRODUCE" BIGINT,
    "cat_SALAD BAR" BIGINT,
    "cat_SEAFOOD-PCKGD" BIGINT
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.demand_features;

SELECT * FROM business_agent_analytics.demand_features LIMIT 10;
