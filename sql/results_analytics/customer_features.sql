-- =====================================================================
-- Table   : business_agent_analytics.customer_features
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : One row per household as of the cutoff (last sale date - 60 days): recency, frequency, spend, trends, window spend tier, churn label.
-- Filled by: ml/customer_scoring/feature_engineering.py
-- Rows at generation: 2,451
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.customer_features (
    customer_id BIGINT,
    recency_days BIGINT,
    frequency BIGINT,
    monetary_net double precision,
    est_min_gross_profit double precision,
    est_cost_coverage_pct double precision,
    avg_order_value double precision,
    aov_trend_pct double precision,
    order_count_trend BIGINT,
    purchase_consistency_std double precision,
    n_categories_purchased BIGINT,
    avg_discount_pct double precision,
    tenure_days BIGINT,
    "seg_High Value" BIGINT,
    "seg_Low Value" BIGINT,
    "seg_Lower Mid" BIGINT,
    "seg_Upper Mid" BIGINT,
    churned BIGINT
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.customer_features;

SELECT * FROM business_agent_analytics.customer_features LIMIT 10;
