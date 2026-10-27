# Smart Retail Intelligence Engine — Implementation Stages (5-Stage Blueprint)

**Document Version:** 2.0.0  
**Project:** Smart Retail Intelligence Engine  
**Domain:** End-to-End Retail Data Warehousing, Multi-Dimensional OLAP, and Commercial Data Mining  
**Target Architecture:** FastAPI + DuckDB Columnar Warehouse + PostgreSQL / Supabase Star Schema + Three.js WebGL  
**Scope:** Actionable, 5-Stage Step-by-Step Implementation and Delivery Blueprint  

---

## Executive Overview: The 5-Stage Delivery Pipeline

The Smart Retail Intelligence Engine is organized into **five discrete, executable, and testable stages**. Each stage has clear input prerequisites, modular deliverables, mathematical/architectural specifications, and automated verification criteria.

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                       5-STAGE IMPLEMENTATION ROADMAP                        │
└─────────────────────────────────────────────────────────────────────────────┘

 ┌───────────────────────────────────────────────────────────────────────────┐
 │ STAGE 1: Data Ingestion, Profiling & 11-Step Preprocessing Pipeline       │
 │ - Multi-format & multi-encoding ingestion (DatasetLoader)                 │
 │ - Column role discovery & 13-workload feasibility (SuitabilityEvaluator)  │
 │ - 11-step reproducible cleaning, non-destructive IQR outlier profiling    │
 │ - Before-vs-After Data Quality & Preprocessing Audit Dashboard            │
 └─────────────────────────────────────┬─────────────────────────────────────┘
                                       │
                                       ▼
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ STAGE 2: Dimensional Star Schema Modeling & Warehouse ETL                 │
 │ - Kimball star schema design: dim_date, dim_product, dim_customer,       │
 │   dim_geography, and fact_sales at line-item grain                       │
 │ - PostgreSQL / Supabase DDL migrations with surrogate keys & constraints  │
 │ - Embedded local columnar warehouse storage using DuckDB                  │
 │ - Idempotent bulk ETL loader with transaction atomicity                   │
 └─────────────────────────────────────┬─────────────────────────────────────┘
                                       │
                                       ▼
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ STAGE 3: Multi-Dimensional OLAP Engine & ANSI SQL Compiler                │
 │ - Analytical dimension hierarchies (Time, Geography, Product)            │
 │ - Dynamic ANSI SQL compiler: GROUP BY ROLLUP, CUBE, GROUPING SETS         │
 │ - OLAP operations: Roll-up, Drill-down, Slice, Dice, 2D Pivot matrix      │
 │ - Multi-level financial invariant check: Penny-level exact reconciliation │
 └─────────────────────────────────────┬─────────────────────────────────────┘
                                       │
                                       ▼
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ STAGE 4: Advanced Retail Data Mining & Machine Learning Layer             │
 │ - Exploratory Data Analysis (EDA) & mathematically verified AOV           │
 │ - Log-transformed, standardized K-Means RFM segmentation (k=4)            │
 │ - 30-day temporal repeat-purchase predictive ML (zero lookahead leakage)  │
 │ - Apriori Market Basket Association Rule Mining & Cross-Sell Recommender  │
 └─────────────────────────────────────┬─────────────────────────────────────┘
                                       │
                                       ▼
 ┌───────────────────────────────────────────────────────────────────────────┐
 │ STAGE 5: Web Application, Interactive 3D WebGL Cube & Production Launch   │
 │ - Unified FastAPI REST API with Pydantic v2 validation contracts          │
 │ - Emerald-green responsive web dashboard (HTML5, Vanilla CSS3, ES6+)      │
 │ - WebGL 3D Voxel OLAP Visualizer (Three.js r128 + OrbitControls)          │
 │ - Raycasting tooltips, empty-cell handling, and GPU resource deallocation │
 │ - 79 automated regression tests (100% pass rate) & operational runbook    │
 └───────────────────────────────────────────────────────────────────────────┘
