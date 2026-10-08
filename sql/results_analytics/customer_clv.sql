-- =====================================================================
-- Table   : business_agent_analytics.customer_clv
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Projected MINIMUM customer lifetime value (from estimated minimum profit) and its inputs, per household.
-- Filled by: ml/customer_scoring/clv_estimation.py
-- Rows at generation: 2,451
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.customer_clv (
    customer_id BIGINT,
    est_min_gross_profit double precision,
    est_cost_coverage_pct double precision,
    churn_risk_score double precision,
    risk_tier TEXT,
    monthly_min_gp_rate double precision,
    expected_lifetime_months double precision,
    projected_min_clv double precision
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.customer_clv;

SELECT * FROM business_agent_analytics.customer_clv LIMIT 10;

-- Top 10 customers by projected minimum value
SELECT * FROM business_agent_analytics.customer_clv ORDER BY projected_min_clv DESC LIMIT 10;
