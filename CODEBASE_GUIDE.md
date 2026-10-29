# Smart Retail Intelligence Engine - Codebase Guide

This document provides a comprehensive guide to the **Smart Retail Intelligence Engine** codebase: what the application does, how its architectural layers fit together, how data flows through the system, its HTTP API surface, warehouse schemas, OLAP engine, browser dashboard, and testing methodology.

The application is a Python 3.10+ / FastAPI service that serves both the analytics REST API and the interactive dashboard. All features—from dataset profiling to 3D multidimensional OLAP cubes—are served self-contained without requiring an external Node.js build process.

---

## 1. Executive Summary & Capabilities

Smart Retail Intelligence is an enterprise-grade retail analytics and data warehousing platform. It accepts CSV and Excel transaction logs, validates data quality, executes reproducible 11-step cleaning pipelines, manages dataset catalogs, loads dimensional star schemas into cloud/relational warehouses (Supabase/PostgreSQL), executes multidimensional OLAP operations (roll-up, drill-down, slice, dice), and renders an interactive 3D OLAP Cube visualizer alongside advanced retail data mining dashboards.

### Core Capabilities

- **Multi-Dataset Management & Ingestion:**
  - Automatic schema discovery and canonical column role inference.
  - Non-destructive dataset profiling and capability suitability assessments.
  - Dynamic upload and registration of arbitrary retail transaction logs.
  - Dataset switching, activation, and one-click removal with automatic fallback.
- **Reproducible Retail Preprocessing:**
  - 11-step cleaning pipeline (cancellation removal, numeric normalization, exact deduplication, temporal engineering, non-destructive IQR outlier profiling).
  - Cleaned transaction and market-basket pair export.
- **Exploratory Data Analysis (EDA):**
  - Core retail KPIs: Revenue, Units, Orders, SKUs, and verified Average Order Value (AOV = Revenue / Orders).
  - Monthly/quarterly growth trends, Pareto customer concentration, geographical breakdown, and temporal seasonality.
- **Customer Segmentation (RFM + K-Means):**
  - Recency, Frequency, Monetary log-transformed and standardized clustering.
  - Semantic guardrails ensuring lapsed customers (e.g., Recency > 300 days) are never misclassified as "Champions".
- **Predictive Machine Learning:**
  - Repeat-purchase classification over a 30-day temporal observation window.
  - Empirical baseline evaluation (`DummyClassifier`) bench-marking Logistic Regression and Random Forest models with normalized feature importances.
- **Market Basket Analysis (Apriori):**
  - Association rule mining with strict user threshold adherence (`allow_adaptive_fallback=False` by default).
  - Support, Confidence, Lift calculations, and cross-sell product bundle recommendations.
- **Cloud Data Warehousing & ETL (Phases 6 & 7):**
  - Idempotent ETL pipeline loading normalized star schemas into Supabase / PostgreSQL.
  - Star schema dimensions (`dim_date`, `dim_customer`, `dim_product`, `dim_geography`) and partitioned fact table (`fact_sales`).
- **Multidimensional OLAP & 3D Cube Visualizer (Phases 9 & 10):**
  - Hybrid SQL + In-Memory OLAP Engine supporting roll-up, drill-down, slice, and dice across 5 analytical hierarchies.
  - WebGL Three.js 3D OLAP Cube Visualizer with interactive cell selection, camera orbit controls, and live slice aggregation.

---

## 2. High-Level Architecture