```

---

## Stage Summary Matrix

| Stage | Focus Area | Key Modules | Primary Outputs | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1** | **Ingestion, Profiling & Preprocessing** | [`DatasetLoader`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/data_loader.py)<br>[`ColumnRoleDetector`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/column_role_detector.py)<br>[`SuitabilityEvaluator`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/suitability_evaluator.py)<br>[`PreprocessingPipeline`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/pipeline.py)<br>[`UniversalCleaner`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/universal_cleaner.py) | Cleaned transactional CSV (`data/processed/`), market basket CSV, Before-vs-After audit metrics, dataset catalog (`outputs/dataset_registry.json`). | • 26/26 preprocessing tests passing<br>• 10/10 universal upload tests passing<br>• 73.02% benchmark retention verified. |
| **Stage 2** | **Star Schema & Warehouse ETL** | [`StarSchemaETL`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/etl_engine.py)<br>[`DuckDBWarehouse`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)<br>[`001_star_schema.sql`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/migrations/001_star_schema.sql) | Relational star schema (`dim_*`, `fact_sales`), isolated DuckDB files (`warehouse_<id>.duckdb`), surrogate key indices. | • 14/14 warehouse ETL tests passing<br>• Zero duplicate surrogate keys<br>• Sub-second table queries on 770k+ rows. |
| **Stage 3** | **Multi-Dimensional OLAP Engine** | [`DuckDBOlapEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)<br>[`OLAPEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/olap_engine.py)<br>[`olap_sql_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/olap_sql_engine.py) | Real ANSI SQL query generator (`ROLLUP`, `CUBE`, `GROUPING SETS`), 3D voxel coordinate arrays, 2D cross-tabulation matrices. | • 13/13 OLAP tests passing<br>• Multi-level financial invariant check matches to the exact integer penny. |
| **Stage 4** | **Retail Data Mining & ML Layer** | [`EDAEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/eda_engine.py)<br>[`RFMEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py)<br>[`RepeatPurchaseML`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/repeat_purchase_ml.py)<br>[`MarketBasketEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py) | Overview KPIs & verified AOV, $K$-Means clusters ($k=4$), repeat purchase classifier benchmarks, Apriori association rules. | • 9/9 EDA tests passing<br>• 5/5 Customer ML tests passing<br>• 4/4 Basket tests passing<br>• Zero lookahead leakage in ML. |
| **Stage 5** | **Dashboard, 3D WebGL & Deployment** | [`main.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/main.py)<br>[`index.html`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/index.html)<br>[`app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js)<br>[`styles.css`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/styles.css) | Interactive 6-tab emerald dashboard, Three.js 3D Voxel Cube, hover raycasting HUD, REST API documentation (`/docs`). | • All 79 regression tests passing (100%)<br>• WebGL GPU resource cleanup verified<br>• Production ready. |

---

## Detailed Stage Breakdown

---

### STAGE 1: Data Ingestion, Profiling & 11-Step Preprocessing Pipeline

#### Objective
Build a robust, dataset-agnostic ingestion engine that accepts raw CSV and Excel files, automatically discovers schema semantics, evaluates feasibility across 13 analytical workloads, executes an 11-step reproducible cleaning pipeline, and generates a transparent Before-vs-After data quality audit.

#### Tasks & Implementation Steps
1. **Task 1.1: Robust File Loading & Encoding Resilience**
   - Implement [`DatasetLoader`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/data_loader.py) with cascading encoding fallbacks (`utf-8` $\rightarrow$ `latin1` $\rightarrow$ `utf-8-sig` $\rightarrow$ `cp1252`).
   - Add multi-sheet Excel workbook handling (`.xlsx`, `.xls`) with automated sheet discovery or sheet-stacking.
   - Enforce data immutability: uploaded raw files are stored strictly read-only in `data/raw/{dataset_id}_{filename}` and never mutated.
   - Add guardrails: reject files $> 1\text{ GB}$, empty files ($0\text{ bytes}$), or non-tabular data with descriptive HTTP 400 errors.

2. **Task 1.2: Semantic Column Role Discovery**
   - Implement [`ColumnRoleDetector`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/column_role_detector.py) using header pattern matching and column data distributions:
     - Identifiers: `primary_identifier`, `transaction_identifier`, `customer_identifier`, `product_identifier`
     - Measures: `monetary_measure`, `quantity_measure`, `continuous_numeric`
     - Dimensions: `timestamp`, `categorical_dimension`, `geographic_dimension`, `binary_flag`
   - Return inferences as configurable suggestions with user override capabilities.

3. **Task 1.3: 13-Workload Feasibility & Capability Evaluation**
   - Implement [`SuitabilityEvaluator`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/profiling/suitability_evaluator.py) evaluating dataset prerequisites across 13 distinct analytical workloads (EDA, RFM, $K$-Means, Repeat-Purchase ML, Apriori, Star Schema, OLAP, etc.).
   - Standardize 4 evaluation statuses: `SUPPORTED`, `SUPPORTED_WITH_LIMITATIONS`, `NOT_SUPPORTED`, `NEEDS_USER_CONFIRMATION`.
   - Provide structured diagnostics: `columns_used`, `missing_required`, `data_quality_issues`, and `remedy_recommendations`.

4. **Task 1.4: 11-Step Deterministic Retail Cleaning Pipeline**
   - Implement [`PreprocessingPipeline`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/pipeline.py) and [`UniversalCleaner`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/universal_cleaner.py) executing the 11 reproducible stages:
     1. Canonical schema mapping & column standardization.
     2. Strict numeric type coercion (`Quantity`, `UnitPrice`) and ISO-8601 datetime parsing.
     3. Cancellation invoice identification (e.g., invoices prefixed with `'C'`).
     4. Pruning of non-positive quantities (`Quantity <= 0`).
     5. Pruning of non-positive prices (`UnitPrice <= 0`).
     6. Customer account handling (deterministic `GUEST_<hash>` surrogate imputation for POS datasets).
     7. Exact deduplication across primary dimensional tuples.
     8. Temporal feature engineering (`year`, `month`, `month_name`, `quarter`, `day`, `day_of_week`, `hour`).
     9. Line-item revenue calculation: $\text{total\_revenue} = \text{quantity} \times \text{unit\_price}$.
     10. Non-destructive IQR outlier profiling: calculate $Q_1, Q_3, \text{IQR}$, and flag extreme wholesale orders without silent record deletion.
     11. Export generation: save cleaned transactions to `data/processed/{id}_cleaned.csv` and market basket itemsets to `data/processed/{id}_basket_clean.csv`.

5. **Task 1.5: Data Quality & Preprocessing Audit Dashboard Backend**
   - Implement `GET /api/preprocessing/audit` endpoint in [`src/app/routers/preprocessing.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/preprocessing.py).
   - Compute an 8-metric Before vs. After reconciliation matrix (Records, Columns, Nulls, Duplicates, Invalid Values, Unique Customers, Unique SKUs, Date Range).
   - Log transformation counts per pipeline stage and calculate overall retention percentage (e.g., 73.02%).

