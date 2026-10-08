-- =====================================================================
-- Table   : business_agent_analytics.demand_forecast_output
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Forecast units per product for the next 7, 30 and 90 days (cumulative), top 200 products.
-- Filled by: ml/demand_forecast/generate_forecast.py
-- Rows at generation: 200
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.demand_forecast_output (
    product_id BIGINT,
    sku TEXT,
    product_name TEXT,
    category TEXT,
    forecast_7d double precision,
    forecast_30d double precision,
    forecast_90d double precision
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.demand_forecast_output;

SELECT * FROM business_agent_analytics.demand_forecast_output LIMIT 10;

-- Top 10 products by 90-day forecast
SELECT product_name, forecast_7d, forecast_30d, forecast_90d
FROM business_agent_analytics.demand_forecast_output ORDER BY forecast_90d DESC LIMIT 10;