```text
       CSV / Excel Retail Uploads or Benchmark Data
                            |
                            v
                      DatasetLoader
                            |
                            v
            SchemaDetector + ColumnRoleDetector
                            |
             +--------------+--------------+
             |                             |
             v                             v
     DatasetProfiler              PreprocessingPipeline
             |                             |
             v                             v
   SuitabilityEvaluator           Cleaned + Basket CSV
                                           |
                                           v
                                    DatasetRegistry
                           (outputs/dataset_registry.json)
                                           |
                      +--------------------+--------------------+
                      |                                         |
                      v                                         v
               DatasetResolver                         StarSchemaETLLoader
                      |                                (Supabase PostgreSQL)
     +----------------+----------------+                        |
     |                |                |                        v
     v                v                v               dim_* + fact_sales
  EDAEngine       RFMEngine     RepeatPurchaseML                |
     |                |                |                        |
     +----------------+----------------+                        |
                      |                                         |
                      v                                         v
              MarketBasketEngine                      src/olap (OLAP cube)
                      |                             (DuckDB CUBE/ROLLUP SQL)
                      +--------------------+--------------------+
                                           |
                                           v
                                   FastAPI Routers
                      (/api/datasets, /api/preprocessing,
                       /api/analytics, /api/warehouse, /api/olap)
                                           |
                                           v
                              Interactive HTML5/CSS3/JS
                            Browser Dashboard + 3D WebGL
```

The application entry point is [`src/app/main.py`](src/app/main.py). It:
1. Loads settings from `.env` via [`src/config.py`](src/config.py).
2. Configures CORS middleware for seamless local and remote access.
3. Mounts static assets (`/static`) serving [`index.html`](src/app/static/index.html), [`styles.css`](src/app/static/styles.css), and [`app.js`](src/app/static/app.js).
4. Registers routers under `/api`:
   - `datasets_router`: Dataset discovery and profiling.
   - `preprocessing_router`: Cleaning pipeline, dataset registration, activation, and deletion.
   - `analytics_router`: EDA, RFM clustering, predictive ML, and market basket analysis.
   - `warehouse_router`: Supabase star schema ETL, warehouse health, and dimensional queries.
   - `olap_router`: Multidimensional queries, rollup, drilldown, slice, dice, and 3D cube coordinates.
5. Serves health checks at `/api/health` and the landing page at `/` and the workspace UI at `/dashboard`.

---

## 3. Directory Layout