#### Deliverables
- Cleaned transactional dataset (`data/processed/online_retail_ii_cleaned.csv`).
- Basket co-purchase dataset (`data/processed/online_retail_ii_basket_clean.csv`).
- Preprocessing audit JSON and data quality comparison report (`outputs/preprocessing/`).
- Dataset catalog metadata file (`outputs/dataset_registry.json`).

#### Verification Criteria
- [x] Run `pytest tests/test_preprocessing.py` $\rightarrow$ 26/26 tests passing.
- [x] Run `pytest tests/test_universal_upload.py` $\rightarrow$ 10/10 tests passing.
- [x] Verify that benchmark retention is exactly 73.02% (779,425 verified transactions from 1,067,371 raw records).
- [x] Confirm that high-volume wholesale transactions are tagged but preserved.

---

### STAGE 2: Dimensional Star Schema Modeling & Warehouse ETL

#### Objective
Design and implement a relational Kimball star schema centered on sales line items, deploy DDL migrations to PostgreSQL / Supabase, configure an embedded high-performance DuckDB columnar warehouse for local execution, and build an idempotent bulk ETL pipeline.

#### Tasks & Implementation Steps
1. **Task 2.1: Kimball Star Schema Design & Data Modeling**
   - Model the analytical data warehouse at the individual line item grain:
     - `dim_date`: Synthetic `date_key` (`YYYYMMDD`), `full_date`, calendar hierarchies (`day`, `month`, `quarter`, `year`, `day_of_week`, `is_weekend`).
     - `dim_product`: Synthetic `product_key`, natural `stock_code`, canonical `product_description` (resolved via frequency ranking).
     - `dim_customer`: Synthetic `customer_key`, natural `customer_id`.
     - `dim_geography`: Synthetic `geography_key`, `country`.
     - `fact_sales`: Synthetic `sales_key`, Foreign Keys (`date_key`, `product_key`, `customer_key`, `geography_key`), natural `invoice_no`, measures (`quantity`, `unit_price`, `total_revenue`).

