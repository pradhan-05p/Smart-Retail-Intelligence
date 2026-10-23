# Smart Retail Intelligence Engine - Codebase Guide

This document explains what the repository does, how its parts fit together, how data moves through the system, and how to run and extend it.

It describes the code that is currently present in this repository. The application is a single Python/FastAPI service that serves the browser dashboard itself. There is no separate Next.js frontend project in the current working tree.

## 1. What the application is

Smart Retail Intelligence is a dataset-driven retail analytics application. It accepts CSV and Excel files, detects their structure, profiles data quality, cleans supported retail transaction data, registers datasets, and exposes analytics through HTTP APIs.

The dashboard provides:

- Dataset discovery, upload, switching, and activation.
- Dataset profiling and schema/role detection.
- Retail preprocessing and feature engineering.
- Exploratory data analysis (EDA).
- Customer RFM segmentation using K-Means.
- Repeat-purchase prediction using a 30-day temporal window.
- Market basket analysis using Apriori association rules.

The code is designed to support both:

1. Retail transaction data with invoices, products, quantities, prices, dates, customers, and countries.
2. More generic tabular data, where only the capabilities supported by the available columns are enabled.

## 2. High-level architecture

```text
CSV / Excel file
       |
       v
DatasetLoader
       |
       v
SchemaDetector + ColumnRoleDetector
       |
       +--> DatasetProfiler / SuitabilityEvaluator
       |
       +--> UniversalCleaner (generic upload preview path)
       |
       +--> PreprocessingPipeline (retail cleaning and feature engineering)
                         |
                         v
              cleaned CSV + basket CSV
                         |
                         v
                 DatasetRegistry
                         |
                         v
                 DatasetResolver
                         |
       +-----------------+------------------+
       |                 |                  |
       v                 v                  v
    EDAEngine        RFMEngine       RepeatPurchaseML
       |
       +------------------------------------+
                         |
                         v
                 MarketBasketEngine
                         |
                         v
                    FastAPI routers
                         |
                         v
              static browser dashboard
```

The main application object is defined in [`src/app/main.py`](src/app/main.py). It:

1. Loads configuration.
2. Enables CORS.
3. Mounts the static UI at `/static`.
4. Registers the dataset, preprocessing, and analytics routers.
5. Serves the dashboard at `/` and `/dashboard`.
6. Exposes `/api/health`.

## 3. Repository structure

```text
.
├── data/
│   ├── raw/                  Original CSV/Excel inputs
│   └── processed/            Cleaned and basket-ready CSV outputs
├── outputs/
│   ├── dataset_registry.json Persistent dataset catalog
│   ├── preprocessing/       Cleaning and validation reports
│   └── profiling/           JSON and Markdown profile reports
├── src/
│   ├── config.py             Environment-backed application settings
│   ├── app/
│   │   ├── main.py           FastAPI application entry point
│   │   ├── routers/          HTTP API endpoints
│   │   ├── schemas/          Pydantic request/response models
│   │   └── static/           Browser dashboard HTML/CSS/JavaScript
│   ├── profiling/            Loading, schema detection, roles, quality checks
│   ├── preprocessing/        Cleaning, feature engineering, dataset registry
│   └── analytics/            EDA, RFM, ML, and basket mining
├── tests/                    Pytest tests for profiling through analytics
├── requirements.txt          Python dependencies
└── readme.md                 Project overview and original setup notes
```

## 4. Configuration and startup

### Configuration

[`src/config.py`](src/config.py) loads `.env` using `python-dotenv` and creates a Pydantic `Settings` object. Defaults include:

- Host: `127.0.0.1`
- Port: `8000`
- API prefix: `/api`
- Raw data directory: `data/raw`
- Processed data directory: `data/processed`
- Output directory: `outputs`
- Profiling directory: `outputs/profiling`

The repository includes [`.env.example`](.env.example). Copy it to `.env` if custom paths or database-related settings are needed.

The current analytics implementation reads CSV/Excel files and performs in-memory Pandas analysis. Although configuration contains PostgreSQL/Supabase fields, there is no active database client or ORM path in the current source.

### Run the application on Windows

```powershell
cd C:\Users\KIIT\Desktop\SmartRetailIntelligence
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn src.app.main:app --reload --host 127.0.0.1 --port 8000
```

Open:

- Dashboard: http://127.0.0.1:8000/
- API documentation: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/api/health

The UI and backend are therefore started by one command. The browser UI is static content served by FastAPI; it is not a separately started Node process.

## 5. End-to-end data lifecycle

### 5.1 File loading