```text
.
├── data/
│   ├── raw/                           Original CSV/Excel uploads & benchmark data
│   └── processed/                     Cleaned transaction & basket CSV files
├── migrations/
│   ├── duckdb/001_retail_star_schema.sql  DuckDB star schema, applied to every dataset version (source of truth)
│   ├── registry/001_initial.sql       SQLite dataset/version/job registry
│   └── 001_star_schema.sql            Optional Supabase/Postgres export DDL (POST /api/warehouse/migrate only)
├── outputs/
│   ├── dataset_registry.json          Catalog of registered datasets and active flag
│   ├── preprocessing/                 Cleaning audit summary & data quality CSVs
│   └── profiling/                     Profiling JSON and Markdown reports
├── src/
│   ├── config.py                      Pydantic settings and environment variables
│   ├── analytics/                     Analytical and machine learning engines
│   │   ├── dataset_resolver.py        Dynamic input adapter & column role resolver
│   │   ├── eda_engine.py              Exploratory Data Analysis & retail KPI engine
│   │   ├── market_basket.py           Apriori association rules & recommendation engine
│   │   ├── repeat_purchase_ml.py      30-day repeat purchase ML (LR, RF, Baseline)
│   │   └── rfm_engine.py              K-Means RFM segmentation with semantic guards
│   ├── app/                           FastAPI Web Application
│   │   ├── main.py                    App initialization, middleware, router mounts
│   │   ├── routers/                   API endpoint implementations
│   │   │   ├── analytics.py           EDA, RFM, ML, and basket mining endpoints
│   │   │   ├── datasets.py            File inspection, profiling, universal upload
│   │   │   ├── olap.py                Multidimensional OLAP & 3D cube endpoints
│   │   │   ├── preprocessing.py       Pipeline execution, registry management, deletion
│   │   │   └── warehouse.py           Supabase ETL triggers, KPI rollups, table counts
│   │   ├── schemas/                   Pydantic request & response schemas
│   │   │   ├── analytics_schemas.py   Analytical request/response models
│   │   │   ├── dataset_schemas.py     Profiling & dataset models
│   │   │   ├── preprocessing_schemas.py Preprocessing run & registry models
│   │   │   └── warehouse_schemas.py   ETL, dimension, and OLAP query schemas
│   │   └── static/                    Dashboard frontend
│   │       ├── app.js                 Client application logic, Chart.js & Three.js
│   │       ├── index.html             Tabbed single-page dashboard with 3D canvas
│   │       └── styles.css             Curated emerald-green design system & responsive UI
│   ├── preprocessing/                 Data cleaning & catalog management
│   │   ├── dataset_registry.py        Persistent JSON dataset registry & lifecycle
│   │   ├── pipeline.py                Reproducible 11-step retail pipeline
│   │   └── universal_cleaner.py       Adaptive tabular cleaning for arbitrary schemas
│   ├── profiling/                     Automated data quality & schema profiling
│   │   ├── column_role_detector.py    Semantic role detector
│   │   ├── data_loader.py             Multi-encoding file loader & sheet stacker
│   │   ├── profiler.py                Automated data quality profiler
│   │   ├── schema_detector.py         Canonical retail column matching
│   │   └── suitability_evaluator.py   8-point DMDW task feasibility evaluator
│   └── warehouse/                     Data warehousing & multidimensional OLAP
│       (OLAP moved to src/olap/ in Stage 3: hierarchy, state, operations, sql, engine)
│       ├── session_preprocessor.py    Web/app session validation, dedup & encoding
│       ├── star_schema_etl.py         Idempotent chunked ETL loader for Supabase
│       └── supabase_client.py         Supabase client factory & connection pooling
├── tests/                             Automated test suite (pytest)
│   ├── conftest.py                    Global fixtures and dataset lifecycle cleanup
│   ├── test_phase1_profiling.py       Phase 1: File inspection, schema & suitability
│   ├── test_phase2_preprocessing.py   Phase 2: Cleaning pipeline, outlier audit, deletion
│   ├── test_phase3_eda.py             Phase 3: EDA metrics, trends, geography, seasonality
│   ├── test_phase4_ml.py              Phase 4: RFM clustering & repeat purchase ML
│   ├── test_phase5_apriori.py         Phase 5: Market basket mining & recommendations
│   ├── test_phase6_warehouse.py       Phase 6/7: Star schema DDL, ETL loader, Supabase
│   ├── test_olap_*.py                 Stage 3 cube: state, engine/API, stress, frontend contract
│   ├── test_benchmark_defects.py      Stage 1 defect checks on the benchmark (EDA/RFM/ML/basket)
│   └── test_universal_pipeline.py     Universal ingestion across arbitrary tabular files
├── package.json                       Frontend asset specifications (Three.js)
├── requirements.txt                   Python dependencies
└── readme.md                          Project introduction & quick start guide
```

---

## 4. Configuration & Startup

### Settings ([`src/config.py`](src/config.py))

Environment variables are loaded from `.env` via `pydantic-settings`:

| Setting | Default | Description |
|---|---|---|
| `PROJECT_NAME` | `Smart Retail Intelligence Engine` | Application title |
| `API_V1_STR` | `/api` | Root API route prefix |
| `HOST` | `127.0.0.1` | Local server binding host |
| `PORT` | `8000` | Local server binding port |
| `DATA_RAW_DIR` | `data/raw` | Path for raw input files |
| `DATA_PROCESSED_DIR` | `data/processed` | Path for cleaned datasets |
| `OUTPUTS_DIR` | `outputs` | Path for reports and registry catalog |
| `SUPABASE_URL` | `""` | Supabase Cloud project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | `""` | Supabase service-role secret key |
| `SUPABASE_DB_HOST` | `""` | Direct PostgreSQL host |
| `SUPABASE_DB_PORT` | `5432` | PostgreSQL port |
| `SUPABASE_DB_NAME` | `postgres` | Database name |
| `SUPABASE_DB_USER` | `postgres` | Database user |
| `SUPABASE_DB_PASSWORD` | `""` | Database password |

