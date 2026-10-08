-- =====================================================================
-- Table   : business_agent.fact_sales
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Baskets: one row per shopping trip with gross, discount and net totals, plus estimated cost and minimum profit on the covered revenue. Real cost/profit columns are empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 140,909
-- Create order: 6 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_sales (
    transaction_id character varying(20) NOT NULL,
    transaction_date DATE NOT NULL,
    transaction_timestamp TIMESTAMP NOT NULL,
    customer_id INTEGER NOT NULL,
    location_id INTEGER,
    total_gross_amount numeric(14,2) NOT NULL,
    total_discount numeric(14,2) NOT NULL DEFAULT 0,
    total_net_amount numeric(14,2) NOT NULL,
    total_cost numeric(14,2),
    total_gross_profit numeric(14,2),
    payment_status character varying(20),
    manufacturer_coupon_total numeric(14,2) NOT NULL,
    estimate_covered_net_sales numeric(14,2) NOT NULL,
    estimated_max_total_cost numeric(14,2),
    estimated_min_gross_profit numeric(14,2),
    cost_coverage_pct numeric(7,2) NOT NULL,
    CONSTRAINT fact_sales_pkey PRIMARY KEY (transaction_id),
    CONSTRAINT fact_sales_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES business_agent.dim_customer(customer_id),
    CONSTRAINT fact_sales_location_id_fkey FOREIGN KEY (location_id) REFERENCES business_agent.dim_location(location_id),
    CONSTRAINT fact_sales_transaction_date_fkey FOREIGN KEY (transaction_date) REFERENCES business_agent.dim_date(date_key),
    CONSTRAINT fact_sales_check CHECK (((total_gross_amount >= (0)::numeric) AND (total_discount >= (0)::numeric) AND (total_net_amount > (0)::numeric))),
    CONSTRAINT fact_sales_check1 CHECK ((abs(((total_gross_amount - total_discount) - total_net_amount)) <= 0.02)),
    CONSTRAINT fact_sales_check2 CHECK ((estimate_covered_net_sales <= (total_net_amount + 0.01))),
    CONSTRAINT fact_sales_check3 CHECK (((estimated_max_total_cost IS NULL) = (estimated_min_gross_profit IS NULL))),
    CONSTRAINT fact_sales_check4 CHECK (((estimated_min_gross_profit IS NULL) OR (abs(((estimate_covered_net_sales - estimated_max_total_cost) - estimated_min_gross_profit)) <= 0.02)))
);

CREATE INDEX IF NOT EXISTS idx_sales_customer ON business_agent.fact_sales USING btree (customer_id);
CREATE INDEX IF NOT EXISTS idx_sales_date ON business_agent.fact_sales USING btree (transaction_date);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.fact_sales;

SELECT * FROM business_agent.fact_sales LIMIT 10;

-- Monthly revenue, discount and estimated minimum margin
SELECT date_trunc('month', transaction_date) AS month, SUM(total_net_amount) AS revenue,
       ROUND(SUM(total_discount) / SUM(total_gross_amount) * 100, 2) AS discount_rate_pct,
       ROUND(SUM(estimated_min_gross_profit) / SUM(estimate_covered_net_sales) * 100, 2) AS est_min_margin_pct
FROM business_agent.fact_sales GROUP BY 1 ORDER BY 1;

-- Sync check (should return 0): basket totals vs. gross - discount = net
SELECT COUNT(*) FROM business_agent.fact_sales
WHERE ABS(total_gross_amount - total_discount - total_net_amount) > 0.02;