[`src/profiling/data_loader.py`](src/profiling/data_loader.py) is the common file boundary.

`DatasetLoader.inspect_file`:

- Accepts a path or an in-memory file stream.
- Validates `.csv`, `.xlsx`, and `.xls` extensions.
- Reports file size and Excel sheet names.

`DatasetLoader.load_data`:

- Reads CSV using multiple encodings (`utf-8`, `latin1`, `utf-8-sig`, and `cp1252`).
- Reads Excel sheets with `openpyxl` and can stack multiple sheets.
- Preserves identifier-like columns as strings.
- Removes float-looking customer ID suffixes such as `12345.0`.
- Supports sampling through `sample_size`.
- Rejects empty or unreadable tabular files.

### 5.2 Schema detection

[`src/profiling/schema_detector.py`](src/profiling/schema_detector.py) maps arbitrary source headers to canonical fields:

| Canonical field | Meaning |
|---|---|
| `invoice_no` | Transaction/order/invoice identifier |
| `stock_code` | Product or SKU identifier |
| `description` | Product description |
| `quantity` | Units purchased |
| `invoice_date` | Transaction timestamp |
| `unit_price` | Price per unit |
| `customer_id` | Customer account identifier |
| `country` | Country or region |

Matching is attempted in three stages:

1. Exact normalized canonical name.
2. Known aliases.
3. Partial substring matching.

The result contains forward and reverse mappings, missing required/extended fields, unmapped columns, and per-field confidence values.

### 5.3 Semantic role detection

[`src/profiling/column_role_detector.py`](src/profiling/column_role_detector.py) independently infers roles from names, data types, cardinality, and sample values. Possible roles include:

- Transaction, customer, product, and primary identifiers.
- Timestamp.
- Monetary and quantity measures.
- Continuous numeric values.
- Categorical, geographic, binary, target, and text columns.
- Constant columns.

These are suggestions used by the universal cleaning and dynamic analytics paths. They are not a database schema and can be overridden by callers in code.

### 5.4 Profiling and feasibility evaluation

[`src/profiling/profiler.py`](src/profiling/profiler.py) orchestrates a non-destructive profile:

1. Loads the file.
2. Detects canonical schema mappings.
3. Calculates per-column missingness, cardinality, samples, and numeric statistics.
4. Calculates retail quality metrics such as duplicate rows, missing customer IDs, non-positive quantities/prices, cancellations, and date coverage.
5. Runs the suitability checks.
6. Infers semantic roles.
7. Produces a JSON-compatible report and a readable Markdown summary.
8. Saves reports under `outputs/profiling/` when requested.

[`src/profiling/suitability_evaluator.py`](src/profiling/suitability_evaluator.py) checks whether a dataset can support:

- Preprocessing and quality checks.
- EDA.
- Product sales analysis.
- RFM.
- Repeat-purchase prediction.
- Apriori market basket analysis.
- Star-schema-style fields.
- OLAP-style analysis.
- Additional capability registry items such as correlation, time series, classification, regression, and generic clustering.

The evaluator returns a status, summary, columns used, missing prerequisites, detected quality issues, and recommendations.

## 6. Preprocessing paths

There are two complementary cleaning engines.

### 6.1 Universal cleaner

[`src/preprocessing/universal_cleaner.py`](src/preprocessing/universal_cleaner.py) is intended for arbitrary uploads and previews.

It first detects one of:

- `retail_transaction`
- `time_series_tabular`
- `generic_tabular`

It then generates or executes a configuration-driven plan. Generic behavior includes:

- Header normalization.
- Exact duplicate handling.
- Configurable missing numeric/categorical strategies.
- Non-destructive IQR outlier detection.

Retail-specific rules are only applied when retail structure is detected or explicitly selected:

- Remove cancellation invoices beginning with `C`.
- Remove non-positive quantities.
- Remove non-positive prices.
- Optionally drop missing customer IDs.

The cleaner records an audit trail of changes rather than silently changing the dataset.

### 6.2 Retail preprocessing pipeline

[`src/preprocessing/pipeline.py`](src/preprocessing/pipeline.py) is the full retail pipeline used to create analytics-ready artifacts.

The implementation performs the following sequence:

