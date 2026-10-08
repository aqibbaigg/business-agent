-- =====================================================================
-- Table   : business_agent_analytics.profit_by_product
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Revenue, units, real discount, and estimated minimum profit and margin per product.
-- Filled by: ml/profit_optimization/profit_intelligence.py
-- Rows at generation: 68,061
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.profit_by_product (
    sku TEXT,
    product_name TEXT,
    category TEXT,
    revenue double precision,
    units double precision,
    discount_amount double precision,
    discount_rate_pct double precision,
    share_of_lines_discounted_pct double precision,
    covered_revenue double precision,
    cost_coverage_pct double precision,
    est_max_cost double precision,
    est_min_gross_profit double precision,
    est_min_margin_pct double precision
);

CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_profit_by_product_category ON business_agent_analytics.profit_by_product USING btree (category);
CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_profit_by_product_product_name ON business_agent_analytics.profit_by_product USING btree (product_name);
CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_profit_by_product_sku ON business_agent_analytics.profit_by_product USING btree (sku);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.profit_by_product;

SELECT * FROM business_agent_analytics.profit_by_product LIMIT 10;