> [!NOTE]
> If Supabase credentials are not configured in `.env`, the system operates in resilient local fallback mode: all analytics and OLAP operations execute in-memory using Pandas, while warehouse ETL routes report current connection readiness.

### Running the Application

```powershell
# 1. Activate virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch application server
uvicorn src.app.main:app --reload --host 127.0.0.1 --port 8000
```

Access:
- **Landing page:** http://127.0.0.1:8000/
- **Interactive Dashboard:** http://127.0.0.1:8000/dashboard
- **Interactive Swagger Docs:** http://127.0.0.1:8000/docs
- **ReDoc Documentation:** http://127.0.0.1:8000/redoc
- **System Health:** http://127.0.0.1:8000/api/health

---

## 5. Dataset Management & Lifecycle

### Registry ([`src/preprocessing/dataset_registry.py`](src/preprocessing/dataset_registry.py))

All uploaded, processed, and benchmark datasets are tracked in `outputs/dataset_registry.json`.

- **Registration (`register_dataset`):** Records dataset ID, friendly name, raw/cleaned/basket paths, suitability assessment, cleaning metrics, and active OLAP status.
- **Activation (`set_active_dataset`):** Designates exactly one dataset as the active context for all dashboard analytics and OLAP cubes.
- **Deletion (`delete_dataset`):**
  - Unregisters the dataset from `dataset_registry.json`.
  - Optionally removes uploaded raw and cleaned files from disk.
  - Safeguards repository benchmark files (`online_retail_II.xlsx` and `online_retail_cleaned.csv`) from being deleted.
  - Automatically activates the next available dataset (e.g., `online_retail_ii`) if the deleted dataset was active.

### UI Dropdown & Removal Button

The dashboard header features:
1. `#dataset-select`: Switches active dataset across all tabs.
2. `#btn-remove-dataset`: An alert-guarded button with `.btn-outline-danger` styling directly beside the dropdown. Clicking triggers `DELETE /api/preprocessing/datasets/{dataset_id}`, purges the entry, reloads the dropdown, and refreshes all active tabs.
3. `#btn-upload`: Opens the universal upload modal to ingest, clean, and profile new datasets.

---

## 6. Analytical & Mining Engines

### 6.1 Dataset Resolver ([`src/analytics/dataset_resolver.py`](src/analytics/dataset_resolver.py))

Acts as the single point of entry for all analytical engines. Given an optional `dataset_id`, file path, or in-memory DataFrame:
- Resolves the active or specified dataset from `DatasetRegistry`.
- Discovers semantic column roles (prioritizing `stock_code` as product SKU and `description` as product label).
- Computes `TotalRevenue = Quantity * UnitPrice` if not present.
- Normalizes datetime values.

### 6.2 Exploratory Data Analysis ([`src/analytics/eda_engine.py`](src/analytics/eda_engine.py))

Computes verified retail metrics:
- **Product Catalog Count:** Explicitly counts distinct `stock_code` SKUs (4,631 in benchmark) and distinct `description` values (5,241).
- **Average Order Value (AOV):** Defined strictly as `Total Revenue / Distinct Invoices` (£469.98 in benchmark).
- **Temporal Trends:** Monthly and quarterly revenue and order volumes with month-over-month growth rates.
- **Pareto Concentration:** Evaluates top 20% customer revenue contribution.

### 6.3 Customer RFM Segmentation ([`src/analytics/rfm_engine.py`](src/analytics/rfm_engine.py))

- Calculates per-customer Recency (days since last purchase), Frequency (distinct invoice count), and Monetary value (total spend).
- Applies `log1p` transformations and standard scaling.
- Evaluates K-Means clustering ($k=4$) with silhouette scoring.
- **Semantic Guardrails:** Overrides raw Euclidean cluster labels to guarantee that lapsed customers (e.g., Customer 12346 with recency 326 days) are labeled "At Risk" rather than "Champions".