1. Load and inspect the source.
2. Detect canonical retail fields.
3. Reject files missing critical transaction fields: invoice, product, quantity, price, or date.
4. Rename mapped source columns to the internal retail names.
5. Add safe defaults for optional fields such as description, country, and customer ID.
6. Assess raw quality.
7. Strip whitespace from text fields.
8. Remove missing identifiers/descriptions and handle customer IDs.
9. Remove cancellation invoices.
10. Remove non-positive quantities.
11. Remove non-positive unit prices.
12. Remove exact duplicate records.
13. Parse dates and remove invalid timestamps.
14. Convert numeric fields and normalize identifiers.
15. Engineer `TotalRevenue`, year/month/quarter/day/time fields.
16. Calculate IQR outlier statistics without deleting outliers.
17. Produce a separate invoice-product basket input.
18. Validate invariants such as revenue calculation and remaining required values.
19. Export cleaned and basket CSV files plus summary reports.

The main calculated metric is:

```text
TotalRevenue = Quantity * UnitPrice
```

The pipeline returns before/after row counts, retention, revenue, invoices, customers, products, date range, cleaning summary, rollups, outlier statistics, basket statistics, validation checks, and output paths.

## 7. Dataset registry and resolution

### Dataset registry

[`src/preprocessing/dataset_registry.py`](src/preprocessing/dataset_registry.py) persists dataset metadata in `outputs/dataset_registry.json`.

Each record can include:

- Dataset ID and display name.
- Raw, cleaned, and basket paths.
- Format and file size.
- Suitability summary.
- Cleaning status.
- OLAP readiness.
- Active-dataset flag.
- Aggregate metrics.

Only one dataset is intended to be active for OLAP/analytics at a time. The registry also removes records whose files no longer exist, while preserving the built-in benchmark record.

### Dataset resolver

[`src/analytics/dataset_resolver.py`](src/analytics/dataset_resolver.py) is the common input adapter for analytics engines.

It can resolve data from:

1. An in-memory DataFrame.
2. An explicit file path.
3. A registered dataset ID.
4. The active registered dataset.
5. The benchmark cleaned CSV as a final fallback.

After loading, it discovers analytical roles, creates a revenue metric when possible, and parses the date column. Every analytics engine receives the resolved DataFrame and its discovered column mapping.

## 8. Analytics engines

### 8.1 EDA

[`src/analytics/eda_engine.py`](src/analytics/eda_engine.py) calculates:

- Revenue, units, transaction count, products, customers, and average order value.
- Monthly and quarterly trends with growth rates.
- Top products and categories.
- Geographic breakdowns.
- Day-of-week and hourly seasonality.
- Customer spending distribution and Pareto analysis.
- Numerical statistics.
- Cancellation analysis.
- A combined full EDA report.

The engine is mapping-driven. It can use canonical retail columns or semantically similar columns discovered in another dataset.

### 8.2 RFM segmentation

[`src/analytics/rfm_engine.py`](src/analytics/rfm_engine.py) requires a customer, timestamp, and monetary field.

It:

1. Excludes guest placeholders when real customer IDs exist.
2. Computes per-customer recency, frequency, and monetary value.
3. Applies `log1p` transformations.
4. Standardizes the three features.
5. Runs deterministic K-Means with a configurable `k` and random seed.
6. Calculates a silhouette score.
7. Profiles clusters and maps them to business labels such as Champions and At Risk.

RFM returns an unsupported response when there are too few tracked customers or required fields are missing.

### 8.3 Repeat-purchase ML

[`src/analytics/repeat_purchase_ml.py`](src/analytics/repeat_purchase_ml.py) predicts whether a customer purchases again after the observation cutoff.

Suitability requires:

- Customer identifiers.
- Dates.
- A monetary measure.
- At least 20 non-guest customers.
- At least 60 days of temporal span.

Feature engineering uses data on or before the cutoff date:

- Recency.
- Tenure.
- Frequency.
- Total monetary value.
- Average monetary value.
- Total quantity.

The target is whether the customer appears in the following prediction window, defaulting to 30 days. The engine benchmarks:

- A majority-class baseline.
- Logistic regression.
- Random forest.

It reports accuracy, precision, recall, F1, ROC-AUC when calculable, and the confusion matrix.

### 8.4 Market basket analysis

[`src/analytics/market_basket.py`](src/analytics/market_basket.py) supports several input shapes:

1. Vertical transaction/product rows.
2. A delimited item-list column.
3. Horizontal item columns.
4. One-hot/boolean item matrices.

It removes known service/non-merchandise codes, builds baskets, and mines:

- Frequent itemsets.
- Association rules.
- Support.
- Confidence.
- Lift.
- Product recommendations based on antecedents/consequents.

Mining can cap the transaction sample size for faster responses on large files.

## 9. HTTP API

All routers are mounted below `/api`.

### Application and health

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Serves the dashboard |
| `GET` | `/dashboard` | Serves the dashboard |
| `GET` | `/api/health` | Returns service and configuration health |

