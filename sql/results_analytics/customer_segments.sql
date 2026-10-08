-- =====================================================================
-- Table   : business_agent_analytics.customer_segments
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : RFM scores and group, plus K-Means cluster, per household.
-- Filled by: ml/customer_scoring/segmentation.py
-- Rows at generation: 2,451
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.customer_segments (
    customer_id BIGINT,
    recency_days BIGINT,
    frequency BIGINT,
    monetary_net double precision,
    "R_score" BIGINT,
    "F_score" BIGINT,
    "M_score" BIGINT,
    "RFM_score" TEXT,
    rfm_segment TEXT,
    cluster INTEGER
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.customer_segments;

SELECT * FROM business_agent_analytics.customer_segments LIMIT 10;

-- Customers per RFM group
SELECT rfm_segment, COUNT(*) FROM business_agent_analytics.customer_segments GROUP BY 1 ORDER BY 2 DESC;
