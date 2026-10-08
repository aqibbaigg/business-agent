-- =====================================================================
-- Table   : business_agent.dim_location
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Stores (source store_id). The source has no store geography, so emirate/city/region are empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 433
-- Create order: 2 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.dim_location (
    location_id INTEGER NOT NULL,
    store_code character varying(20) NOT NULL,
    emirate character varying(50),
    city character varying(50),
    region_type character varying(30),
    CONSTRAINT dim_location_pkey PRIMARY KEY (location_id)
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.dim_location;

SELECT * FROM business_agent.dim_location LIMIT 10;
