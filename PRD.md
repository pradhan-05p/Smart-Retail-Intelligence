# Product Requirements Document (PRD)
## Smart Retail Intelligence Engine

**Document Version:** 2.0.0  
**Status:** Approved / Production Specification  
**Target Architecture:** FastAPI + DuckDB Embedded OLAP + Supabase / PostgreSQL Star Schema + Three.js WebGL  
**Domain:** Enterprise Data Warehousing, Multi-Dimensional Online Analytical Processing (OLAP), and Retail Data Mining (DMDW)  
**Authors:** Senior Data Architect & Full-Stack Systems Engineering Team  
**Last Updated:** October 2026  

---

## Table of Contents

1. [Executive Summary & Product Vision](#1-executive-summary--product-vision)
2. [Strategic Objectives & Key Results (OKRs)](#2-strategic-objectives--key-results-okrs)
3. [User Personas & Target Audience](#3-user-personas--target-audience)
4. [System Architecture & Data Topology](#4-system-architecture--data-topology)
5. [Data Warehousing & Star-Schema Data Model](#5-data-warehousing--star-schema-data-model)
6. [Comprehensive Feature Specifications](#6-comprehensive-feature-specifications)
   - [6.1 Universal Ingestion & Schema Discovery Engine](#61-universal-ingestion--schema-discovery-engine)
   - [6.2 13-Workload Suitability & Capability Evaluator](#62-13-workload-suitability--capability-evaluator)
   - [6.3 11-Step Reproducible Retail Preprocessing Pipeline](#63-11-step-reproducible-retail-preprocessing-pipeline)
   - [6.4 Data Quality & Preprocessing Audit Dashboard](#64-data-quality--preprocessing-audit-dashboard)
   - [6.5 Dataset Registry & Dynamic Multi-Dataset Catalog](#65-dataset-registry--dynamic-multi-dataset-catalog)
   - [6.6 Star Schema Cloud ETL Pipeline (PostgreSQL / Supabase)](#66-star-schema-cloud-etl-pipeline-postgresql--supabase)
   - [6.7 Exploratory Data Analysis (EDA) & Commercial Insights](#67-exploratory-data-analysis-eda--commercial-insights)
   - [6.8 RFM Customer Segmentation Engine (K-Means Clustering)](#68-rfm-customer-segmentation-engine-k-means-clustering)
   - [6.9 Repeat-Purchase Predictive Machine Learning (Zero-Leakage)](#69-repeat-purchase-predictive-machine-learning-zero-leakage)
   - [6.10 Market Basket Analysis & Product Bundle Recommender (Apriori)](#610-market-basket-analysis--product-bundle-recommender-apriori)
   - [6.11 Self-Contained Browser Dashboard & Emerald UI](#611-self-contained-browser-dashboard--emerald-ui)
7. [Deep-Dive Specification: Multi-Dimensional OLAP Engine & 3D WebGL Cube](#7-deep-dive-specification-multi-dimensional-olap-engine--3d-webgl-cube)
   - [7.1 Analytical Hierarchies & Dimension Definitions](#71-analytical-hierarchies--dimension-definitions)
   - [7.2 Mathematical & Algebraic OLAP Operations](#72-mathematical--algebraic-olap-operations)
   - [7.3 DuckDB ANSI SQL Generation Engine](#73-duckdb-ansi-sql-generation-engine)
   - [7.4 Multi-Level Aggregation Invariant & Penny Reconciliation](#74-multi-level-aggregation-invariant--penny-reconciliation)
   - [7.5 Interactive 3D WebGL Voxel Cube Architecture](#75-interactive-3d-webgl-voxel-cube-architecture)
   - [7.6 User Interaction Model & Operational Controls](#76-user-interaction-model--operational-controls)
8. [RESTful API Specifications & Interface Contracts](#8-restful-api-specifications--interface-contracts)
9. [Non-Functional Requirements (NFR)](#9-non-functional-requirements-nfr)
10. [Edge Cases, Error Handling & Graceful Degradation](#10-edge-cases-error-handling--graceful-degradation)
11. [Verification, Quality Assurance & Acceptance Criteria](#11-verification-quality-assurance--acceptance-criteria)
12. [Deployment, Environment & Operational Configuration](#12-deployment-environment--operational-configuration)
13. [Future Roadmap & Post-MVP Enhancements](#13-future-roadmap--post-mvp-enhancements)

---

## 1. Executive Summary & Product Vision

### 1.1 Product Vision
The **Smart Retail Intelligence Engine** is a unified, high-performance commercial intelligence, data warehousing, and data mining platform. It bridges the gap between raw, noisy transactional data streams and strategic commercial decision-making by operationalizing:
1. Universal data ingestion and transparent data quality auditing.
2. Production-grade dimensional star schema modeling.
3. Sub-second multidimensional OLAP aggregations (`ROLLUP`, `CUBE`, `SLICE`, `DICE`, `PIVOT`, `DRILLDOWN`).
4. An interactive WebGL 3D Voxel Cube visualizer.
5. Machine learning algorithms (RFM $K$-Means clustering, 30-day temporal repeat-purchase classification, and Apriori market basket mining).

The platform operates under a **dataset-agnostic** paradigm: while verified against the multi-year benchmark **UCI Online Retail II dataset** (1,067,371 raw records across 2009–2011), it dynamically ingests, profiles, normalizes, and analyzes arbitrary retail transaction spreadsheets, Point-of-Sale (POS) logs, and generic tabular data without code modifications.

### 1.2 Core Value Proposition
- **Unified Analytics Stack:** Eliminates fragmented tooling by combining ETL, relational warehousing, OLAP query compilation, data mining, and interactive 3D visualization within a single service.
- **Mathematical & Financial Integrity:** Strict validation guarantees that high-level OLAP rollups, cube subtotals, and base fact tables reconcile to the exact penny with zero floating-point drift.
- **Academic Rigor & Commercial Viability:** Models feature strict data leakage guardrails (temporal train/test splits for repeat-purchase ML) and semantic sanity checks (recency thresholds preventing dormant accounts from being classified as "Champions").
- **Zero-Build Web Experience:** Delivers an emerald-themed dashboard and WebGL 3D canvas directly via FastAPI with no Node.js/npm build pipeline dependencies.

---

## 2. Strategic Objectives & Key Results (OKRs)

### 2.1 Strategic Objectives
- **Objective 1 (Warehousing & OLAP Performance):** Deliver sub-150ms analytical queries across 1,000,000+ transaction line items using columnar, vectorized in-process storage (DuckDB) and relational cloud warehouses (Supabase/PostgreSQL).
- **Objective 2 (Data Quality & Transparency):** Provide 100% auditable, reproducible data cleaning with before-and-after reconciliation metrics and non-destructive outlier detection.
- **Objective 3 (Predictive & Associative Intelligence):** Provide actionable customer segmentation, accurate repeat-purchase probability scoring, and cross-sell bundle recommendations without synthetic or hardcoded fallback data.
- **Objective 4 (Visual Analytics & Usability):** Enable intuitive, spatial exploration of multi-dimensional data via a 3D WebGL voxel cube supporting fluid rotation, slicing, raycasting tooltips, and axis permutation.

### 2.2 Key Performance Indicators (KPIs)
| Metric | Target | Verified Performance (Baseline Benchmark) |
| :--- | :--- | :--- |
| **Ingestion Capacity** | > 1,000,000 records | 1,067,371 rows ingested & parsed |
| **Cleaning Retention Rate** | > 70% valid rows | 73.02% (779,425 verified records retained) |
| **OLAP Query Response Time** | < 200 ms (P95) | 18 ms – 65 ms across all dimensions |
| **3D Cube Render Latency** | < 100 ms per operation | ~40 ms voxel generation & scene re-render |
| **Financial Balance Invariant** | 100% Penny Match | `Base Total == Rollup Total == Cube Total` |
| **Automated Test Pass Rate** | 100% | 79 / 79 unit & integration tests passing |

---

## 3. User Personas & Target Audience

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                            TARGET USER PERSONAS                             │
└─────────────────────────────────────────────────────────────────────────────┘
       │                                     │
       ▼                                     ▼
┌───────────────────────────────┐     ┌───────────────────────────────┐
│  Retail Merchandiser / Buyer  │     │   Commercial BI Director      │
│  - Optimizes product bundles  │     │   - Evaluates quarterly growth│
│  - Discovers cross-sell items │     │   - Monitors AOV & churn risks│
│  - Tunes promotion discounts  │     │   - Analyzes regional revenue │
└───────────────────────────────┘     └───────────────────────────────┘
       │                                     │
       ▼                                     ▼
┌───────────────────────────────┐     ┌───────────────────────────────┐
│   Data Engineer / Architect   │     │  Academic DMDW Evaluator      │
│   - Validates star schemas    │     │  - Evaluates OLAP compliance  │
│   - Inspects ETL audit logs   │     │  - Verifies Apriori & K-Means │
│   - Tunes SQL indexing        │     │  - Audits leakage guardrails  │
└───────────────────────────────┘     └───────────────────────────────┘
```

1. **Retail Merchandiser / Category Manager:** Explores product co-purchasing rules via Apriori Market Basket Analysis; searches for companion SKUs to build high-margin bundles.
2. **Commercial BI Director / Executive:** Evaluates overall commercial performance through high-level KPIs, monthly/quarterly trends, Pareto customer concentration curves, and multi-dimensional OLAP slicing.
3. **CRM & Retention Specialist:** Leverages $K$-Means RFM customer segments to target marketing campaigns (re-engaging "At Risk" accounts, rewarding "Champions").
4. **Data Engineer & Warehouse Administrator:** Monitors data hygiene, ingestion logs, star schema dimensional loading, and query execution plans.
5. **Academic DMDW Evaluator:** Validates the correctness of data mining algorithms, dimensional modeling standards, OLAP algebra, and zero-leakage machine learning pipelines.

---

## 4. System Architecture & Data Topology

### 4.1 System Topology Diagram

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                            RAW DATA SOURCES                                 │
│        CSV / Excel Files (UCI Online Retail II, POS Registers, Tabular)      │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                 UNIVERSAL INGESTION & PROFILING ENGINE                      │
│     DatasetLoader ──► ColumnRoleDetector ──► SuitabilityEvaluator           │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                 11-STEP REPRODUCIBLE CLEANING PIPELINE                      │
│     Cancellation Pruning, Type Normalization, IQR Outlier Profiling         │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                    ┌──────────────────┴──────────────────┐
                    ▼                                     ▼
┌──────────────────────────────────────┐┌──────────────────────────────────────┐
│       DUCKDB EMBEDDED WAREHOUSE      ││     POSTGRESQL / SUPABASE CLOUD      │
│   (Local Columnar OLAP Engine)       ││      (Relational Star Schema)        │
│   - warehouse_<id>.duckdb            ││  - dim_date, dim_product             │
│   - ANSI SQL ROLLUP, CUBE            ││  - dim_customer, dim_geography       │
│   - Sub-second vector aggregation    ││  - fact_sales (line-item grain)      │
└──────────────────┬───────────────────┘└──────────────────┬───────────────────┘
                   │                                       │
                   └──────────────────┬────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                      ANALYTICS & DATA MINING LAYER                          │
│  - EDAEngine: Overview KPIs, AOV, Pareto, Seasonality, Geographic Shares   │
│  - RFMEngine: Log-Transformed StandardScaler K-Means (k=4) + Guardrails    │
│  - RepeatPurchaseML: 30-Day Window Logistic Regression & Random Forest      │
│  - MarketBasketEngine: MLxtend Apriori Association Mining                   │
│  - DuckDBOlapEngine: Dynamic OLAP Query Generation & Slicing Matrix         │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         FASTAPI BACKEND REST API                            │
│           Pydantic v2 Validation, CORS, Modular Routers, /docs             │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
                                       ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    EMERALD WEB DASHBOARD & 3D WEBGL                         │
│  - Tab 1: Overview & EDA (Chart.js / Responsive Tables)                     │
│  - Tab 2: Data Quality & Preprocessing Audit (Before vs. After)             │
│  - Tab 3: Customer Segments (RFM K-Means Archetypes)                        │
│  - Tab 4: Repeat Purchase ML (Model Benchmark & Feature Importances)        │
│  - Tab 5: Market Basket Analysis (Apriori Mining & Cross-Sell Search)       │
│  - Tab 6: Interactive 3D OLAP Cube Visualizer (Three.js + OrbitControls)    │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 5. Data Warehousing & Star-Schema Data Model

### 5.1 Dimensional Architecture
The analytical warehouse adopts a classic **Kimball Star Schema** centered around individual transaction line items. This grain enables granular slicing by customer, geography, calendar hierarchy, and product SKU.

```text
               ┌────────────────────────┐
               │        dim_date        │
               ├────────────────────────┤
               │ PK  date_key (INT)     │
               │     full_date (DATE)   │
               │     day (INT)          │
               │     month (INT)        │
               │     month_name (TEXT)  │
               │     quarter (INT)      │
               │     year (INT)         │
               │     day_of_week (TEXT) │
               │     is_weekend (BOOL)  │
               └───────────┬────────────┘
                           │ 1
                           │
                           │ *
┌──────────────────────┐   │    ┌────────────────────────┐   *   1 ┌────────────────────────┐
│     dim_customer     ├───┼───►│       fact_sales       │◄────────┤      dim_product       │
├──────────────────────┤ * │    ├────────────────────────┤         ├────────────────────────┤
│ PK  customer_key(INT)│   │    │ PK  sales_key (BIGINT) │         │ PK  product_key (INT)  │
│     customer_id(TEXT)│   │    │ FK  date_key (INT)     │         │     stock_code (TEXT)  │
└──────────────────────┘   │    │ FK  product_key (INT)  │         │     description (TEXT) │
                           │    │ FK  customer_key (INT) │         └────────────────────────┘
                           │    │ FK  geography_key (INT)│
                           │    │     quantity (INT)     │
                           │    │     unit_price (NUM)   │
                           │    │     total_revenue(NUM) │
                           │    └───────────┬────────────┘
                           │                │ *
                           │ 1              │
               ┌───────────┴────────────┐   │ 1
               │     dim_geography      ├───┘
               ├────────────────────────┤
               │ PK  geography_key (INT)│
               │     country (TEXT)     │
               └────────────────────────┘
```

### 5.2 Table Definitions & Data Dictionary

#### 5.2.1 `dim_date`
Converts continuous timestamps into discrete analytical reporting intervals.
- `date_key` (INTEGER, Primary Key): Date in `YYYYMMDD` format (e.g., `20101201`).
- `full_date` (DATE, Unique, Indexed): Calendar date (`YYYY-MM-DD`).
- `day` (INTEGER): Day of month (1–31).
- `month` (INTEGER): Month of year (1–12).
- `month_name` (VARCHAR(15)): Full month name (`January` – `December`).
- `quarter` (INTEGER): Calendar quarter (1–4).
- `year` (INTEGER): Calendar year (e.g., `2009`, `2010`, `2011`).
- `day_of_week` (VARCHAR(15)): Name of day (`Monday` – `Sunday`).
- `is_weekend` (BOOLEAN): Flag indicating Saturday or Sunday.

#### 5.2.2 `dim_product`
Normalized product catalog retaining canonical descriptions.
- `product_key` (INTEGER, Primary Key): Synthetic surrogate integer key.
- `stock_code` (VARCHAR(30), Unique, Indexed): Natural SKU identifier.
- `product_description` (TEXT): Canonical product description resolved via frequency-ranking within raw transaction logs.

#### 5.2.3 `dim_customer`
Tracked consumer accounts.
- `customer_key` (INTEGER, Primary Key): Synthetic surrogate integer key.
- `customer_id` (VARCHAR(50), Unique, Indexed): Natural customer identifier.

#### 5.2.4 `dim_geography`
Regional breakdown.
- `geography_key` (INTEGER, Primary Key): Synthetic surrogate integer key.
- `country` (VARCHAR(100), Unique, Indexed): Country name.

#### 5.2.5 `fact_sales`
Central sales transaction fact table at the individual line item grain.
- `sales_key` (BIGSERIAL / BIGINT, Primary Key): Unique row surrogate key.
- `invoice_no` (VARCHAR(20), Indexed): Natural transaction invoice ID.
- `date_key` (INTEGER, Foreign Key $\rightarrow$ `dim_date.date_key`): Foreign key to date dimension.
- `product_key` (INTEGER, Foreign Key $\rightarrow$ `dim_product.product_key`): Foreign key to product dimension.
- `customer_key` (INTEGER, Nullable, Foreign Key $\rightarrow$ `dim_customer.customer_key`): Foreign key to customer dimension.
- `geography_key` (INTEGER, Foreign Key $\rightarrow$ `dim_geography.geography_key`): Foreign key to geography dimension.
- `invoice_date` (TIMESTAMP): Original transaction timestamp.
- `quantity` (INTEGER): Number of units sold (must be $> 0$).
- `unit_price` (DECIMAL(12, 2)): Unit selling price in Pounds Sterling (£) (must be $> 0$).
- `total_revenue` (DECIMAL(12, 2)): Computed monetary line item revenue (`quantity * unit_price`).

---

## 6. Comprehensive Feature Specifications

### 6.1 Universal Ingestion & Schema Discovery Engine
- **Module:** `src.profiling.data_loader.DatasetLoader`, `src.profiling.schema_detector.SchemaDetector`, `src.profiling.column_role_detector.ColumnRoleDetector`
- **Supported Formats:** `.csv`, `.xlsx`, `.xls` (multi-sheet support with automatic stacking or individual selection).
- **Encoding Resilience:** Cascading fallback across `utf-8` $\rightarrow$ `latin1` $\rightarrow$ `utf-8-sig` $\rightarrow$ `cp1252`.
- **Role Detection:** Dynamically categorizes columns into analytical types:
  - `primary_identifier`, `transaction_identifier`, `customer_identifier`, `product_identifier`
  - `timestamp` / `datetime`
  - `monetary_measure`, `quantity_measure`, `continuous_numeric`
  - `categorical_dimension`, `geographic_dimension`, `binary_flag`
- **Data Immutability:** Raw uploads are strictly stored read-only in `data/raw/` with unique dataset IDs.

### 6.2 13-Workload Suitability & Capability Evaluator
- **Module:** `src.profiling.suitability_evaluator.SuitabilityEvaluator`
- **Capability:** Evaluates any ingested dataset across 13 distinct analytical workloads before processing:
  1. Descriptive statistics & Exploratory Data Analysis (EDA)
  2. Correlation Analysis
  3. Time-Series Analysis
  4. Product / Customer Sales Volume Analysis
  5. Customer RFM Segmentation
  6. $K$-Means Clustering
  7. 30-Day Repeat-Purchase Prediction
  8. Apriori Market Basket Analysis
  9. Supervised Classification
  10. Supervised Regression
  11. Generic Unsupervised Clustering
  12. Star-Schema Warehousing
  13. Multi-Dimensional OLAP Analysis
- **Standardized Response Structure:** For each workload, returns:
  - `status`: `SUPPORTED`, `SUPPORTED_WITH_LIMITATIONS`, `NOT_SUPPORTED`, or `NEEDS_USER_CONFIRMATION`
  - `columns_used`: List of mapped dataset columns.
  - `missing_required`: Required attributes missing from the schema.
  - `data_quality_issues`: Detected quality warnings (e.g., high null rates, negative values).
  - `remedy_recommendations`: Prescriptive guidance on enabling the feature.

### 6.3 11-Step Reproducible Retail Preprocessing Pipeline
- **Module:** `src.preprocessing.pipeline.PreprocessingPipeline`, `src.preprocessing.universal_cleaner.UniversalCleaner`
- **Execution Methodology:**
  1. **Schema Validation & Mapping:** Resolves raw aliases to canonical columns (`InvoiceNo`, `StockCode`, `Description`, `Quantity`, `InvoiceDate`, `UnitPrice`, `CustomerID`, `Country`).
  2. **Type Normalization:** Enforces numeric casting on `Quantity` and `UnitPrice`; parses `InvoiceDate` into ISO-8601 timestamps.
  3. **Cancellation Identification:** Detects and prunes cancellation invoices (e.g., invoices prefixed with `'C'` or `'c'`).
  4. **Non-Positive Quantity Pruning:** Excludes returns, damaged goods write-offs, and stock adjustments with `Quantity <= 0`.
  5. **Non-Positive Price Pruning:** Excludes zero-value samples, gifts, and administrative ledger adjustments with `UnitPrice <= 0`.
  6. **Customer Account Imputation:** For POS datasets without customer IDs, imputes deterministic surrogate tags (`GUEST_<hash>`) or filters nulls based on cleaning configuration.
  7. **Exact Deduplication:** Eliminates duplicate line items matching across all primary dimensions.
  8. **Temporal Feature Extraction:** Computes calendar attributes (`year`, `month`, `month_name`, `quarter`, `day`, `day_of_week`, `hour`).
  9. **Monetary Feature Computation:** Computes `total_revenue = quantity * unit_price`.
  10. **Non-Destructive IQR Outlier Profiling:** Calculates Interquartile Range ($Q_1, Q_3, \text{IQR} = Q_3 - Q_1$, Upper/Lower Fences) for `Quantity` and `UnitPrice`. High-volume wholesale orders are logged and tagged, but **never deleted** without user consent.
  11. **Export Generation:** Generates cleaned transactional CSV (`data/processed/<id>_cleaned.csv`) and co-purchase basket CSV (`data/processed/<id>_basket_clean.csv`).

### 6.4 Data Quality & Preprocessing Audit Dashboard
- **Module:** `src.app.routers.preprocessing.py`, UI Tab `pane-audit`
- **Features:**
  - **Before vs. After Reconciliation Matrix:** Direct comparison table tracking 8 key metrics:
    - Total Record Count
    - Column Count
    - Null Value Count
    - Exact Duplicate Count
    - Invalid Metric Count (Price/Quantity $\le 0$)
    - Unique Customer Count
    - Unique Product SKU Count
    - Date Range Span (Start Date – End Date)
  - **Retention Progress Bar:** Visual indicator displaying data retention efficiency (e.g., 73.02%).
  - **11-Stage Pipeline Transformation Audit Log:** Detailed chronological breakdown showing exact rows processed and pruned at every step.
  - **Data Quality Control Indicators:** Real-time health badges confirming cancellation pruning, price validity, and schema compliance.

### 6.5 Dataset Registry & Dynamic Multi-Dataset Catalog
- **Module:** `src.preprocessing.dataset_registry.DatasetRegistry`
- **Catalog Persistence:** Manages dataset metadata in `outputs/dataset_registry.json`.
- **Capabilities:**
  - Dynamic dataset switching via header dropdown.
  - One-click dataset activation for all analytics and OLAP queries.
  - Safe deletion: Deletes metadata, processed CSVs, and isolated DuckDB warehouse files (`warehouse_<id>.duckdb`) with protection preventing removal of the default benchmark dataset.

### 6.6 Star Schema Cloud ETL Pipeline (PostgreSQL / Supabase)
- **Module:** `src.warehouse.etl_engine.StarSchemaETL`, `migrations/001_star_schema.sql`
- **Capabilities:**
  - Idempotent bulk loading: Ingests normalized records using surrogate key lookups.
  - Transaction atomicity: Uses transactional blocks (`BEGIN ... COMMIT`) to prevent partial loads.
  - Cloud connection resilience: Gracefully detects missing or placeholder Supabase credentials and switches to local DuckDB or in-memory analytics.

### 6.7 Exploratory Data Analysis (EDA) & Commercial Insights
- **Module:** `src.analytics.eda_engine.EDAEngine`, UI Tab `pane-eda`
- **Key Metrics & Analyses:**
  - **Core Business KPIs:** Total Revenue, Total Units Sold, Total Transactions, Distinct SKUs, Unique Customers.
  - **Mathematically Verified Average Order Value (AOV):**
    $$\text{AOV} = \frac{\text{Total Validated Revenue}}{\text{Total Distinct Invoices}}$$
  - **Monthly & Quarterly Revenue Trends:** Period-over-period growth rates, order volumes, and revenue share.
  - **Top Products by Revenue:** Ranked product table with descriptions and portfolio share.
  - **Geographic Distribution:** Breakdown of sales, orders, and customer density across countries.
  - **Shopping Seasonality:** Heatmap of sales by Day of Week and Peak Purchasing Hours.
  - **Customer Spend Distribution & Pareto Analysis:** Evaluates customer concentration (e.g., verifying if the top 20% of accounts generate ~80% of revenue).

### 6.8 RFM Customer Segmentation Engine (K-Means Clustering)
- **Module:** `src.analytics.rfm_engine.RFMEngine`, UI Tab `pane-rfm`
- **Algorithmic Methodology:**
  1. **Raw Feature Extraction:**
     - **Recency ($R$):** Days elapsed between the customer's most recent transaction and the global dataset reference date.
     - **Frequency ($F$):** Total count of unique completed invoices.
     - **Monetary ($M$):** Total net revenue generated by the customer.
  2. **Feature Transformation:** Applies logarithmic transformation $\log(x + 1)$ to eliminate extreme right-skew in financial distributions.
  3. **Normalization:** Standardizes features using `StandardScaler` ($\mu = 0, \sigma = 1$).
  4. **Unsupervised Clustering:** Executes $K$-Means clustering with $k=4$ and fixed deterministic random state (`random_state=42`).
  5. **Semantic Archetype Mapping with Recency Guardrails:**
     - `Champions`: Low Recency (recent buyers), High Frequency, High Monetary Spend.
     - `Loyal Customers`: Moderate Recency, Moderate-to-High Frequency, Consistent Spend.
     - `At Risk`: **Recency $> 180$ days**. Strict guardrails ensure that high-historic-spend customers who have not ordered in over 6 months are classified as "At Risk" rather than "Champions".
     - `Hibernating`: High Recency, Low Frequency, Low Lifetime Monetary Value.

### 6.9 Repeat-Purchase Predictive Machine Learning (Zero-Leakage)
- **Module:** `src.analytics.repeat_purchase_ml.RepeatPurchaseML`, UI Tab `pane-ml`
- **Problem Formulation:** Binary classification predicting whether an active customer will place another order within a subsequent 30-day temporal window ($Y \in \{0, 1\}$).
- **Zero Lookahead Leakage Guarantee:**
  - Divides longitudinal data into an **Observation Window** (historical feature aggregation) and a distinct **Prediction Window** (target label evaluation).
  - Prevents test-set feature leakage by fitting scalers solely on the training split.
- **Model Benchmark:**
  - `DummyClassifier` (Empirical baseline predicting majority class).
  - `LogisticRegression` (Interpretable linear benchmark with $L_2$ regularization).
  - `RandomForestClassifier` (Non-linear ensemble with 100 decision trees).
- **Evaluation Metrics:** Accuracy, Precision, Recall, $F_1$-Score, ROC-AUC, and Confusion Matrix.
- **Feature Importance:** Ranks top predictive signals (Recency, Frequency, Monetary, Average Basket Size, Product Diversity).

### 6.10 Market Basket Analysis & Product Bundle Recommender (Apriori)
- **Module:** `src.analytics.market_basket.MarketBasketEngine`, UI Tab `pane-basket`
- **Algorithmic Engine:** Apriori algorithm via `mlxtend.frequent_patterns`.
- **Filtering & Hygiene:** Excludes non-merchandise service codes (`POST`, `D`, `M`, `BANK CHARGES`, `AMAZON FEE`, `MANUAL`, `CRUK`).
- **Core Association Metrics:**
  $$\text{Support}(A \rightarrow B) = P(A \cap B) = \frac{\text{Count}(A \cup B)}{\text{Total Transactions}}$$
  $$\text{Confidence}(A \rightarrow B) = P(B \mid A) = \frac{\text{Support}(A \cup B)}{\text{Support}(A)}$$
  $$\text{Lift}(A \rightarrow B) = \frac{\text{Confidence}(A \rightarrow B)}{\text{Support}(B)} = \frac{P(A \cap B)}{P(A) \cdot P(B)}$$
- **Strict Threshold Preservation:** Executes queries with user-specified Minimum Support and Minimum Confidence without adaptive fallback lowering.
- **Interactive Companion Recommender:** Search interface allowing users to input any SKU or product description to retrieve companion items with high Lift.

### 6.11 Self-Contained Browser Dashboard & Emerald UI
- **Module:** `src.app.static.index.html`, `src.app.static.styles.css`, `src.app.static.app.js`
- **Design Philosophy:** Minimalist, high-contrast, emerald-green aesthetic (`#059669`, `#10b981`, `#0f172a`, `#f8fafc`).
- **Layout & Structure:** Fixed top header with live dataset selector, status pill, and upload button; tab navigation bar switching between 6 dedicated functional views.
- **Zero-Build Deployment:** Standalone Vanilla HTML5/CSS3/ES6+ served directly by FastAPI's `StaticFiles` without requiring Vite, Webpack, or Node.js.

---

## 7. Deep-Dive Specification: Multi-Dimensional OLAP Engine & 3D WebGL Cube

### 7.1 Analytical Hierarchies & Dimension Definitions
The OLAP Engine models data across three primary analytical axes:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           OLAP DIMENSIONAL HIERARCHIES                      │
└─────────────────────────────────────────────────────────────────────────────┘

    TIME AXIS (X)                 GEOGRAPHY AXIS (Y)            PRODUCT AXIS (Z)
  ┌───────────────┐               ┌───────────────┐             ┌───────────────┐
  │   All Time    │               │ All Countries │             │ All Products  │
  └───────┬───────┘               └───────┬───────┘             └───────┬───────┘
          │ (Roll-up / Drill-down)        │                             │
          ▼                               ▼                             ▼
  ┌───────────────┐               ┌───────────────┐             ┌───────────────┐
  │     Year      │               │    Country    │             │  Product SKU  │
  └───────┬───────┘               └───────────────┘             └───────────────┘
          │
          ▼
  ┌───────────────┐
  │    Quarter    │
  └───────┬───────┘
          │
          ▼
  ┌───────────────┐
  │     Month     │
  └───────┬───────┘
          │
          ▼
  ┌───────────────┐
  │      Day      │
  └───────────────┘
```

1. **Time Dimension ($T$):**
   - Levels: `All Time` $\rightarrow$ `Year` $\rightarrow$ `Quarter` $\rightarrow$ `Month` $\rightarrow$ `Day`
   - SQL Mapping: `d.year`, `CONCAT(d.year, '-Q', d.quarter)`, `CONCAT(d.year, '-', LPAD(d.month, 2, '0'))`, `d.full_date`
2. **Geography Dimension ($G$):**
   - Levels: `All Countries` $\rightarrow$ `Country`
   - SQL Mapping: `g.country`
3. **Product Dimension ($P$):**
   - Levels: `All Products` $\rightarrow$ `Product SKU`
   - SQL Mapping: `p.stock_code`

### 7.2 Mathematical & Algebraic OLAP Operations

| Operation | Mathematical Formulation | Practical Business Action |
| :--- | :--- | :--- |
| **Roll-Up** | Ascend hierarchy: $\text{Level}_i \rightarrow \text{Level}_{i+1}$ (e.g., $\text{Month} \rightarrow \text{Quarter}$) | Summarizes data by climbing up to higher conceptual levels. |
| **Drill-Down** | Descend hierarchy: $\text{Level}_{i+1} \rightarrow \text{Level}_i$ with filter $D = d_k$ | Deconstructs summary metrics into granular components. |
| **Slice** | Fix 1 dimension to 1 value: $\sigma_{D_i = v}(C)$ reducing $\mathbb{R}^3 \rightarrow \mathbb{R}^2$ | Isolates a 2D cross-tabulation plane (e.g., Year 2010 only). |
| **Dice** | Bounded sub-cube: $\sigma_{D_1 \in V_1 \land D_2 \in V_2 \land D_3 \in V_3}(C)$ | Focuses on a sub-cube across specific members on multiple axes. |
| **Pivot** | Coordinate permutation: $(A_1, A_2, A_3) \rightarrow (A_2, A_1, A_3)$ | Rotates axes to view data from different analytical perspectives. |
| **CUBE** | Grouping power set: $2^N$ grouping sets $\mathcal{P}(\{T, G, P\})$ | Computes all combinations of subtotals and the grand total. |

### 7.3 DuckDB ANSI SQL Generation Engine
The OLAP Engine compiles frontend state objects (`OlapState`) into optimized ANSI SQL queries executed directly against DuckDB.

#### Example 1: Bounded Base Grid Query (Slice / Dice)
```sql
SELECT 
    CONCAT(CAST(d.year AS VARCHAR), '-Q', CAST(d.quarter AS VARCHAR)) AS dim_time,
    g.country AS dim_geo,
    p.stock_code AS dim_prod,
    0 AS g_time,
    0 AS g_geo,
    0 AS g_prod,
    SUM(f.total_revenue) AS revenue,
    SUM(f.quantity) AS quantity,
    COUNT(DISTINCT f.invoice_no) AS invoices
FROM fact_sales f
JOIN dim_date d ON f.date_key = d.date_key
JOIN dim_geography g ON f.geography_key = g.geography_key
JOIN dim_product p ON f.product_key = p.product_key
WHERE d.year IN (2010, 2011)
  AND g.country IN ('United Kingdom', 'Germany', 'France')
  AND p.stock_code IN ('85123A', '22423', '85099B')
GROUP BY 
    CONCAT(CAST(d.year AS VARCHAR), '-Q', CAST(d.quarter AS VARCHAR)),
    g.country,
    p.stock_code
ORDER BY revenue DESC;
```

#### Example 2: ANSI SQL `GROUP BY CUBE` Query with `GROUPING()` Flags
```sql
SELECT 
    CAST(d.year AS VARCHAR) AS dim_time,
    g.country AS dim_geo,
    p.stock_code AS dim_prod,
    GROUPING(CAST(d.year AS VARCHAR)) AS g_time,
    GROUPING(g.country) AS g_geo,
    GROUPING(p.stock_code) AS g_prod,
    SUM(f.total_revenue) AS revenue,
    SUM(f.quantity) AS quantity,
    COUNT(DISTINCT f.invoice_no) AS invoices
FROM fact_sales f
JOIN dim_date d ON f.date_key = d.date_key
JOIN dim_geography g ON f.geography_key = g.geography_key
JOIN dim_product p ON f.product_key = p.product_key
WHERE CAST(d.year AS VARCHAR) IN ('2009', '2010', '2011')
  AND g.country IN ('United Kingdom', 'EIRE', 'Germany')
  AND p.stock_code IN ('85123A', '22423', '47566')
GROUP BY CUBE (
    CAST(d.year AS VARCHAR),
    g.country,
    p.stock_code
)
ORDER BY g_time, g_geo, g_prod, revenue DESC;
```

### 7.4 Multi-Level Aggregation Invariant & Penny Reconciliation
To ensure total accuracy, every OLAP query response includes an **Integrity Verification Object**. DuckDB executes three distinct SQL aggregation pathways and compares their totals in integer pence:
1. Base Table Aggregation: `SELECT SUM(total_revenue) FROM fact_sales`
2. Hierarchical Roll-Up: `SELECT SUM(total_revenue) FROM fact_sales f JOIN dim_date d ON f.date_key = d.date_key GROUP BY ROLLUP(d.year) HAVING GROUPING(d.year) = 1`
3. Power-Set Grand Total: `SELECT SUM(total_revenue) FROM fact_sales GROUP BY GROUPING SETS (())`

$$\text{Pence}_{\text{Base}} = \text{Pence}_{\text{Rollup}} = \text{Pence}_{\text{Cube}} = \lfloor \text{Total Revenue} \times 100 + 0.5 \rfloor$$

If all three integer values match, `totals.integrity_check.pence_match` returns `true`, triggering the green **"Equal to the penny"** verification badge in the UI.

### 7.5 Interactive 3D WebGL Voxel Cube Architecture
- **Library Stack:** Three.js r128 + `OrbitControls.js`.
- **Canvas Container:** `#olap-canvas-host` embedded within a dedicated viewport card.
- **Voxel Representation:**
  - Each non-empty analytical cell $(t_i, g_j, p_k)$ is rendered as a 3D Box Mesh (`THREE.BoxGeometry`).
  - **Spacing:** $1.4\times$ unit step size, producing structured gaps between cubes for visual depth.
  - **Coordinate Normalization:** Coordinates are centered around origin $(0, 0, 0)$ via offset $\text{offset}_d = -(N_d - 1) \cdot \frac{\text{step}}{2}$.
- **Height Scaling Modes:**
  - `linear`: Uniform cubic voxels (standard grid).
  - `sqrt`: Voxel $Y$-height scales proportionally to $\sqrt{\text{Revenue}}$, enhancing visibility of mid-tier sales.
  - `log`: Voxel $Y$-height scales logarithmically $\log(1 + \text{Revenue})$, compressing extreme wholesale spikes.
- **Dynamic Emissive Heatmap Coloring:**
  - Metric values are normalized: $\alpha = \frac{\text{Revenue} - \text{Min}}{\text{Max} - \text{Min}}$.
  - Clamped strictly: $\alpha_{\text{clamped}} = \max(0.0, \min(1.0, \alpha))$.
  - Color gradient interpolates smoothly from deep emerald (`#064e3b`) $\rightarrow$ bright mint (`#10b981`) $\rightarrow$ warm gold (`#f59e0b`).
  - High-value cells emit a subtle glowing aura (`mesh.material.emissive`).
- **Interactive Raycasting & Hover HUD:**
  - Raycaster tracks mouse coordinates over the WebGL canvas.
  - Hovering over any cell displays the **Floating HUD Card**: Revenue (£), Invoice Count, Units Sold, and dimensional coordinates.
  - **Empty-Cell Detection:** When the cursor intersects empty coordinate bounds, the HUD displays `"No transactions"` (£0.00) without throwing null pointer exceptions.
- **WebGL Lifecycle & GPU Resource Cleanup:**
  - On every re-render, previous geometries, materials, line segments, and canvas textures are explicitly deallocated:
    ```javascript
    mesh.geometry.dispose();
    mesh.material.dispose();
    if (mesh.material.map) mesh.material.map.dispose();
    ```
  - **Tab Inactivity Pause:** When switching away from the 3D OLAP tab, `cancelAnimationFrame(olapAnimId)` halts the render loop, reducing GPU/CPU consumption to 0%.

### 7.6 User Interaction Model & Operational Controls
- **OrbitControls:** Left-click drag to rotate; Right-click drag to pan; Scroll wheel to zoom.
- **Axis HUD & Auto-Swap:** Top-left HUD displays active assignments (e.g., $X$: Time, $Y$: Geo, $Z$: Product). Selecting a duplicate axis automatically swaps assignments with a visual warning badge.
- **Operation Bar:** Dedicated quick-action buttons for `Roll-Up`, `Drill-Down`, `Slice`, `Dice`, `Pivot`, `CUBE`, and `Reset Cube`.
- **2D Slice Cross-Tabulation Matrix:** When a dimension is sliced (e.g., fixed to a specific Country or Year), the visualizer extracts the remaining 2D plane into a formatted cross-tabulation table with row/column totals.

---

## 8. RESTful API Specifications & Interface Contracts

All endpoints are served under `/api` and documented via FastAPI's interactive `/docs` Swagger UI.

### 8.1 API Surface Summary

| Route | Method | Tag | Description |
| :--- | :--- | :--- | :--- |
| `/api/datasets/available` | `GET` | Dataset Discovery | Returns list of raw and cleaned datasets in data folders. |
| `/api/datasets/inspect` | `POST` | Dataset Discovery | Inspects CSV/Excel headers, infers column roles, returns preview. |
| `/api/datasets/feasibility` | `POST` | Dataset Discovery | Evaluates dataset feasibility across 13 analytical workloads. |
| `/api/datasets/plan-cleaning` | `POST` | Preprocessing | Generates reviewable cleaning plan without executing mutations. |
| `/api/datasets/universal-upload` | `POST` | Preprocessing | Ingests arbitrary CSV/Excel, executes cleaning, registers in catalog. |
| `/api/preprocessing/audit` | `GET` | Preprocessing | Returns Before vs. After reconciliation metrics and 11-step audit log. |
| `/api/analytics/overview` | `GET` | Analytics | Computes core business KPIs, verified AOV, and date bounds. |
| `/api/analytics/trends` | `GET` | Analytics | Returns monthly and quarterly revenue growth trends. |
| `/api/analytics/products` | `GET` | Analytics | Returns top products by revenue and catalogue share. |
| `/api/analytics/geography` | `GET` | Analytics | Returns regional sales breakdown and international shares. |
| `/api/analytics/seasonality` | `GET` | Analytics | Returns day-of-week and hourly sales distribution. |
| `/api/analytics/customer-distribution`| `GET` | Analytics | Computes customer spend percentiles and Pareto concentration. |
| `/api/analytics/rfm` | `GET` | Analytics | Executes log-transformed $K$-Means clustering ($k=4$). |
| `/api/analytics/repeat-purchase` | `GET` | Analytics | Runs 30-day repeat purchase classification and feature rankings. |
| `/api/analytics/market-basket` | `GET` | Analytics | Mines association rules via Apriori with min support/confidence. |
| `/api/analytics/recommend` | `GET` | Analytics | Retrieves companion products with high Lift for a specified SKU. |
| `/api/olap/query` | `POST` | OLAP Engine | Compiles and executes ANSI SQL query on DuckDB; returns cells & SQL. |
| `/api/olap/operate` | `POST` | OLAP Engine | Applies an OLAP operation to state and returns updated results. |
| `/api/olap/filters` | `GET` | OLAP Engine | Returns distinct members (years, countries, SKUs) from warehouse. |
| `/api/olap/kpis` | `GET` | OLAP Engine | Returns grand total revenue, invoice count, and units sold. |
| `/api/olap/upload-csv` | `POST` | OLAP Engine | Uploads CSV, builds DuckDB star schema, and initializes 3D cube. |
| `/api/olap/datasets` | `GET` | OLAP Engine | Lists all datasets ready for multi-dimensional OLAP querying. |
| `/api/olap/datasets/{id}/activate` | `POST` | OLAP Engine | Activates selected dataset across OLAP engine and dashboard. |
| `/api/olap/datasets/{id}` | `DELETE` | OLAP Engine | Drops DuckDB database file and removes dataset metadata. |
| `/api/health` | `GET` | Health | Reports system health, environment, and warehouse schema status. |

### 8.2 Primary Data Contracts (Pydantic Schemas)

#### `OlapState` (Request & State Management)
```python
class OlapLevels(BaseModel):
    time: str = "year"        # "all" | "year" | "quarter" | "month" | "day"
    geo: str = "country"      # "all" | "country"
    product: str = "product"  # "all" | "product"

class OlapFilters(BaseModel):
    time: List[str] = Field(default_factory=list)
    geo: List[str] = Field(default_factory=list)
    product: List[str] = Field(default_factory=list)
    customers: List[str] = Field(default_factory=list)
    exclude_service_codes: bool = False

class OlapFocus(BaseModel):
    kind: str = "none"        # "none" | "slice" | "dice" | "drilldown" | "cube" | "pivot"
    axis: Optional[str] = None
    value: Optional[str] = None
    members: List[str] = Field(default_factory=list)
    axes: Dict[str, Any] = Field(default_factory=dict)

class OlapState(BaseModel):
    dataset_id: str = "online_retail_ii"
    levels: OlapLevels = Field(default_factory=OlapLevels)
    filters: OlapFilters = Field(default_factory=OlapFilters)
    focus: OlapFocus = Field(default_factory=OlapFocus)
    axisOrder: List[str] = Field(default_factory=lambda: ["time", "geo", "product"])
    measure: str = "revenue"   # "revenue" | "quantity" | "invoices"
    showTotals: bool = False   # CUBE mode with grouping sets
    topN: int = 6              # Visible members per axis (4, 6, 8, 10)
    scale: str = "linear"      # "linear" | "sqrt" | "log"
```

#### `OlapQueryResponse` (Response Structure)
```json
{
  "axes": {
    "time": [{"key": "2010", "label": "2010", "level": "year"}],
    "geo": [{"key": "United Kingdom", "label": "United Kingdom", "level": "country"}],
    "product": [{"key": "85123A", "label": "85123A — WHITE HANGING HEART", "level": "product"}]
  },
  "cells": [
    {
      "id": "time:2010_geo:United Kingdom_prod:85123A",
      "coords": {"time": "2010", "geo": "United Kingdom", "product": "85123A"},
      "revenue": "94215.30",
      "quantity": 12850,
      "invoices": 1840,
      "grouping": {"time": 0, "geo": 0, "product": 0},
      "is_empty": false
    }
  ],
  "totals": {
    "grand_total": "17374804.27",
    "row_count": 779425,
    "cell_count": 216,
    "integrity_check": {
      "base_table_total": "17374804.27",
      "rollup_total": "17374804.27",
      "cube_total": "17374804.27",
      "pence_match": true
    }
  },
  "sql": "SELECT ... GROUP BY CAST(d.year AS VARCHAR), g.country, p.stock_code",
  "meta": {
    "op": "query",
    "elapsed_ms": 28.4,
    "dataset_id": "online_retail_ii",
    "axisOrder": ["time", "geo", "product"]
  }
}
```

---

## 9. Non-Functional Requirements (NFR)

### 9.1 Performance & Latency SLAs
- **OLAP Query Execution:** P95 response time $\le 150\text{ ms}$ on datasets with $\le 1,500,000$ line items.
- **Initial Page Load:** Complete dashboard render in $\le 1.2\text{ s}$ over local/broadband connections.
- **3D Canvas Frame Rate:** Steady $60\text{ FPS}$ during user rotation, panning, and zooming; zero background rendering when the OLAP tab is inactive.

### 9.2 Data Accuracy & Financial Invariants
- All monetary metrics must be calculated using 64-bit precision or `DECIMAL(12, 2)` and returned as formatted strings to prevent IEEE-754 floating-point drift.
- `AOV` must equal $\frac{\sum \text{Revenue}}{\text{Count(Distinct Invoices)}}$ across all reporting views.

### 9.3 Security & Safe Data Handling
- **Path Traversal Defense:** Uploaded file names are strictly sanitized using `Path(filename).name` and regex alphanumeric replacements (`sanitize_dataset_id()`). Raw files are confined to `data/raw/`.
- **Zero Raw File Mutation:** Ingested source files are strictly treated as immutable; all pipeline operations write to isolated output directories (`data/processed/`, `outputs/`).
- **Resource Exhaustion Guardrails:** Upload limits reject files $> 1\text{ GB}$; empty files ($0\text{ bytes}$) trigger HTTP 400 errors.

---

## 10. Edge Cases, Error Handling & Graceful Degradation

| Scenario / Edge Case | System Behavior & Mitigation Strategy |
| :--- | :--- |
| **Missing Cloud Database Credentials** | If Supabase is unconfigured or offline, the platform automatically routes warehouse queries to the embedded local DuckDB engine or in-memory Pandas fallback without throwing fatal errors. |
| **Empty or Single-Item Baskets** | The Market Basket Engine checks for multi-item co-purchases before running Apriori. If fewer than 2 multi-item orders exist, it returns `NOT_SUPPORTED` with a clear explanation rather than raising an index error. |
| **High Skew / Extreme Outliers** | Authentic wholesale orders (e.g., single orders of 10,000 units) are profiled via non-destructive IQR fences ($Q_1 - 1.5\text{IQR}, Q_3 + 1.5\text{IQR}$) and logged in audit reports, preserving genuine commercial revenue. |
| **Lapsed High-Monetary Buyers** | Customers with recency $> 180$ days are intercepted by RFM semantic guardrails and assigned to "At Risk", preventing dormant wholesale accounts from receiving "Champions" status. |
| **Duplicate Axis Selection in 3D Cube** | If a user selects `Region` for both $X$ and $Z$ axes, `initOLAP()` automatically detects the conflict, swaps the previous axis, and displays an alert badge. |
| **Empty Grid Cells (Zero Sales)** | Cells with no transaction records are explicitly rendered with dashed wireframes and assigned zero revenue; raycasting displays `"No transactions"` rather than crashing. |
| **Browser Tab Navigation** | When the user switches away from the 3D OLAP tab, `stopOlapAnimation()` cancels the `requestAnimationFrame` loop, conserving GPU resources. |

---

## 11. Verification, Quality Assurance & Acceptance Criteria

### 11.1 Test Suite Topology & Coverage
The codebase enforces automated testing via `pytest`. All 79 regression tests across 8 modular test suites must achieve a 100% pass rate prior to release:

```text
tests/
├── test_dataset_discovery.py       # Phase 1: Upload, role inference & profiling (17 tests)
├── test_preprocessing.py            # Phase 2: 11-step cleaning & IQR outlier logic (26 tests)
├── test_universal_upload.py        # Universal Ingestion & 13-workload evaluator (10 tests)
├── test_eda_analytics.py           # Phase 3: Overview KPIs, AOV, seasonality, Pareto (9 tests)
├── test_customer_ml.py             # Phase 4: RFM K-Means & repeat-purchase ML (5 tests)
├── test_market_basket.py           # Phase 5: Apriori mining & bundle recommender (4 tests)
├── test_warehouse_etl.py           # Phase 6 & 7: PostgreSQL Star Schema & ETL (14 tests)
└── test_olap_engine.py             # Phase 9: SQL OLAP, rollup, cube & invariants (13 tests)
```

### 11.2 Feature Acceptance Criteria Checklist

- [x] **Universal Ingestion:** Correctly identifies column roles across CSV and multi-sheet Excel files.
- [x] **Reproducible Preprocessing:** Accurately prunes cancellation invoices (`C` prefix) and non-positive prices/quantities.
- [x] **Audit Dashboard:** Displays an 8-metric Before vs. After reconciliation matrix and an 11-stage pipeline audit log.
- [x] **Star Schema Warehouse:** Implements `dim_date`, `dim_product`, `dim_customer`, `dim_geography`, and `fact_sales`.
- [x] **Mathematical Integrity:** Base Table Revenue matches Rollup and Cube totals to the exact penny.
- [x] **3D OLAP Cube Visualizer:** Renders an interactive 3D voxel grid in WebGL with raycasting tooltips, axis swap protection, and GPU disposal on re-render.
- [x] **RFM Clustering:** Implements log-transformed $K$-Means ($k=4$) with strict recency guardrails.
- [x] **Repeat Purchase ML:** Benchmarks Baseline, Logistic Regression, and Random Forest over a 30-day window without lookahead leakage.
- [x] **Apriori Mining:** Extracts association rules without modifying user-selected support or confidence thresholds.

---

## 12. Deployment, Environment & Operational Configuration

### 12.1 Environment Configuration (`.env`)
```bash
# Application Configuration
PROJECT_NAME="Smart Retail Intelligence Engine"
VERSION="2.0.0"
ENVIRONMENT="development"
DEBUG=True
API_V1_STR="/api"

# Server Host & Port
HOST="127.0.0.1"
PORT=8000

# Cloud Relational Warehouse (Supabase / PostgreSQL)
SUPABASE_URL="https://your-project.supabase.co"
SUPABASE_KEY="your-anon-key"
DATABASE_URL="postgresql://postgres:[YOUR-PASSWORD]@db.your-project.supabase.co:5432/postgres"

# Data Directories & Persistence
DATA_DIR="./data"
DATA_RAW_DIR="./data/raw"
DATA_PROCESSED_DIR="./data/processed"
DATA_WAREHOUSE_DIR="./data/warehouse"
OUTPUTS_DIR="./outputs"
```

### 12.2 Launch & Execution Procedures
To start the FastAPI backend service and serve the integrated dashboard:

```bash
# 1. Activate Python virtual environment
source venv/bin/activate  # Or `venv\Scripts\activate` on Windows

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch application server via Uvicorn
uvicorn src.app.main:app --host 127.0.0.1 --port 8000 --reload

# 4. Access Interactive Dashboard & Documentation
# Dashboard: http://127.0.0.1:8000/
# API Swagger Docs: http://127.0.0.1:8000/docs
```

---

## 13. Future Roadmap & Post-MVP Enhancements

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                       POST-MVP DEVELOPMENT ROADMAP                          │
└─────────────────────────────────────────────────────────────────────────────┘
       │
       ├─► Milestone 1 (Streaming & Real-Time Ingestion)
       │   - Apache Kafka / RabbitMQ consumer integration.
       │   - Micro-batch incremental micro-table loads into DuckDB.
       │
       ├─► Milestone 2 (Advanced Customer Lifetime Value Modeling)
       │   - Implementation of BG/NBD and Gamma-Gamma predictive models.
       │   - Dynamic discount elasticity scoring.
       │
       ├─► Milestone 3 (Distributed Cloud OLAP Execution)
       │   - ClickHouse / Apache Pinot backend connectors for billion-row datasets.
       │   - Parquet partition pruning on Amazon S3 / Google Cloud Storage.
       │
       └─► Milestone 4 (AR/VR Immersive Visualization)
           - WebXR device support for virtual walkthroughs of 3D retail cubes.
           - Hand-tracking gesture controls for spatial slice-and-dice operations.
```

---
*End of Product Requirements Document (PRD). Smart Retail Intelligence Engine v2.0.0.*
