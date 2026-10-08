-- =====================================================================
-- Table   : business_agent_analytics.customer_scorecard
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : One combined row per household (segment, churn, minimum CLV, value at risk) with the priority follow-up flag.
-- Filled by: ml/customer_scoring/generate_scorecard.py
-- Rows at generation: 2,451
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.customer_scorecard (
    customer_id BIGINT,
    customer_code TEXT,
    customer_name TEXT,
    customer_segment TEXT,
    sales_rep TEXT,
    rfm_segment TEXT,
    cluster BIGINT,
    recency_days BIGINT,
    frequency BIGINT,
    monetary_net double precision,
    churn_risk_score double precision,
    risk_tier TEXT,
    projected_min_clv double precision,
    value_at_risk double precision,
    priority_flag BOOLEAN
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.customer_scorecard;

SELECT * FROM business_agent_analytics.customer_scorecard LIMIT 10;

-- The priority follow-up list
SELECT customer_id, customer_code, rfm_segment, monetary_net, churn_risk_score, value_at_risk, projected_min_clv
FROM business_agent_analytics.customer_scorecard WHERE priority_flag ORDER BY value_at_risk DESC;
