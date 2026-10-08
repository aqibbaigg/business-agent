-- =====================================================================
-- Table   : business_agent_analytics.customer_churn_scores
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Calibrated churn probability (0-1), risk rank percentile and rank-based tier (High = top 10%, Medium = next 20%) per household.
-- Filled by: ml/customer_scoring/churn_model.py
-- Rows at generation: 2,451
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.customer_churn_scores (
    customer_id BIGINT,
    churn_risk_score double precision,
    risk_rank_pct double precision,
    risk_tier TEXT
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.customer_churn_scores;

SELECT * FROM business_agent_analytics.customer_churn_scores LIMIT 10;

-- Customers per risk tier
SELECT risk_tier, COUNT(*) FROM business_agent_analytics.customer_churn_scores GROUP BY 1;