### 6.4 Repeat Purchase Machine Learning ([`src/analytics/repeat_purchase_ml.py`](src/analytics/repeat_purchase_ml.py))

- Segments transactions by temporal cutoff with a configurable prediction window (default 30 days).
- Engineers RFM features, tenure, and purchase velocity on historical window.
- Trains and benchmarks:
  - `DummyClassifier(strategy="most_frequent")` baseline model.
  - `LogisticRegression(max_iter=1000)`
  - `RandomForestClassifier(n_estimators=100, random_state=42)`
- Evaluates Accuracy, Precision, Recall, F1-Score, and empirical ROC-AUC.
- Normalizes Random Forest feature importances so that all percentage weights strictly sum to 100.0%.

### 6.5 Market Basket Analysis ([`src/analytics/market_basket.py`](src/analytics/market_basket.py))

- Filters out non-merchandise service codes (`POST`, `DOT`, `M`, `BANK CHARGES`).
- Constructs sparse boolean invoice-item transaction matrix.
- Mines frequent itemsets via Apriori algorithm.
- Generates association rules with Support, Confidence, and Lift.
- **Threshold Integrity:** Enforces `allow_adaptive_fallback=False` by default, guaranteeing that user-specified thresholds are strictly respected and accurately reported in the response metadata.

---

## 7. Data Warehousing & OLAP Architecture

### 7.1 Star Schema ([`migrations/duckdb/001_retail_star_schema.sql`](migrations/duckdb/001_retail_star_schema.sql))

The data warehouse follows a dimensional star schema:

```text
              +-------------------+
              |     dim_date      |
              +-------------------+
              | PK date_key       |
              |    full_date      |
              |    year, quarter  |
              |    month, day     |
              |    day_of_week    |
              |    is_weekend     |
              +---------+---------+
                        |
+-------------------+   |   +-------------------+
|   dim_customer    |   |   |    dim_product    |
+-------------------+   |   +-------------------+
| PK customer_key   |   |   | PK product_key    |
|    customer_id    |   |   |    stock_code     |
|    customer_type  |   |   |    description    |
+---------+---------+   |   |    category       |
          |             |   +---------+---------+
          |             |             |
          |    +--------+--------+    |
          +--->|   fact_sales    |<---+
               +-----------------+
               | PK sales_key    |
               | FK date_key     |
               | FK customer_key |
               | FK product_key  |
               | FK geo_key      |
               |    invoice_no   |
               |    quantity     |
               |    unit_price   |
               |    total_amount |
               +--------+--------+
                        |
              +---------+---------+
              |   dim_geography   |
              +-------------------+
              | PK geo_key        |
              |    country        |
              |    region         |
              +-------------------+
```

### 7.2 Star Schema ETL Loader ([`src/warehouse/star_schema_etl.py`](src/warehouse/star_schema_etl.py))

- **Idempotency:** Inserts dimensions using `ON CONFLICT DO NOTHING` or composite natural keys.
- **Chunked Processing:** Streams fact table inserts in configurable batch sizes (default 5,000 rows) to prevent network timeouts.
- **Surrogate Key Resolution:** Maps natural invoice and SKU codes to dimensional surrogate integer keys.

### 7.3 OLAP engine (`src/olap/`, Stage 3)

The cube engine and its API are documented in [`docs/OLAP_API.md`](docs/OLAP_API.md).

**Modules**
- `state.py`: one canonical, validated `OlapState`.
- `operations.py`: pure transitions for roll-up, drill-down (whole axis or member, mixed levels), slice, dice, pivot, CUBE, focus and settings.
- `sql.py`: parameterised statements: ranking with `QUALIFY`, `GROUP BY CUBE` over member buckets with `GROUPING()` flags, a conditional-aggregation pivot, `ROLLUP` and filtered totals.
- `engine.py`: execution on the dataset's read-only DuckDB warehouse, the view contract and the exact-decimal integrity checks.