2. **Task 2.2: DDL Migration Scripts**
   - Author [`migrations/001_star_schema.sql`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/migrations/001_star_schema.sql) with explicit primary keys, foreign key constraints, and performance indexes:
     - `idx_fact_sales_date` on `fact_sales(date_key)`
     - `idx_fact_sales_product` on `fact_sales(product_key)`
     - `idx_fact_sales_customer` on `fact_sales(customer_key)`
     - `idx_fact_sales_geography` on `fact_sales(geography_key)`
     - `idx_fact_sales_invoice` on `fact_sales(invoice_no)`

3. **Task 2.3: Idempotent Cloud ETL Pipeline (PostgreSQL / Supabase)**
   - Implement [`StarSchemaETL`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/etl_engine.py).
   - Ingest cleaned data into dimension tables using bulk insert / `ON CONFLICT DO NOTHING` logic.
   - Resolve natural business keys (`stock_code`, `customer_id`, `country`, `invoice_date`) into synthetic surrogate integer keys.
   - Populate `fact_sales` within transactional blocks (`BEGIN ... COMMIT`) to guarantee atomicity and prevent partial loading.

4. **Task 2.4: Embedded Columnar Warehouse Implementation (DuckDB)**
   - Implement [`DuckDBWarehouse`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py) to provide local, zero-configuration OLAP storage.
   - Maintain isolated database files (`data/warehouse/warehouse_{dataset_id}.duckdb`) for each registered dataset.
   - Build staging and star schema tables directly from cleaned CSVs with optimized vectorized types.
   - Support graceful fallback: if Supabase credentials are missing or unconfigured, the application automatically routes analytical queries to DuckDB.

#### Deliverables
- Star schema DDL migration script (`migrations/001_star_schema.sql`).
- Persistent DuckDB warehouse database (`data/warehouse/warehouse_online_retail_ii.duckdb`).
- ETL loading engine with dry-run verification and warehouse health check endpoints (`/api/warehouse/*`).

#### Verification Criteria
- [x] Run `pytest tests/test_warehouse_etl.py` $\rightarrow$ 14/14 tests passing.
- [x] Verify referential integrity: 0 orphan foreign key records in `fact_sales`.
- [x] Verify surrogate key uniqueness across all dimension tables.
- [x] Execute dry-run and verify row counts match between cleaned CSV and warehouse tables.

---

### STAGE 3: Multi-Dimensional OLAP Engine & ANSI SQL Compiler

> **Implementation note (Stage 3 rebuild):** the modules named below (`src/warehouse/duckdb_engine.py`, `olap_engine.py`, `olap_sql_engine.py`) were replaced.
> - The cube now lives in `src/olap/` (state, operations, SQL, engine) and `src/app/static/olap/`.
> - The API contract is in `docs/OLAP_API.md`; root causes, design and measured results are in `STAGE3_OLAP_REPORT.md`.
> - The task list below is kept as the original plan.

#### Objective
Develop a high-performance, multidimensional OLAP engine capable of compiling analytical state requests into ANSI SQL queries with `ROLLUP`, `CUBE`, and `GROUPING SETS`, executing sub-second aggregations, computing 2D cross-tabulation matrices, and mathematically validating the financial grand total invariant.

