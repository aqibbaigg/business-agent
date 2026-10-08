-- =====================================================================
-- Table   : business_agent.dim_product
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Products: type, department (category), sub-category, brand, list price, and the labeled cost-ceiling ESTIMATE. standard_cost is empty (no real cost in source).
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 68,061
-- Create order: 4 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.dim_product (
    product_id INTEGER NOT NULL,
    sku character varying(30) NOT NULL,
    product_name character varying(150),
    category character varying(50) NOT NULL,
    sub_category character varying(50),
    brand character varying(20),
    unit_of_measure character varying(20),
    primary_supplier_id INTEGER,
    standard_cost numeric(12,4),
    list_price numeric(12,4) NOT NULL,
    min_order_qty INTEGER,
    is_active BOOLEAN,
    cost_estimate_lines INTEGER NOT NULL,
    estimated_max_unit_cost numeric(12,4),
    estimated_min_margin_pct numeric(7,2),
    CONSTRAINT dim_product_pkey PRIMARY KEY (product_id),
    CONSTRAINT dim_product_sku_key UNIQUE (sku),
    CONSTRAINT dim_product_primary_supplier_id_fkey FOREIGN KEY (primary_supplier_id) REFERENCES business_agent.dim_supplier(supplier_id),
    CONSTRAINT dim_product_estimated_max_unit_cost_check CHECK ((estimated_max_unit_cost > (0)::numeric)),
    CONSTRAINT dim_product_list_price_check CHECK ((list_price > (0)::numeric))
);

CREATE INDEX IF NOT EXISTS idx_product_category ON business_agent.dim_product USING btree (category);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.dim_product;

SELECT * FROM business_agent.dim_product LIMIT 10;

-- Products per category
SELECT category, COUNT(*) FROM business_agent.dim_product GROUP BY 1 ORDER BY 2 DESC;

-- Cost-estimate coverage per category
SELECT category, COUNT(*) AS products, COUNT(estimated_max_unit_cost) AS with_estimate,
       ROUND(AVG(estimated_min_margin_pct), 1) AS avg_est_min_margin_pct
FROM business_agent.dim_product GROUP BY 1 ORDER BY 2 DESC;
