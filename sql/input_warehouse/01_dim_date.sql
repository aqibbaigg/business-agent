-- =====================================================================
-- Table   : business_agent.dim_date
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Calendar: one row per day (2017-01-01 to 2018-01-01), with month, week and weekend flag.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 366
-- Create order: 1 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.dim_date (
    date_key DATE NOT NULL,
    year SMALLINT NOT NULL,
    quarter SMALLINT NOT NULL,
    month SMALLINT NOT NULL,
    month_name character varying(20) NOT NULL,
    week_of_year SMALLINT NOT NULL,
    day_of_week SMALLINT NOT NULL,
    day_name character varying(20) NOT NULL,
    is_weekend BOOLEAN NOT NULL,
    CONSTRAINT dim_date_pkey PRIMARY KEY (date_key)
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.dim_date;

SELECT * FROM business_agent.dim_date LIMIT 10;