#### Tasks & Implementation Steps
1. **Task 3.1: Dimensional Hierarchy & State Modeling**
   - Define multi-dimensional analytical hierarchies in [`duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py):
     - Time Hierarchy: `All Time` $\rightarrow$ `Year` $\rightarrow$ `Quarter` $\rightarrow$ `Month` $\rightarrow$ `Day`
     - Geography Hierarchy: `All Countries` $\rightarrow$ `Country`
     - Product Hierarchy: `All Products` $\rightarrow$ `Product SKU`
   - Implement Pydantic state models ([`OlapState`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L51-L62), [`OlapLevels`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L29-L33), [`OlapFilters`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L35-L41), [`OlapFocus`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L43-L49)).

2. **Task 3.2: Dynamic ANSI SQL Compilation Engine**
   - Implement [`DuckDBOlapEngine.query()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L430-L794).
   - Formulate dynamic ANSI SQL queries using `GROUP BY CUBE (time_expr, geo_expr, prod_expr)` with `GROUPING()` flags to distinguish authentic null values from rollup total slabs.
   - Implement selective top-$N$ member resolution per axis to bound 3D cube visual density (4, 6, 8, 10 members).
   - Support multiple measures: `revenue` (`SUM(total_revenue)`), `quantity` (`SUM(quantity)`), and `invoices` (`COUNT(DISTINCT invoice_no)`).

3. **Task 3.3: Pure Algebraic OLAP Operations**
   - Implement state transition operations:
     - [`op_rollup()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L798-L817): Climbs the hierarchy one level up along the selected axis.
     - [`op_drilldown()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L819-L842): Descends into detail for a specific member value.
     - [`op_slice()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L844-L858): Fixes one dimension to a single member, extracting a 2D cross-tabulation plane.
     - [`op_dice()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L860-L871): Restricts multiple dimensions to discrete member subsets, isolating a bounded sub-cube.
     - [`op_pivot()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L873-L888): Permutes the axis order (`axisOrder: ["time", "geo", "product"]`).
     - [`op_cube_toggle()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L890-L896): Toggles `showTotals` to render marginal subtotal slabs and the corner grand total.

4. **Task 3.4: Multi-Level Financial Invariant & Penny Reconciliation**
   - In every query execution, simultaneously compute three aggregation paths:
     1. Base Fact Table: `SELECT SUM(total_revenue) FROM fact_sales`
     2. Hierarchical Roll-Up: `SELECT SUM(total_revenue) FROM fact_sales f JOIN dim_date d ON f.date_key = d.date_key GROUP BY ROLLUP(d.year) HAVING GROUPING(d.year) = 1`
     3. ANSI CUBE Power-Set: `SELECT SUM(total_revenue) FROM fact_sales GROUP BY GROUPING SETS (())`
   - Compare all three totals converted to integer pence:
     $$\text{pence\_base} == \text{pence\_rollup} == \text{pence\_cube} == \lfloor \text{Revenue} \times 100 + 0.5 \rfloor$$
   - Emit `integrity_check.pence_match: true` in the API response.

5. **Task 3.5: Two-Dimensional Cross-Tabulation Matrix Slicing**
   - When a dimension is sliced (e.g., fixed to a specific Country or Year), generate a genuine 2D cross-tabulation matrix with row totals, column totals, and margin subtotals.

#### Deliverables
- Vectorized DuckDB OLAP engine ([`src/warehouse/duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)).
- REST endpoints for OLAP querying and operations ([`src/app/routers/olap.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/olap.py)).
- Automated SQL generation and execution pipeline with sub-100ms response times.

#### Verification Criteria
- [x] Run `pytest tests/test_olap_engine.py` $\rightarrow$ 13/13 tests passing.
- [x] Confirm that `pence_match` is `True` across all queries on the benchmark dataset (£17,374,804.27).
- [x] Validate that `GROUPING()` flags accurately distinguish dimension totals from base cells.
- [x] Benchmark query execution latency: verify P95 response time $< 150\text{ ms}$.

---

### STAGE 4: Advanced Retail Data Mining & Machine Learning Layer

