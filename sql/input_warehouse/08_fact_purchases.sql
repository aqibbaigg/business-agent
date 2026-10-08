-- =====================================================================
-- Table   : business_agent.fact_purchases
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Purchase orders. The source has none, so this table is empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 0
-- Create order: 8 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_purchases (
    purchase_id character varying(20) NOT NULL,
    purchase_date DATE NOT NULL,
    supplier_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity numeric(12,2) NOT NULL,
    purchase_cost numeric(14,2) NOT NULL,
    order_date DATE NOT NULL,
    expected_delivery_date DATE,
    actual_delivery_date DATE,
    lead_time_days SMALLINT,
    CONSTRAINT fact_purchases_pkey PRIMARY KEY (purchase_id),
    CONSTRAINT fact_purchases_product_id_fkey FOREIGN KEY (product_id) REFERENCES business_agent.dim_product(product_id),
    CONSTRAINT fact_purchases_purchase_date_fkey FOREIGN KEY (purchase_date) REFERENCES business_agent.dim_date(date_key),
    CONSTRAINT fact_purchases_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES business_agent.dim_supplier(supplier_id)
);

CREATE INDEX IF NOT EXISTS idx_purchases_date ON business_agent.fact_purchases USING btree (purchase_date);
CREATE INDEX IF NOT EXISTS idx_purchases_product ON business_agent.fact_purchases USING btree (product_id);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.fact_purchases;

SELECT * FROM business_agent.fact_purchases LIMIT 10;
