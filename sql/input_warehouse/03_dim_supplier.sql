-- =====================================================================
-- Table   : business_agent.dim_supplier
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Manufacturers (source manufacturer_id). Names, country and terms are not in the source: empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 5,282
-- Create order: 3 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.dim_supplier (
    supplier_id INTEGER NOT NULL,
    supplier_code character varying(20) NOT NULL,
    supplier_name character varying(150),
    country character varying(50),
    default_lead_time_days SMALLINT,
    payment_terms_days SMALLINT,
    is_active BOOLEAN,
    CONSTRAINT dim_supplier_pkey PRIMARY KEY (supplier_id),
    CONSTRAINT dim_supplier_supplier_code_key UNIQUE (supplier_code)
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.dim_supplier;

SELECT * FROM business_agent.dim_supplier LIMIT 10;
