-- ============================================================================
-- Smart Retail Intelligence Engine — Star Schema DDL Migration
-- Migration:  001_star_schema.sql
-- Target:     Supabase PostgreSQL (project: nirzuqphjexfwvamobuc)
-- Purpose:    Create the retail data warehouse star schema for OLAP (Phase 6)
--
-- Star Schema Tables:
--   dim_date      — Date / time dimension (calendar attributes)
--   dim_customer  — Customer dimension (RFM-ready)
--   dim_product   — Product / SKU dimension
--   dim_geography — Country / region dimension
--   fact_sales    — Central fact table (grain: invoice line item)
--
-- Design Decisions:
--   * All dimension PKs are surrogate integers (SERIAL) for join performance.
--   * Natural keys are preserved as UNIQUE constraints for idempotent upserts.
--   * fact_sales uses a composite UNIQUE on (invoice_no, product_key, date_key)
--     to allow safe idempotent bulk loads via ON CONFLICT DO NOTHING.
--   * Numeric measures stored as NUMERIC(12,4) for financial precision.
--   * All tables include etl_loaded_at for lineage tracking.
--   * Run this script once; it is fully idempotent (CREATE TABLE IF NOT EXISTS).
-- ============================================================================

-- 1. Dimension: Date
CREATE TABLE IF NOT EXISTS dim_date (
    date_key        SERIAL          PRIMARY KEY,
    full_date       DATE            NOT NULL UNIQUE,
    day_of_week     SMALLINT        NOT NULL,
    day_name        VARCHAR(10)     NOT NULL,
    day_of_month    SMALLINT        NOT NULL,
    week_of_year    SMALLINT        NOT NULL,
    month_number    SMALLINT        NOT NULL,
    month_name      VARCHAR(10)     NOT NULL,
    quarter         SMALLINT        NOT NULL,
    year            SMALLINT        NOT NULL,
    is_weekend      BOOLEAN         NOT NULL DEFAULT FALSE,
    etl_loaded_at   TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

-- 2. Dimension: Customer
CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key    SERIAL          PRIMARY KEY,
    customer_id     VARCHAR(50)     NOT NULL UNIQUE,
    is_guest        BOOLEAN         NOT NULL DEFAULT FALSE,
    country         VARCHAR(100),
    first_seen_date DATE,
    last_seen_date  DATE,
    etl_loaded_at   TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

-- 3. Dimension: Product
CREATE TABLE IF NOT EXISTS dim_product (
    product_key     SERIAL          PRIMARY KEY,
    stock_code      VARCHAR(50)     NOT NULL UNIQUE,
    description     TEXT,
    category        VARCHAR(100),
    etl_loaded_at   TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

-- 4. Dimension: Geography
CREATE TABLE IF NOT EXISTS dim_geography (
    geography_key   SERIAL          PRIMARY KEY,
    country         VARCHAR(100)    NOT NULL UNIQUE,
    region          VARCHAR(100),
    etl_loaded_at   TIMESTAMPTZ     NOT NULL DEFAULT NOW()
);

-- 5. Fact Table: Sales (grain = invoice line item)
CREATE TABLE IF NOT EXISTS fact_sales (
    fact_id         BIGSERIAL       PRIMARY KEY,
    date_key        INT             NOT NULL REFERENCES dim_date(date_key),
    customer_key    INT             NOT NULL REFERENCES dim_customer(customer_key),
    product_key     INT             NOT NULL REFERENCES dim_product(product_key),
    geography_key   INT             NOT NULL REFERENCES dim_geography(geography_key),
    invoice_no      VARCHAR(50)     NOT NULL,
    quantity        NUMERIC(12,4)   NOT NULL,
    unit_price      NUMERIC(12,4)   NOT NULL,
    total_revenue   NUMERIC(12,4)   NOT NULL,
    dataset_id      VARCHAR(100),
    etl_loaded_at   TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    UNIQUE (invoice_no, product_key, date_key)
);

-- 6. Performance Indexes
CREATE INDEX IF NOT EXISTS idx_fact_sales_date_key        ON fact_sales(date_key);
CREATE INDEX IF NOT EXISTS idx_fact_sales_customer_key    ON fact_sales(customer_key);
CREATE INDEX IF NOT EXISTS idx_fact_sales_product_key     ON fact_sales(product_key);
CREATE INDEX IF NOT EXISTS idx_fact_sales_geography_key   ON fact_sales(geography_key);
CREATE INDEX IF NOT EXISTS idx_fact_sales_invoice_no      ON fact_sales(invoice_no);
CREATE INDEX IF NOT EXISTS idx_dim_date_full_date         ON dim_date(full_date);
CREATE INDEX IF NOT EXISTS idx_dim_date_year_month        ON dim_date(year, month_number);