#### Objective
Implement the data mining and predictive machine learning models: comprehensive Exploratory Data Analysis (EDA), customer RFM segmentation using log-transformed $K$-Means clustering ($k=4$) with recency guardrails, zero-leakage 30-day repeat-purchase classification, and Apriori market basket mining.

#### Tasks & Implementation Steps
1. **Task 4.1: Exploratory Data Analysis (EDA) & Business Intelligence**
   - Implement [`EDAEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/eda_engine.py):
     - Compute high-level KPIs: Total Revenue, Units Sold, Total Orders, Unique Customers, Product Catalog Count.
     - Calculate mathematically verified Average Order Value: $\text{AOV} = \frac{\text{Total Revenue}}{\text{Distinct Invoices}}$.
     - Distinct SKU catalog reconciliation: distinguish distinct SKU codes from distinct product descriptions.
     - Monthly & quarterly revenue growth rates and order counts.
     - Geographic revenue breakdown (top countries and percentage shares).
     - Shopping seasonality: sales by day of week and peak purchasing hours.
     - Customer Pareto concentration curve (e.g., verifying top 20% spend share).

2. **Task 4.2: Customer RFM Segmentation via K-Means Clustering**
   - Implement [`RFMEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py):
     - Extract Recency ($R$), Frequency ($F$), and Monetary ($M$) values for all tracked accounts.
     - Apply logarithmic transformation $\log(x + 1)$ to eliminate extreme right-skew in financial distributions.
     - Normalize transformed features using `StandardScaler` ($\mu = 0, \sigma = 1$).
     - Execute $K$-Means clustering with $k=4$ and deterministic seed (`random_state=42`).
     - **Deterministic Recency Guardrails:** Enforce rule that accounts with Recency $> 180$ days are classified as "At Risk" rather than "Champions", regardless of historic spend volume.
     - Map clusters to commercial archetypes: `Champions`, `Loyal Customers`, `At Risk`, `Hibernating`.

3. **Task 4.3: Repeat-Purchase Predictive Machine Learning**
   - Implement [`RepeatPurchaseML`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/repeat_purchase_ml.py):
     - Formulate 30-day forward repeat-purchase classification ($Y \in \{0, 1\}$).
     - **Zero Lookahead Leakage:** Split longitudinal transaction data into an **Observation Window** (for feature aggregation) and an **Observation Prediction Window** (for target labels).
     - Train and benchmark three models:
       1. `DummyClassifier` (Empirical majority baseline).
       2. `LogisticRegression` (Interpretable linear model with $L_2$ penalty).
       3. `RandomForestClassifier` (Non-linear ensemble with 100 decision trees).
     - Evaluate models: Accuracy, Precision, Recall, $F_1$-Score, ROC-AUC, and Confusion Matrix.
     - Compute normalized feature importances (identifying Recency, Frequency, and Monetary weightings).

4. **Task 4.4: Market Basket Analysis & Product Bundle Recommender (Apriori)**
   - Implement [`MarketBasketEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py):
     - Construct transaction itemset matrices using `mlxtend.preprocessing.TransactionEncoder`.
     - Filter non-merchandise service codes (`POST`, `D`, `M`, `BANK CHARGES`, `AMAZON FEE`, `MANUAL`, `CRUK`).
     - Mine frequent itemsets and association rules using the Apriori algorithm.
     - Compute Support, Confidence, and Lift.
     - **Strict Threshold Preservation:** Guarantee that user-specified minimum support and confidence thresholds are preserved without adaptive fallback reduction.
     - Implement companion SKU cross-sell search: users enter a product SKU/name to retrieve companion items with high Lift.

#### Deliverables
- Analytics REST router ([`src/app/routers/analytics.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/analytics.py)).
- Analytics engines ([`eda_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/eda_engine.py), [`rfm_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py), [`repeat_purchase_ml.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/repeat_purchase_ml.py), [`market_basket.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py)).
- Benchmark ML performance summaries and association rule catalogs.

#### Verification Criteria
- [x] Run `pytest tests/test_eda_analytics.py` $\rightarrow$ 9/9 tests passing.
- [x] Run `pytest tests/test_customer_ml.py` $\rightarrow$ 5/5 tests passing.
- [x] Run `pytest tests/test_market_basket.py` $\rightarrow$ 4/4 tests passing.
- [x] Confirm that no customer with Recency $> 180$ days is labeled as "Champions".
- [x] Verify zero temporal leakage in repeat-purchase feature engineering.

