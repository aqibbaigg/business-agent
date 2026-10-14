-- =====================================================================
-- Table   : business_agent.fact_promotions_weekly
-- Block   : INPUT (warehouse / system of record)
-- Purpose : In-store promotions (optional source). One row per product and Monday week in which
--           the product was on an in-store display or in the weekly mailer in at least one store,
--           with the number of stores doing each. Promotions are planned ahead, so the demand
--           forecast uses them (ml/demand_forecast/feature_engineering.py).
--           Empty when a dataset's mapping has no [promotions] section.
-- Filled by: scripts/load_dataset.py (build_promotions), from the mapping's [promotions] file
--            (The Complete Journey: promotions.rds, product x store x week)
-- Create order: 11 of 11 (after dim_product, which it references)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_promotions_weekly (
    product_id INTEGER NOT NULL,
    week_start DATE NOT NULL,
    display_stores INTEGER NOT NULL,
    mailer_stores INTEGER NOT NULL,
    CONSTRAINT fact_promotions_weekly_pkey PRIMARY KEY (product_id, week_start),
    CONSTRAINT fact_promotions_weekly_product_id_fkey FOREIGN KEY (product_id) REFERENCES business_agent.dim_product(product_id),
    CONSTRAINT fact_promotions_weekly_display_stores_check CHECK (display_stores >= 0),
    CONSTRAINT fact_promotions_weekly_mailer_stores_check CHECK (mailer_stores >= 0),
    CONSTRAINT fact_promotions_weekly_check CHECK (display_stores + mailer_stores > 0)
);
