-- =====================================================================
-- Business Agent — Data Warehouse Schema
-- Star schema: dim_* (master data) + fact_* (transactional data)
-- Target: PostgreSQL 13+
--
-- Source data: dunnhumby / 84.51° "The Complete Journey" (one source,
-- nothing simulated). Loaded by scripts/build_from_complete_journey.py.
--
-- Column conventions
--   * Columns the source doesn't have are kept for the project schema but
--     are NULLABLE and left empty (no placeholder values).
--   * Real cost does not exist in the source. The real-cost columns
--     (standard_cost, unit_cost, gross_profit, total_cost,
--     total_gross_profit) stay NULL and are reserved for real cost data.
--   * A clearly labeled ESTIMATE lives in separate columns whose names
--     start with "estimated_": a per-product cost ceiling and the minimum
--     gross profit it implies ("profit was at least this much").
--   * CHECK constraints make PostgreSQL itself reject rows whose money
--     values are out of sync (see the fact tables).
-- =====================================================================

DROP SCHEMA IF EXISTS business_agent CASCADE;
CREATE SCHEMA business_agent;
SET search_path TO business_agent;

-- ---------------------------------------------------------------------
-- DIMENSION TABLES
-- ---------------------------------------------------------------------

CREATE TABLE dim_date (
    date_key        DATE PRIMARY KEY,
    year            SMALLINT NOT NULL,
    quarter         SMALLINT NOT NULL,
    month           SMALLINT NOT NULL,
    month_name      VARCHAR(20) NOT NULL,
    week_of_year    SMALLINT NOT NULL,
    day_of_week     SMALLINT NOT NULL,
    day_name        VARCHAR(20) NOT NULL,
    is_weekend      BOOLEAN NOT NULL
);

CREATE TABLE dim_location (
    location_id     INT PRIMARY KEY,           -- source store_id
    store_code      VARCHAR(20) NOT NULL,
    emirate         VARCHAR(50),               -- no store geography in source: empty
    city            VARCHAR(50),               -- empty
    region_type     VARCHAR(30)                -- empty
);

CREATE TABLE dim_supplier (
    supplier_id         INT PRIMARY KEY,       -- source manufacturer_id
    supplier_code       VARCHAR(20) UNIQUE NOT NULL,
    supplier_name       VARCHAR(150),          -- not in source: empty
    country             VARCHAR(50),
    default_lead_time_days SMALLINT,
    payment_terms_days  SMALLINT,
    is_active           BOOLEAN
);

CREATE TABLE dim_product (
    product_id          INT PRIMARY KEY,
    sku                 VARCHAR(30) UNIQUE NOT NULL,
    product_name        VARCHAR(150),          -- source product_type (a few blank in source)
    category            VARCHAR(50) NOT NULL,  -- source department
    sub_category        VARCHAR(50),           -- source product_category
    brand               VARCHAR(20),           -- National / Private
    unit_of_measure     VARCHAR(20),           -- source package_size (often blank in source)
    primary_supplier_id INT REFERENCES dim_supplier(supplier_id),
    standard_cost       NUMERIC(12,4),         -- REAL cost only; empty (no cost in source)
    list_price          NUMERIC(12,4) NOT NULL CHECK (list_price > 0),
    min_order_qty       INT,
    is_active           BOOLEAN,
    cost_estimate_lines INT NOT NULL,          -- sales lines the estimate is based on
    estimated_max_unit_cost  NUMERIC(12,4) CHECK (estimated_max_unit_cost > 0),
    estimated_min_margin_pct NUMERIC(7,2)
);

