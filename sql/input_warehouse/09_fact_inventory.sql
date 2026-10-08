-- =====================================================================
-- Table   : business_agent.fact_inventory
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Stock snapshots. The source has none, so this table is empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 0
-- Create order: 9 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_inventory (
    inventory_snapshot_id BIGSERIAL NOT NULL,
    snapshot_date DATE NOT NULL,
    product_id INTEGER NOT NULL,
    inventory_qty numeric(12,2) NOT NULL,
    inventory_value numeric(14,2) NOT NULL,
    days_since_last_sale INTEGER,
    CONSTRAINT fact_inventory_pkey PRIMARY KEY (inventory_snapshot_id),
    CONSTRAINT fact_inventory_product_id_fkey FOREIGN KEY (product_id) REFERENCES business_agent.dim_product(product_id),
    CONSTRAINT fact_inventory_snapshot_date_fkey FOREIGN KEY (snapshot_date) REFERENCES business_agent.dim_date(date_key)
);

CREATE INDEX IF NOT EXISTS idx_inventory_date ON business_agent.fact_inventory USING btree (snapshot_date);
CREATE INDEX IF NOT EXISTS idx_inventory_product ON business_agent.fact_inventory USING btree (product_id);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.fact_inventory;

SELECT * FROM business_agent.fact_inventory LIMIT 10;