**Hierarchies**
- Time: All → Year → Quarter → Month → Day.
- Geography: All → Country.
- Product: All → stock code.
- Customer is a filter only.

**Browser modules** (`src/app/static/olap/`)
- `olap-core.js`: roles, layout, transitions and picking (pure; tested with Node).
- `olap-store.js`: state, history and stale-response protection.
- `olap-scene.js`: instanced Three.js rendering.
- `olap-ui.js`: controls and panels.

---

## 8. HTTP API Reference

All routes are mounted under the `/api` prefix.

### Application Health
| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Serves static dashboard HTML |
| `GET` | `/dashboard` | Workspace (deep links: `/dashboard#olap`, `#audit`, …) |
| `GET` | `/api/health` | Service health, Supabase readiness, and active dataset |

### Dataset Discovery & Management
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/datasets/available` | Scans raw and processed directories for datasets |
| `POST` | `/api/datasets/profile` | Profiles a local dataset file |
| `POST` | `/api/datasets/profile/upload` | Profiles an uploaded CSV/Excel file in-memory |
| `POST` | `/api/datasets/universal-upload` | Ingests, cleans, profiles, and registers arbitrary tabular file |
| `DELETE` | `/api/datasets/{dataset_id}` | Removes dataset from catalog and purges associated files |

### Preprocessing & Registry
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/preprocessing/upload` | Runs 11-step retail pipeline on uploaded file |
| `POST` | `/api/preprocessing/run` | Runs pipeline on existing local file |
| `GET` | `/api/preprocessing/report` | Returns cleaning audit summary and data quality report |
| `GET` | `/api/preprocessing/audit` | Returns verified Before vs After dataset cleaning metrics, step-by-step transformation breakdown, retention rate %, and quality improvements |
| `GET` | `/api/preprocessing/status` | Returns OLAP readiness and active dataset metadata |
| `GET` | `/api/preprocessing/datasets` | Lists all registered datasets in catalog |
| `POST` | `/api/preprocessing/set-active/{dataset_id}` | Sets active dataset for OLAP and analytics |
| `POST` | `/api/preprocessing/datasets/{dataset_id}/activate` | Alias for activation |
| `DELETE` | `/api/preprocessing/datasets/{dataset_id}` | Removes dataset from catalog and purges associated files |

### Analytics & Machine Learning
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/analytics/eda/overview` | Core retail KPIs (Revenue, SKUs, AOV, Orders) |
| `GET` | `/api/analytics/eda/trends` | Monthly and quarterly revenue and growth trends |
| `GET` | `/api/analytics/eda/products` | Top products and category rankings |
| `GET` | `/api/analytics/eda/geography` | Geographic revenue breakdown |
| `GET` | `/api/analytics/eda/seasonality` | Day-of-week and hourly seasonality profiles |
| `GET` | `/api/analytics/eda/customer-distribution` | Customer spend tiers and Pareto distribution |
| `POST` | `/api/analytics/eda/run` | Full EDA execution report |
| `POST` | `/api/analytics/rfm/run` | Executes RFM clustering ($k=4$) with semantic guardrails |
| `GET` | `/api/analytics/rfm/segments` | Returns customer segment distribution |
| `POST` | `/api/analytics/repeat-purchase/train` | Trains and benchmarks repeat-purchase models |
| `POST` | `/api/analytics/basket/mine` | Mines association rules with strict threshold integrity |
| `GET` | `/api/analytics/basket/rules` | Retrieves cached association rules |
| `GET` | `/api/analytics/basket/recommend` | Retrieves cross-sell product bundle recommendations |

### Cloud Warehouse & Star Schema ETL
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/warehouse/etl/run` | Triggers idempotent ETL loading into Supabase |
| `GET` | `/api/warehouse/etl/status` | Returns latest ETL execution metadata |
| `GET` | `/api/warehouse/health` | Validates Supabase connection and table counts |
| `GET` | `/api/warehouse/kpis/summary` | Queries high-performance star schema aggregate KPIs |
| `GET` | `/api/warehouse/dimensions/summary` | Returns record counts for all star schema dimensions |

