-- ============================================================================
-- Smart Retail Intelligence — per-dataset DuckDB warehouse, schema version 1
-- ============================================================================
-- Applied by src/ingestion/pipeline.py to a *new* database file for every
-- dataset version (data/datasets/<dataset_id>/warehouse/v<N>.duckdb). A version
-- is published only after every statement and every verification check succeeds,
-- so readers never observe a partially built warehouse.
--
-- Grain of fact_sales: exactly one row per accepted source CSV record
-- (source_record_no is the 1-based data-record number in the raw upload).
-- Natural identifiers (invoice_no, stock_code, customer_id) are VARCHAR so that
-- leading zeros and alphanumeric codes are preserved.
-- Unknown members (key 0) stand for "not supplied"; they never carry a natural key.
-- ============================================================================

CREATE TABLE meta_dataset (
    key   VARCHAR PRIMARY KEY,
    value VARCHAR NOT NULL
);

CREATE TABLE meta_source_columns (
    column_index    INTEGER PRIMARY KEY,
    source_name     VARCHAR NOT NULL,
    normalized_name VARCHAR NOT NULL,
    role            VARCHAR
);

-- Continuous calendar from the first to the last transaction date.
CREATE TABLE dim_date (
    date_key        INTEGER PRIMARY KEY,               -- YYYYMMDD
    full_date       DATE    NOT NULL UNIQUE,
    year            INTEGER NOT NULL,
    quarter         INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month           INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name      VARCHAR NOT NULL,
    day             INTEGER NOT NULL CHECK (day BETWEEN 1 AND 31),
    day_of_week     VARCHAR NOT NULL,                  -- Monday .. Sunday
    iso_day_of_week INTEGER NOT NULL CHECK (iso_day_of_week BETWEEN 1 AND 7),
    iso_week        INTEGER NOT NULL CHECK (iso_week BETWEEN 1 AND 53),
    is_weekend      BOOLEAN NOT NULL,
    year_month      VARCHAR NOT NULL,                  -- YYYY-MM
    year_quarter    VARCHAR NOT NULL,                  -- YYYY-Qn
    has_sales       BOOLEAN NOT NULL,
    CHECK (date_key = year * 10000 + month * 100 + day)
);

-- One row per stock code. product_description = most frequent non-empty line
-- description; ties -> most recently used; then lexicographically smallest.
CREATE TABLE dim_product (
    product_key          INTEGER PRIMARY KEY,
    stock_code           VARCHAR NOT NULL UNIQUE,
    product_description  VARCHAR,
    description_variants INTEGER NOT NULL CHECK (description_variants >= 0),
    category             VARCHAR,
    is_service_code      BOOLEAN NOT NULL
);

CREATE TABLE dim_customer (
    customer_key   INTEGER PRIMARY KEY,
    customer_id    VARCHAR UNIQUE,
    customer_label VARCHAR NOT NULL,
    is_unknown     BOOLEAN NOT NULL,
    CHECK ((is_unknown AND customer_key = 0 AND customer_id IS NULL)
        OR (NOT is_unknown AND customer_key > 0 AND customer_id IS NOT NULL))
);

CREATE TABLE dim_geography (
    geography_key INTEGER PRIMARY KEY,
    country       VARCHAR UNIQUE,
    country_name  VARCHAR NOT NULL,
    is_unknown    BOOLEAN NOT NULL,
    CHECK ((is_unknown AND geography_key = 0 AND country IS NULL)
        OR (NOT is_unknown AND geography_key > 0 AND country IS NOT NULL))
);

CREATE TABLE fact_sales (
    sales_key        BIGINT  PRIMARY KEY,
    source_record_no BIGINT  NOT NULL UNIQUE,
    source_line_no   BIGINT  NOT NULL,
    invoice_no       VARCHAR NOT NULL,
    date_key         INTEGER NOT NULL REFERENCES dim_date (date_key),
    product_key      INTEGER NOT NULL REFERENCES dim_product (product_key),
    customer_key     INTEGER NOT NULL REFERENCES dim_customer (customer_key),
    geography_key    INTEGER NOT NULL REFERENCES dim_geography (geography_key),
    invoice_date     TIMESTAMP NOT NULL,
    quantity         DECIMAL(18, 4) NOT NULL,
    unit_price       DECIMAL(18, 6),                   -- NULL only when revenue was supplied without a price
    total_revenue    DECIMAL(18, 6) NOT NULL,          -- line revenue = quantity x unit_price (or supplied)
    supplied_revenue DECIMAL(18, 6),                   -- revenue column as supplied, for reconciliation
    line_description VARCHAR,                          -- description exactly as on this line (trimmed)
    is_cancellation  BOOLEAN NOT NULL
);

-- Lineage: the outcome of every data record of the raw upload, exactly once.
CREATE TABLE audit_row_outcome (
    record_no BIGINT  PRIMARY KEY,
    line_no   BIGINT  NOT NULL,
    outcome   VARCHAR NOT NULL CHECK (outcome IN ('loaded', 'rejected', 'excluded')),
    reason    VARCHAR,
    CHECK ((outcome = 'loaded' AND reason IS NULL) OR (outcome <> 'loaded' AND reason IS NOT NULL))
);

-- Up to N example records per rejection reason / exclusion rule / warning, with raw values.
CREATE TABLE audit_issue_sample (
    kind       VARCHAR NOT NULL CHECK (kind IN ('rejected', 'excluded', 'warning')),
    code       VARCHAR NOT NULL,
    record_no  BIGINT  NOT NULL,
    line_no    BIGINT  NOT NULL,
    raw_values VARCHAR NOT NULL                        -- JSON array of the raw field values
);

-- Flat transaction-line view consumed by the pandas analytics engines.
CREATE VIEW v_sales_flat AS
SELECT
    f.sales_key,
    f.source_record_no,
    f.invoice_no,
    p.stock_code,
    f.line_description   AS description,
    p.product_description AS product_name,
    p.category,
    f.quantity,
    f.invoice_date,
    f.unit_price,
    f.total_revenue,
    c.customer_id,
    g.country,
    f.is_cancellation
FROM fact_sales f
JOIN dim_product   p ON p.product_key   = f.product_key
JOIN dim_customer  c ON c.customer_key  = f.customer_key
JOIN dim_geography g ON g.geography_key = f.geography_key;