CREATE TABLE dim_customer (
    customer_id         INT PRIMARY KEY,       -- source household_id
    customer_code       VARCHAR(20) UNIQUE NOT NULL,
    customer_name       VARCHAR(150),          -- anonymized source: empty
    customer_segment    VARCHAR(30) NOT NULL,  -- spend tier from full-year spend (reference only)
    location_id         INT REFERENCES dim_location(location_id),
    onboarding_date     DATE NOT NULL,         -- first purchase seen in the data
    credit_terms_days   SMALLINT,
    is_active           BOOLEAN,
    sales_rep           VARCHAR(100),
    annual_net_spend    NUMERIC(14,2) NOT NULL,
    age                 VARCHAR(20),           -- demographics: only ~1/3 of households have them
    income              VARCHAR(20),
    home_ownership      VARCHAR(30),
    marital_status      VARCHAR(20),
    household_size      VARCHAR(10),
    household_comp      VARCHAR(30),
    kids_count          VARCHAR(10)
);

-- ---------------------------------------------------------------------
-- FACT TABLES
-- ---------------------------------------------------------------------

CREATE TABLE fact_sales (
    transaction_id      VARCHAR(20) PRIMARY KEY,   -- source basket_id
    transaction_date    DATE NOT NULL REFERENCES dim_date(date_key),
    transaction_timestamp TIMESTAMP NOT NULL,
    customer_id         INT NOT NULL REFERENCES dim_customer(customer_id),
    location_id         INT REFERENCES dim_location(location_id),
    total_gross_amount  NUMERIC(14,2) NOT NULL,
    total_discount      NUMERIC(14,2) NOT NULL DEFAULT 0,
    total_net_amount    NUMERIC(14,2) NOT NULL,
    total_cost          NUMERIC(14,2),             -- REAL cost only; empty
    total_gross_profit  NUMERIC(14,2),             -- REAL profit only; empty
    payment_status      VARCHAR(20),               -- not in source: empty
    manufacturer_coupon_total   NUMERIC(14,2) NOT NULL,
    estimate_covered_net_sales  NUMERIC(14,2) NOT NULL,  -- net sales of lines that have a cost estimate
    estimated_max_total_cost    NUMERIC(14,2),
    estimated_min_gross_profit  NUMERIC(14,2),
    cost_coverage_pct           NUMERIC(7,2) NOT NULL,
    CHECK (total_gross_amount >= 0 AND total_discount >= 0 AND total_net_amount > 0),
    CHECK (ABS(total_gross_amount - total_discount - total_net_amount) <= 0.02),
    CHECK (estimate_covered_net_sales <= total_net_amount + 0.01),
    CHECK ((estimated_max_total_cost IS NULL) = (estimated_min_gross_profit IS NULL)),
    CHECK (estimated_min_gross_profit IS NULL OR
           ABS(estimate_covered_net_sales - estimated_max_total_cost - estimated_min_gross_profit) <= 0.02)
);

CREATE TABLE fact_sales_items (
    sales_item_id       BIGINT PRIMARY KEY,
    transaction_id      VARCHAR(20) NOT NULL REFERENCES fact_sales(transaction_id),
    product_id          INT NOT NULL REFERENCES dim_product(product_id),
    quantity            NUMERIC(12,2) NOT NULL CHECK (quantity > 0),
    unit_price          NUMERIC(12,4) NOT NULL CHECK (unit_price > 0),   -- shelf price per unit
    discount_pct        NUMERIC(5,2) NOT NULL DEFAULT 0 CHECK (discount_pct BETWEEN 0 AND 100),
    net_sales           NUMERIC(14,2) NOT NULL CHECK (net_sales > 0),
    unit_cost           NUMERIC(12,4),             -- REAL cost only; empty
    gross_profit        NUMERIC(14,2),             -- REAL profit only; empty
    gross_amount        NUMERIC(14,2) NOT NULL,    -- quantity x shelf price
    retailer_discount_amount NUMERIC(14,2) NOT NULL CHECK (retailer_discount_amount >= 0),
    retail_disc         NUMERIC(14,2) NOT NULL,    -- loyalty-card discount (source)
    coupon_match_disc   NUMERIC(14,2) NOT NULL,    -- retailer coupon match (source)
    coupon_disc         NUMERIC(14,2) NOT NULL,    -- manufacturer coupon, reimbursed (source)
    estimated_max_unit_cost    NUMERIC(12,4),
    estimated_max_line_cost    NUMERIC(14,2),
    estimated_min_gross_profit NUMERIC(14,2),
    CHECK (ABS(gross_amount - retailer_discount_amount - net_sales) <= 0.011),
    CHECK (ABS(retailer_discount_amount - retail_disc - coupon_match_disc) <= 0.011),
    CHECK ((estimated_max_unit_cost IS NULL) = (estimated_max_line_cost IS NULL)
           AND (estimated_max_line_cost IS NULL) = (estimated_min_gross_profit IS NULL)),
    CHECK (estimated_min_gross_profit IS NULL OR
           ABS(net_sales - estimated_max_line_cost - estimated_min_gross_profit) <= 0.011)
);