### Dataset discovery and profiling

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/datasets/available` | Scan `data/raw` and `data/processed` |
| `POST` | `/api/datasets/profile` | Profile a local dataset |
| `POST` | `/api/datasets/profile/upload` | Profile an uploaded file |
| `GET` | `/api/datasets/profile/latest` | Read the latest saved profile |
| `POST` | `/api/datasets/inspect` | Inspect upload roles, missingness, and preview |
| `POST` | `/api/datasets/feasibility` | Evaluate supported capabilities |
| `POST` | `/api/datasets/plan-cleaning` | Generate a cleaning plan |
| `POST` | `/api/datasets/universal-upload` | Upload, clean, register, and return universal results |

### Preprocessing and registry

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/preprocessing/upload` | Upload and run the retail pipeline |
| `POST` | `/api/preprocessing/run` | Run preprocessing on a local path |
| `GET` | `/api/preprocessing/report` | Read a preprocessing report |
| `GET` | `/api/preprocessing/status` | Return preprocessing status |
| `GET` | `/api/preprocessing/datasets` | List registered datasets and active ID |
| `POST` | `/api/preprocessing/set-active/{dataset_id}` | Set the active dataset |
| `POST` | `/api/preprocessing/datasets/{dataset_id}/activate` | Alias for activation |

### EDA, segmentation, ML, and basket analysis

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/analytics/eda/overview` | KPI overview |
| `GET` | `/api/analytics/eda/trends` | Monthly and quarterly trends |
| `GET` | `/api/analytics/eda/products` | Product/category rankings |
| `GET` | `/api/analytics/eda/geography` | Geographic insights |
| `GET` | `/api/analytics/eda/seasonality` | Temporal seasonality |
| `GET` | `/api/analytics/eda/customer-distribution` | Customer distribution and Pareto data |
| `POST` | `/api/analytics/eda/run` | Full EDA report |
| `POST` | `/api/analytics/rfm/run` | Run RFM clustering |
| `GET` | `/api/analytics/rfm/segments` | Fetch RFM segments |
| `POST` | `/api/analytics/repeat-purchase/train` | Train repeat-purchase models |
| `POST` | `/api/analytics/basket/mine` | Mine Apriori rules |
| `GET` | `/api/analytics/basket/rules` | Fetch basket rules |
| `GET` | `/api/analytics/basket/recommend` | Get product recommendations |

The request and response contracts are defined in:

- [`src/app/schemas/dataset_schemas.py`](src/app/schemas/dataset_schemas.py)
- [`src/app/schemas/preprocessing_schemas.py`](src/app/schemas/preprocessing_schemas.py)
- [`src/app/schemas/analytics_schemas.py`](src/app/schemas/analytics_schemas.py)

## 10. Browser dashboard

The dashboard is served from [`src/app/static/index.html`](src/app/static/index.html), styled by [`src/app/static/styles.css`](src/app/static/styles.css), and controlled by [`src/app/static/app.js`](src/app/static/app.js).

The JavaScript uses:

```javascript
const API = '/api';
```

There is no hard-coded separate backend origin. This means the dashboard works naturally when served by the same FastAPI process and avoids a separate frontend dev server.

The UI flow is:

1. On `DOMContentLoaded`, initialize tabs, upload controls, basket controls, and dataset loading.
2. Load registered datasets from `/api/preprocessing/datasets`.
3. Select or activate the current dataset.
4. Load EDA, RFM, repeat-purchase ML, and basket data.
5. Render KPI cards, tables, status badges, segment cards, ML metrics, rules, and recommendations.
6. Uploading a file posts `FormData` to `/api/datasets/universal-upload`, then refreshes the registry and analytics.

The dashboard escapes dynamic text through `esc()` before inserting it into HTML and presents API failures through the upload/status UI.

## 11. Tests

The tests use pytest, FastAPI `TestClient`, and synthetic Pandas DataFrames.

| Test file | Coverage |
|---|---|
| [`tests/test_phase1_profiling.py`](tests/test_phase1_profiling.py) | Schema mapping, file loading, profiling, feasibility, health, and profile APIs |
| [`tests/test_phase2_preprocessing.py`](tests/test_phase2_preprocessing.py) | Retail cleaning rules, outlier retention, basket preparation, rejection paths, and registry APIs |
| [`tests/test_phase3_eda.py`](tests/test_phase3_eda.py) | Dynamic role resolution, EDA for POS and customer-tracked data, and EDA APIs |
| [`tests/test_phase4_ml.py`](tests/test_phase4_ml.py) | RFM suitability/clustering and repeat-purchase temporal training |
| [`tests/test_phase5_apriori.py`](tests/test_phase5_apriori.py) | Basket suitability, rule mining, recommendations, and basket APIs |
| [`tests/test_universal_pipeline.py`](tests/test_universal_pipeline.py) | Retail, generic, mixed-type, date-only, tiny, empty, corrupt, and upload cases |

Common test fixtures are in [`tests/conftest.py`](tests/conftest.py). The session cleanup fixture removes temporary generated datasets and restores the benchmark dataset as active.

Run the suite from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest
```

