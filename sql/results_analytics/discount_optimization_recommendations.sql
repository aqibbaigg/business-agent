-- =====================================================================
-- Table   : business_agent_analytics.discount_optimization_recommendations
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Reduce / hold / test / no-action discount recommendation per category with a 2-point scenario.
-- Filled by: ml/profit_optimization/discount_optimization.py
-- Rows at generation: 24
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.discount_optimization_recommendations (
    category TEXT,
    avg_discount_pct double precision,
    revenue double precision,
    est_min_gross_profit double precision,
    elasticity double precision,
    significant_at_5pct BOOLEAN,
    recommendation TEXT,
    scenario_price_change_pct double precision,
    scenario_volume_change_pct double precision,
    scenario_net_revenue_change_pct double precision
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.discount_optimization_recommendations;

SELECT * FROM business_agent_analytics.discount_optimization_recommendations LIMIT 10;
