-- =====================================================================
-- Table   : business_agent.dim_customer
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Households: code, spend tier (from full-year spend, reference only), usual store, first purchase seen, demographics (about 1/3 of households).
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 2,467
-- Create order: 5 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.dim_customer (
    customer_id INTEGER NOT NULL,
    customer_code character varying(20) NOT NULL,
    customer_name character varying(150),
    customer_segment character varying(30) NOT NULL,
    location_id INTEGER,
    onboarding_date DATE NOT NULL,
    credit_terms_days SMALLINT,
    is_active BOOLEAN,
    sales_rep character varying(100),
    annual_net_spend numeric(14,2) NOT NULL,
    age character varying(20),
    income character varying(20),
    home_ownership character varying(30),
    marital_status character varying(20),
    household_size character varying(10),
    household_comp character varying(30),
    kids_count character varying(10),
    CONSTRAINT dim_customer_pkey PRIMARY KEY (customer_id),
    CONSTRAINT dim_customer_customer_code_key UNIQUE (customer_code),
    CONSTRAINT dim_customer_location_id_fkey FOREIGN KEY (location_id) REFERENCES business_agent.dim_location(location_id)
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.dim_customer;

SELECT * FROM business_agent.dim_customer LIMIT 10;

-- Customers per spend tier
SELECT customer_segment, COUNT(*) FROM business_agent.dim_customer GROUP BY 1 ORDER BY 2 DESC;