## 12. Important current behavior and boundaries

### The documented architecture is ahead of the current implementation in places

The repository overview mentions PostgreSQL, a star schema, OLAP SQL, and a Next.js dashboard. The current source does not contain:

- A `frontend` directory.
- A `backend` directory.
- `package.json`.
- SQLAlchemy models or database migrations.
- Active PostgreSQL query code.
- A separate Next.js application.

The working implementation is Pandas-based and file-backed, with FastAPI serving the static dashboard.

### Two preprocessing models coexist

- `UniversalCleaner` is adaptive and supports generic tabular files.
- `PreprocessingPipeline` is stricter and creates the canonical retail analytics artifacts.

Callers should choose the path intentionally. A generic dataset may be accepted by universal upload while remaining unsuitable for RFM, revenue EDA, or the full retail pipeline.

### Analytics are recomputed per request

The resolver loads the selected file and each engine computes results in memory. The registry stores metadata and paths, not calculated model objects or a database cache. Large datasets can therefore make repeated dashboard requests expensive.

### Active dataset controls dashboard context

The dashboard passes the selected `dataset_id` on analytics requests. If no ID is supplied, the resolver uses the active registry record, then falls back to the benchmark cleaned CSV when available.

### Error handling

Routers convert engine failures into HTTP 400 responses with the exception text as the detail. File validation failures are generally reported as 400, missing resources as 404, and profiling failures as 500. The dashboard turns non-2xx responses into JavaScript errors.

## 13. Typical request flow

### Uploading a retail file

```text
POST /api/preprocessing/upload
  -> save upload to data/raw/
  -> profile sample
  -> detect canonical fields
  -> run suitability checks
  -> run PreprocessingPipeline
  -> write *_cleaned.csv and *_basket.csv
  -> register paths and metrics in outputs/dataset_registry.json
  -> optionally mark active
```

### Loading the dashboard

```text
GET /
  -> FastAPI returns src/app/static/index.html
  -> browser loads app.js and styles.css
  -> app.js requests registered datasets
  -> browser requests analytics endpoints for the active dataset
  -> engines resolve the file and compute results
  -> browser renders the returned JSON
```

### Running EDA

```text
GET /api/analytics/eda/overview?dataset_id=<id>
  -> DatasetResolver.resolve_dataset
  -> discover semantic columns
  -> ensure revenue/date/quantity fields
  -> EDAEngine.get_overview_kpis
  -> JSON response
```

## 14. Extension points

### Add a new supported column alias

Update [`src/profiling/schema_detector.py`](src/profiling/schema_detector.py) in `FIELD_ALIASES`.

### Add a new inferred role

Add a role constant and detection rule in [`src/profiling/column_role_detector.py`](src/profiling/column_role_detector.py), then update the resolver if analytics need to consume it.

### Add an analytics measure

Implement a method in the relevant engine, expose it through [`src/app/routers/analytics.py`](src/app/routers/analytics.py), define a Pydantic contract if needed, and render it in [`src/app/static/app.js`](src/app/static/app.js).

### Add a cleaning rule

For universal behavior, update [`src/preprocessing/universal_cleaner.py`](src/preprocessing/universal_cleaner.py). For canonical retail exports, update [`src/preprocessing/pipeline.py`](src/preprocessing/pipeline.py) and its validation/reporting output.

### Add a new dataset state

Update [`src/preprocessing/dataset_registry.py`](src/preprocessing/dataset_registry.py), the registry Pydantic models, and the activation/list endpoints together so persisted metadata and API responses remain consistent.

## 15. Recommended development order

When changing the system, use this order:

1. Add or update a focused test with the intended behavior.
2. Confirm how the source columns are loaded and mapped.
3. Update the domain engine or pipeline.
4. Update the router contract and Pydantic schema.
5. Update the dashboard request/rendering code if the response changes.
6. Run the targeted tests, then the full suite.
7. Verify the endpoint manually through `/docs` or the dashboard.

