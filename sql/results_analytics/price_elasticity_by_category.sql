-- =====================================================================
-- Table   : business_agent_analytics.price_elasticity_by_category
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Price elasticity per category, with significance (q-value) and a plain-language reading.
-- Filled by: ml/profit_optimization/price_elasticity.py
-- Rows at generation: 20
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.price_elasticity_by_category (
    category TEXT,
    elasticity double precision,
    p_value double precision,
    q_value double precision,
    significant_at_5pct BOOLEAN,
    n_obs BIGINT,
    n_products BIGINT,
    interpretation TEXT
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.price_elasticity_by_category;

SELECT * FROM business_agent_analytics.price_elasticity_by_category LIMIT 10;

-- Estimable, significant categories only
SELECT * FROM business_agent_analytics.price_elasticity_by_category WHERE significant_at_5pct;
