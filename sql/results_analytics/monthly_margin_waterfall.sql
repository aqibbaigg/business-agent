-- =====================================================================
-- Table   : business_agent_analytics.monthly_margin_waterfall
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Month-over-month change in estimated minimum gross profit split into volume, price and cost-mix effects.
-- Filled by: ml/profit_optimization/profit_intelligence.py
-- Rows at generation: 12
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.monthly_margin_waterfall (
    year_month TEXT,
    units double precision,
    revenue double precision,
    est_max_cost double precision,
    est_min_gross_profit double precision,
    avg_price double precision,
    avg_est_cost double precision,
    unit_min_margin double precision,
    gp_change double precision,
    volume_effect double precision,
    price_effect double precision,
    cost_effect double precision
);

CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_monthly_margin_waterfall_year_month ON business_agent_analytics.monthly_margin_waterfall USING btree (year_month);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.monthly_margin_waterfall;

SELECT * FROM business_agent_analytics.monthly_margin_waterfall LIMIT 10;
