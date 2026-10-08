-- =====================================================================
-- Table   : business_agent.fact_sales_items
-- Block   : INPUT (warehouse / system of record)
-- Purpose : Sale lines: one row per product in a basket - quantity, shelf price, real discounts, net sales, and the labeled cost/profit ESTIMATE. Real cost/profit columns are empty.
-- Filled by: scripts/build_from_complete_journey.py
-- Rows at generation: 1,440,599
-- Create order: 7 of 10 (dimension tables before fact tables, because of foreign keys)
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS business_agent;

CREATE TABLE IF NOT EXISTS business_agent.fact_sales_items (
    sales_item_id BIGINT NOT NULL,
    transaction_id character varying(20) NOT NULL,
    product_id INTEGER NOT NULL,
    quantity numeric(12,2) NOT NULL,
    unit_price numeric(12,4) NOT NULL,
    discount_pct numeric(5,2) NOT NULL DEFAULT 0,
    net_sales numeric(14,2) NOT NULL,
    unit_cost numeric(12,4),
    gross_profit numeric(14,2),
    gross_amount numeric(14,2) NOT NULL,
    retailer_discount_amount numeric(14,2) NOT NULL,
    retail_disc numeric(14,2) NOT NULL,
    coupon_match_disc numeric(14,2) NOT NULL,
    coupon_disc numeric(14,2) NOT NULL,
    estimated_max_unit_cost numeric(12,4),
    estimated_max_line_cost numeric(14,2),
    estimated_min_gross_profit numeric(14,2),
    CONSTRAINT fact_sales_items_pkey PRIMARY KEY (sales_item_id),
    CONSTRAINT fact_sales_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES business_agent.dim_product(product_id),
    CONSTRAINT fact_sales_items_transaction_id_fkey FOREIGN KEY (transaction_id) REFERENCES business_agent.fact_sales(transaction_id),
    CONSTRAINT fact_sales_items_check CHECK ((abs(((gross_amount - retailer_discount_amount) - net_sales)) <= 0.011)),
    CONSTRAINT fact_sales_items_check1 CHECK ((abs(((retailer_discount_amount - retail_disc) - coupon_match_disc)) <= 0.011)),
    CONSTRAINT fact_sales_items_check2 CHECK ((((estimated_max_unit_cost IS NULL) = (estimated_max_line_cost IS NULL)) AND ((estimated_max_line_cost IS NULL) = (estimated_min_gross_profit IS NULL)))),
    CONSTRAINT fact_sales_items_check3 CHECK (((estimated_min_gross_profit IS NULL) OR (abs(((net_sales - estimated_max_line_cost) - estimated_min_gross_profit)) <= 0.011))),
    CONSTRAINT fact_sales_items_discount_pct_check CHECK (((discount_pct >= (0)::numeric) AND (discount_pct <= (100)::numeric))),
    CONSTRAINT fact_sales_items_net_sales_check CHECK ((net_sales > (0)::numeric)),
    CONSTRAINT fact_sales_items_quantity_check CHECK ((quantity > (0)::numeric)),
    CONSTRAINT fact_sales_items_retailer_discount_amount_check CHECK ((retailer_discount_amount >= (0)::numeric)),
    CONSTRAINT fact_sales_items_unit_price_check CHECK ((unit_price > (0)::numeric))
);

CREATE INDEX IF NOT EXISTS idx_sales_items_product ON business_agent.fact_sales_items USING btree (product_id);
CREATE INDEX IF NOT EXISTS idx_sales_items_txn ON business_agent.fact_sales_items USING btree (transaction_id);

-- ---------------------------------------------------------------------
-- Handy queries
-- ---------------------------------------------------------------------
SELECT COUNT(*) FROM business_agent.fact_sales_items;

SELECT * FROM business_agent.fact_sales_items LIMIT 10;

-- Revenue, discount and estimated minimum profit by product
SELECT p.product_name, SUM(i.net_sales) AS revenue, SUM(i.retailer_discount_amount) AS discount,
       SUM(i.estimated_min_gross_profit) AS est_min_profit
FROM business_agent.fact_sales_items i JOIN business_agent.dim_product p USING (product_id)
GROUP BY 1 ORDER BY 2 DESC LIMIT 10;

-- Sync check (should return 0): net sales - estimated cost = estimated minimum profit
SELECT COUNT(*) FROM business_agent.fact_sales_items
WHERE estimated_max_unit_cost IS NOT NULL
  AND ABS(net_sales - estimated_max_line_cost - estimated_min_gross_profit) > 0.011;
