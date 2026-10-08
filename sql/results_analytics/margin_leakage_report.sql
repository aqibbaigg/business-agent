-- =====================================================================
-- Table   : business_agent_analytics.margin_leakage_report
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Products whose estimated minimum margin declined significantly, split into price/discount/cost effects. Can be empty.
-- Filled by: ml/profit_optimization/margin_leakage.py
-- Rows at generation: 36
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.margin_leakage_report (
    product_id BIGINT,
    sku TEXT,
    product_name TEXT,
    category TEXT,
    margin_trend_pts_per_month double precision,
    trend_q_value double precision,
    est_min_margin_pct_earlier double precision,
    est_min_margin_pct_recent double precision,
    margin_change_pts double precision,
    price_effect_pts double precision,
    discount_effect_pts double precision,
    cost_effect_pts double precision,
    price_change_q double precision,
    discount_change_q double precision,
    cost_change_q double precision,
    likely_driver TEXT
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.margin_leakage_report;

SELECT * FROM business_agent_analytics.margin_leakage_report LIMIT 10;