-- The source has no purchase orders, stock counts or expenses. These tables
-- are kept for the schema but hold no rows.

CREATE TABLE fact_purchases (
    purchase_id         VARCHAR(20) PRIMARY KEY,
    purchase_date       DATE NOT NULL REFERENCES dim_date(date_key),
    supplier_id         INT NOT NULL REFERENCES dim_supplier(supplier_id),
    product_id          INT NOT NULL REFERENCES dim_product(product_id),
    quantity            NUMERIC(12,2) NOT NULL,
    purchase_cost       NUMERIC(14,2) NOT NULL,
    order_date          DATE NOT NULL,
    expected_delivery_date DATE,
    actual_delivery_date   DATE,
    lead_time_days      SMALLINT
);

CREATE TABLE fact_inventory (
    inventory_snapshot_id BIGSERIAL PRIMARY KEY,
    snapshot_date        DATE NOT NULL REFERENCES dim_date(date_key),
    product_id           INT NOT NULL REFERENCES dim_product(product_id),
    inventory_qty        NUMERIC(12,2) NOT NULL,
    inventory_value      NUMERIC(14,2) NOT NULL,
    days_since_last_sale INT
);

CREATE TABLE fact_expenses (
    expense_id           SERIAL PRIMARY KEY,
    expense_date         DATE NOT NULL REFERENCES dim_date(date_key),
    expense_category     VARCHAR(50) NOT NULL,
    amount               NUMERIC(14,2) NOT NULL,
    location_id          INT REFERENCES dim_location(location_id)
);

-- Optional source: in-store promotions, one row per product and Monday week in which the
-- product was on display or in the weekly mailer in at least one store. Promotions are
-- planned ahead, so the demand forecast may use them. Empty when a dataset has none.
CREATE TABLE fact_promotions_weekly (
    product_id           INT NOT NULL REFERENCES dim_product(product_id),
    week_start           DATE NOT NULL,                  -- Monday of the week
    display_stores       INT NOT NULL CHECK (display_stores >= 0),   -- stores with the product on display
    mailer_stores        INT NOT NULL CHECK (mailer_stores >= 0),    -- stores with the product in the mailer
    PRIMARY KEY (product_id, week_start),
    CHECK (display_stores + mailer_stores > 0)
);

-- ---------------------------------------------------------------------
-- INDEXES for common analytical query patterns
-- ---------------------------------------------------------------------

CREATE INDEX idx_sales_date ON fact_sales(transaction_date);
CREATE INDEX idx_sales_customer ON fact_sales(customer_id);
CREATE INDEX idx_sales_items_txn ON fact_sales_items(transaction_id);
CREATE INDEX idx_sales_items_product ON fact_sales_items(product_id);
CREATE INDEX idx_product_category ON dim_product(category);
CREATE INDEX idx_purchases_date ON fact_purchases(purchase_date);
CREATE INDEX idx_purchases_product ON fact_purchases(product_id);
CREATE INDEX idx_inventory_date ON fact_inventory(snapshot_date);
CREATE INDEX idx_inventory_product ON fact_inventory(product_id);