### Multidimensional OLAP & 3D Cube

See [`docs/OLAP_API.md`](docs/OLAP_API.md): `GET /api/olap/meta`, `POST /api/olap/query`, `POST /api/olap/operate`, `GET /api/olap/customers`, `GET /api/olap/kpis`.

---|---|---|
| `GET` | `/api/olap/config` | Retrieves available dimensions, hierarchies, and metrics |
| `POST` | `/api/olap/query` | Executes slice, dice, rollup, or drilldown queries |
| `POST` | `/api/olap/cube/3d-data` | Generates 3D cell coordinates and metrics for WebGL |
| `GET` | `/api/olap/analytics` | Executes roll-up, drill-down, slice, dice, and pivot aggregations |
| `GET` | `/api/olap/dimensions` | Lists dimensional values for UI filter dropdowns |
| `POST` | `/api/olap/upload` | Uploads CSV directly for ad-hoc OLAP cube analysis |

---

## 9. Browser Dashboard & 3D Visualizer

The frontend is served from `src/app/static/`:
- **HTML:** [`index.html`](src/app/static/index.html) — Semantic HTML5 layout with accessible navigation, modal dialogs, and 3D canvas viewport.
- **CSS:** [`styles.css`](src/app/static/styles.css) — Custom emerald-green design system (`#059669`, `#10b981`, `#ecfdf5`), dark glassmorphism, responsive data grids, and button variants.
- **JavaScript:** [`app.js`](src/app/static/app.js) — Single-page application logic, Chart.js visualizations, Three.js WebGL scene management with auto-pausing on tab switch, and dynamic state reactivity.

### Dashboard Tabs

1. **Tab 1 — Overview & EDA:**
   - KPI summary cards with dynamic `#data-badge` validation.
   - Monthly and quarterly revenue trajectory charts.
   - Top SKU rankings, geographic tables, and hourly seasonality heatmaps.
2. **Tab 2 — Data Quality & Preprocessing Audit:**
   - Before vs. After cleaning comparison matrix (records, columns, nulls, duplicates, invalid records, customers, products, dates).
   - Dataset retention rate KPI card and progress bar indicator.
   - Quality improvement metrics (100% missing value handled, 100% deduplicated, 100% invalid records pruned, non-destructive IQR outlier policy).
   - Step-by-step 11-stage pipeline transformation breakdown table.
3. **Tab 3 — Customer Segments (RFM):**
   - Cluster distribution cards (Champions, Loyal, At Risk, Hibernating).
   - Recency vs. Frequency scatter representations.
   - Customer profile tables with semantic classification tags and strict recency guardrails.
4. **Tab 4 — Repeat Purchase ML:**
   - 30-day temporal observation model comparisons.
   - Empirical Dummy Baseline vs. Logistic Regression vs. Random Forest.
   - Normalized feature importance bars (summing to 100.0%) and confusion matrix.
5. **Tab 5 — Market Basket Analysis:**
   - Interactive Support and Confidence slider controls.
   - Association rule table with Sort by Lift, Support, or Confidence.
   - Frequent itemset bundles and cross-sell recommendation cards.
6. **Tab 6 — Interactive 3D OLAP Cube Visualizer:**
   - Real-time Three.js WebGL rendering of multidimensional cube cells.
   - Interactive X, Y, Z axis dimension selectors (Time, Product, Customer, Geography).
   - Duplicate axis auto-swap prevention and empty-cell raycast detection ("No transactions").
   - Mouse hover cell picking with tooltip displaying exact dimension values, orders, and revenue.
   - Cell inspection panel with dynamic slice/pivot aggregation table and 2D bar chart.
   - WebGL resource disposal on re-render and animation loop pausing when switching tabs to prevent GPU leaks.

---

## 10. Automated Testing

The repository contains 8 automated test suites covering all phases with 100% pass rate:

