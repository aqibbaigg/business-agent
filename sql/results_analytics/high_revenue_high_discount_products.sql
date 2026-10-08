-- =====================================================================
-- Table   : business_agent_analytics.high_revenue_high_discount_products
-- Block   : RESULT (analytics output, rebuilt every pipeline run)
-- Purpose : Top-500-by-revenue products whose real discount rate is above that group's median: the biggest discount spend.
-- Filled by: ml/profit_optimization/profit_intelligence.py
-- Rows at generation: 250
-- Note: the pipeline recreates this table on every run (pandas to_sql, if_exists='replace'),
--       so it has no keys. This script is for reference, rebuilding by hand, or other tools.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent_analytics;

CREATE TABLE IF NOT EXISTS business_agent_analytics.high_revenue_high_discount_products (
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

CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_high_revenue_high_discount_produc_255c ON business_agent_analytics.high_revenue_high_discount_products USING btree (category);
CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_high_revenue_high_discount_produc_3c5b ON business_agent_analytics.high_revenue_high_discount_products USING btree (product_name);
CREATE INDEX IF NOT EXISTS ix_business_agent_analytics_high_revenue_high_discount_products_sku ON business_agent_analytics.high_revenue_high_discount_products USING btree (sku);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent_analytics.high_revenue_high_discount_products;

SELECT * FROM business_agent_analytics.high_revenue_high_discount_products LIMIT 10;

-- Biggest discount spend first
SELECT * FROM business_agent_analytics.high_revenue_high_discount_products ORDER BY discount_amount DESC LIMIT 10;
