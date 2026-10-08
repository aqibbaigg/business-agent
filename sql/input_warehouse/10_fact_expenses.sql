-- =====================================================================
-- Table   : business_agent.fact_expenses
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Expenses. The source has none, so this table is empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 0
-- Create order: 10 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_expenses (
    expense_id SERIAL NOT NULL,
    expense_date DATE NOT NULL,
    expense_category character varying(50) NOT NULL,
    amount numeric(14,2) NOT NULL,
    location_id INTEGER,
    CONSTRAINT fact_expenses_pkey PRIMARY KEY (expense_id),
    CONSTRAINT fact_expenses_expense_date_fkey FOREIGN KEY (expense_date) REFERENCES business_agent.dim_date(date_key),
    CONSTRAINT fact_expenses_location_id_fkey FOREIGN KEY (location_id) REFERENCES business_agent.dim_location(location_id)
);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.fact_expenses;

SELECT * FROM business_agent.fact_expenses LIMIT 10;