---

### STAGE 5: Web Application, Interactive 3D WebGL Cube & Production Launch

#### Objective
Integrate all backend services into a unified FastAPI application, deploy an emerald-green browser dashboard featuring a WebGL 3D Voxel OLAP Visualizer, enforce GPU memory lifecycle cleanup, verify end-to-end automated testing, and prepare operational deployment documentation.

#### Tasks & Implementation Steps
1. **Task 5.1: FastAPI REST API Integration**
   - Finalize [`src/app/main.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/main.py) mounting all functional routers:
     - `/api/datasets/*`: Discovery, role inspection, feasibility evaluation.
     - `/api/preprocessing/*`: Ingestion, cleaning pipeline, Before-vs-After audit.
     - `/api/analytics/*`: EDA, RFM clustering, repeat-purchase ML, Apriori mining.
     - `/api/warehouse/*`: PostgreSQL / Supabase star schema ETL and table status.
     - `/api/olap/*`: DuckDB OLAP queries, rollup, slice, dice, pivot, cube, CSV upload.
     - `/api/health`: System health check and database connectivity reporting.
   - Configure CORS middleware and mount static assets (`/static`).

2. **Task 5.2: Emerald-Green Responsive Web Dashboard**
   - Implement [`index.html`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/index.html), [`styles.css`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/styles.css), and [`app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js) with 6 dedicated tabs:
     - **Tab 1: Overview & EDA:** High-level KPIs, monthly/quarterly growth tables, top products, geographic shares, seasonality heatmaps, Pareto curves.
     - **Tab 2: Data Quality & Preprocessing Audit:** Before vs. After reconciliation matrix, retention percentage, 11-stage transformation audit log, data quality indicators.
     - **Tab 3: Customer Segments:** RFM $K$-Means archetype cards, segment metrics, sample customer assignments.
     - **Tab 4: Repeat Purchase ML:** Observation window metrics, model benchmark comparison table, feature importance rankings.
     - **Tab 5: Market Basket Analysis:** Threshold sliders (Support/Confidence), association rules table, cross-sell companion search.
     - **Tab 6: 3D OLAP Cube Visualizer:** Full 3D WebGL workspace, operation controls, aggregation tables, SQL display drawer.
   - Implement header controls: dataset switcher dropdown, status pill, upload modal, one-click dataset removal.

3. **Task 5.3: Interactive 3D WebGL Voxel OLAP Visualizer**
   - Build 3D voxel grid using Three.js r128 and `OrbitControls.js`:
     - Render cubic voxels for non-empty analytical cells $(t_i, g_j, p_k)$.
     - Apply dynamic emissive heatmap coloring clamped to $[0.0, 1.0]$.
     - Support height scaling modes: `linear` (equal cubes), `sqrt` (revenue square root), `log` (logarithmic).
     - Raycasting hover HUD: hovering over any voxel displays revenue, invoice count, units sold, and dimensional coordinates.
     - Empty-cell handling: raycasting empty coordinate bounds displays `"No transactions"` (£0.00) without errors.
     - Axis HUD & auto-swap: prevent duplicate axis assignments; automatically swap axes and display notification badges.
     - **WebGL Resource Cleanup:** On every re-render, explicitly dispose of geometries, materials, line segments, and canvas textures to prevent memory leaks.
     - **Tab Inactivity Pause:** Halt `requestAnimationFrame` render loops when users navigate away from Tab 6.

4. **Task 5.4: Comprehensive Automated Regression Testing**
   - Execute full test suite covering all 5 stages:
     ```bash
     pytest -v tests/
     ```
   - Verify that all **79 tests across 8 test suites pass with 0 failures (100% pass rate)**.

5. **Task 5.5: Operational Deployment & Environment Configuration**
   - Provide standard `.env` configuration file with local and cloud warehouse options.
   - Author launch runbook using `uvicorn src.app.main:app --host 127.0.0.1 --port 8000 --reload`.

#### Deliverables
- Complete self-contained web dashboard (served at `http://127.0.0.1:8000/`).
- Interactive Three.js 3D OLAP Cube Visualizer.
- Interactive Swagger API documentation (`http://127.0.0.1:8000/docs`).
- Passing automated test suite (79/79 tests).

#### Verification Criteria
- [x] Run `pytest` $\rightarrow$ 79 passed, 0 failed (100% pass rate).
- [x] Verify in browser: All 6 dashboard tabs load and render real data reactively.
- [x] Verify WebGL performance: 60 FPS rotation, smooth zooming, zero memory leakage on re-renders.
- [x] Confirm that switching datasets in the header updates all 6 tabs simultaneously.

---

## Traceability Matrix: Stages to Modules, Endpoints & Tests

| Stage | Functional Modules | Key REST Endpoints | Test Suite File | Test Count |
| :--- | :--- | :--- | :--- | :--- |
| **Stage 1** | • `DatasetLoader`<br>• `ColumnRoleDetector`<br>• `SuitabilityEvaluator`<br>• `PreprocessingPipeline`<br>• `UniversalCleaner` | `POST /api/datasets/inspect`<br>`POST /api/datasets/feasibility`<br>`POST /api/datasets/universal-upload`<br>`GET /api/preprocessing/audit` | `tests/test_preprocessing.py`<br>`tests/test_universal_upload.py`<br>`tests/test_dataset_discovery.py` | 53 tests |
| **Stage 2** | • `StarSchemaETL`<br>• `DuckDBWarehouse`<br>• `001_star_schema.sql` | `GET /api/warehouse/status`<br>`POST /api/warehouse/load`<br>`GET /api/warehouse/kpis` | `tests/test_warehouse_etl.py` | 14 tests |
| **Stage 3** | • `DuckDBOlapEngine`<br>• `OLAPEngine`<br>• `olap_sql_engine.py` | `POST /api/olap/query`<br>`POST /api/olap/operate`<br>`GET /api/olap/filters`<br>`GET /api/olap/kpis` | `tests/test_olap_engine.py` | 13 tests |
| **Stage 4** | • `EDAEngine`<br>• `RFMEngine`<br>• `RepeatPurchaseML`<br>• `MarketBasketEngine` | `GET /api/analytics/overview`<br>`GET /api/analytics/trends`<br>`GET /api/analytics/rfm`<br>`GET /api/analytics/repeat-purchase`<br>`GET /api/analytics/market-basket`<br>`GET /api/analytics/recommend` | `tests/test_eda_analytics.py`<br>`tests/test_customer_ml.py`<br>`tests/test_market_basket.py` | 18 tests |
| **Stage 5** | • `main.py`<br>• `index.html`<br>• `styles.css`<br>• `app.js` | `GET /`<br>`GET /dashboard`<br>`GET /api/health`<br>`GET /docs` | Full Regression Suite (`pytest tests/`) | 79 tests (Total) |

---

## Actionable Execution Checklist for Developers

To verify or reproduce the entire 5-stage platform from scratch:

```bash
# 1. Environment Preparation
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt

# 2. Stage 1 Verification: Ingestion & 11-Step Preprocessing
pytest tests/test_preprocessing.py tests/test_universal_upload.py tests/test_dataset_discovery.py

# 3. Stage 2 Verification: Star Schema Warehousing & ETL
pytest tests/test_warehouse_etl.py

# 4. Stage 3 Verification: Multi-Dimensional OLAP Engine & ANSI SQL
pytest tests/test_olap_engine.py

# 5. Stage 4 Verification: EDA, RFM, Repeat Purchase ML & Apriori
pytest tests/test_eda_analytics.py tests/test_customer_ml.py tests/test_market_basket.py

# 6. Stage 5 Verification: End-to-End System Health
pytest tests/

# 7. Start Application Server
uvicorn src.app.main:app --host 127.0.0.1 --port 8000 --reload
```

---
*End of Stages Specification (STAGES.md). Smart Retail Intelligence Engine v2.0.0.*