```powershell
# Run the entire test suite
pytest tests/ -v

# Run the Phase 2 preprocessing tests and the Stage 3 OLAP engine tests
pytest tests/test_phase2_preprocessing.py tests/test_olap_engine.py -v
```

### Test Suite Coverage

| Test Module | Phase Coverage | Key Assertions |
|---|---|---|
| [`tests/test_phase1_profiling.py`](tests/test_phase1_profiling.py) | Phase 1 | File loading, schema mapping, 8-point suitability assessment, health check APIs. |
| [`tests/test_phase2_preprocessing.py`](tests/test_phase2_preprocessing.py) | Phase 2 | 11-step cleaning rules, cancellation removal, outlier profiling, POS support, dataset deletion APIs. |
| [`tests/test_phase3_eda.py`](tests/test_phase3_eda.py) | Phase 3 | Revenue calculation, KPI aggregation, monthly trends, geographic grouping, seasonality. |
| [`tests/test_phase4_ml.py`](tests/test_phase4_ml.py) | Phase 4 | RFM clustering, silhouette evaluation, 30-day repeat purchase ML evaluation. |
| [`tests/test_phase5_apriori.py`](tests/test_phase5_apriori.py) | Phase 5 | Apriori itemset mining, rule generation, recommendation queries, threshold integrity. |
| [`tests/test_phase6_warehouse.py`](tests/test_phase6_warehouse.py) | Phases 6 & 7 | Star schema DDL verification, ETL loader idempotency, surrogate keys, Supabase health. |
| `tests/test_olap_state.py`, `test_olap_engine.py`, `test_olap_stress.py`, `test_olap_frontend.py` | Stage 3 | Cube transitions, SQL/API results against a Decimal oracle, randomised operation sequences, browser-core contract. |
| [`tests/test_benchmark_defects.py`](tests/test_benchmark_defects.py) | Stage 1 | The 5 report defect checks on the benchmark. |
| [`tests/test_universal_pipeline.py`](tests/test_universal_pipeline.py) | Universal | Dynamic ingestion of retail, non-retail, corrupt, empty, and arbitrary tabular formats. |

---

## 11. Defect Regression Protections

The test suite explicitly protects against 5 confirmed defects from the project audit report:

1. **Product Catalog Count (4,631 SKUs):**
   - *Issue:* Descriptions (5,241) were previously counted instead of distinct `stock_code` SKUs (4,631).
   - *Protection:* `DatasetResolver` prioritizes `stock_code` as product SKU and `description` as product label. Verified by `test_defect_1_sku_catalog_count_is_4631`.
2. **Customer 12346 Segmentation ("At Risk"):**
   - *Issue:* Lapsed customer with 326 days recency was previously categorized as "Champions" due to high historic spend.
   - *Protection:* Semantic recency guardrail reclassifies high-spend lapsed customers to "At Risk". Verified by `test_defect_2_customer_12346_not_champions`.
3. **ML Baseline & Feature Importance Integrity:**
   - *Issue:* Baseline ROC-AUC was hardcoded to 0.5 and feature importances did not sum to 100%.
   - *Protection:* Empirical evaluation using `DummyClassifier` and normalization ensuring Random Forest feature importances strictly sum to 100.0%. Verified by `test_defect_3_repeat_purchase_metrics_and_baseline`.
4. **Market Basket Threshold Integrity:**
   - *Issue:* Apriori silently lowered support and confidence behind the user's back.
   - *Protection:* Enforces `allow_adaptive_fallback=False` by default; metadata accurately reports requested vs. effective thresholds. Verified by `test_defect_4_market_basket_threshold_integrity`.
5. **Average Order Value & Dynamic Badge (£469.98):**
   - *Issue:* AOV definition was ambiguous and frontend badge displayed hardcoded values.
   - *Protection:* Verified AOV formula `Total Revenue / Distinct Invoices` equals £469.98 on benchmark, and `#data-badge` dynamically binds to active dataset metadata. Verified by `test_defect_5_aov_documentation_and_badge`.
