# Smart Retail Intelligence Engine

> An end-to-end data warehouse and data mining platform for retail analytics, multi-dimensional OLAP and customer intelligence.

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![DuckDB](https://img.shields.io/badge/DuckDB-1.5+-FFF000.svg)](https://duckdb.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-009688.svg)](https://fastapi.tiangolo.com/)
[![Three.js](https://img.shields.io/badge/Three.js-r128-black.svg)](https://threejs.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 📌 Project Overview

The **Smart Retail Intelligence Engine** turns retail transaction files into analysis-ready data and serves EDA, OLAP, market basket analysis, RFM segmentation and repeat-purchase prediction from one FastAPI application with a browser dashboard.

Users upload their own CSV. The file goes through one ingestion pipeline: streamed upload → inspection → explicit column mapping → validation → optional cleaning → a **versioned DuckDB star schema per dataset**. Every step is recorded in a data-quality audit that the dashboard shows as raw → validated → cleaned → warehouse. Every analytics panel works on the dataset the user selected; nothing is loaded implicitly. The UCI Online Retail II benchmark is bundled as a sample the user can load explicitly.

---

## 🚀 Key Features

- **Universal CSV ingestion**: drag-and-drop or file picker, a 50-row browser preview (first 256 KB only), streamed upload with real progress and cancellation, server-side RFC 4180 parsing (quotes, embedded delimiters and newlines, escaped quotes, UTF-8 BOM, mixed line endings, `,` `;` tab `|` delimiters, decimal commas) and background loading with progress polling. Tested with an 800,000-row file.
- **Explicit column mapping**: header aliases (for example `Invoice`, `StockCode`, `Price`, `Customer ID`) are suggested, ambiguous or weak matches are flagged and must be confirmed, and day/month-ambiguous dates require an explicit format choice.
- **Transparent data quality**: every source record ends in exactly one outcome (rejected / excluded by cleaning / loaded). Rejection counts are mutually exclusive; quality warnings overlap and are never summed. Cleaning is optional, ordered and versioned; the raw upload is never modified.
- **Dataset isolation**: generated dataset IDs, a transactional SQLite registry, one directory and one DuckDB file per dataset version, safe delete, crash recovery and atomic publication (a failed or cancelled load never replaces the published version).
- **Star-schema warehouse**: `fact_sales` at transaction-line grain with `dim_date` (continuous calendar), `dim_product`, `dim_customer` and `dim_geography`, enforced keys and constraints, exact decimal revenue and 12 verification checks before publication.
- **Analytics on the selected dataset**: EDA, RFM K-Means segmentation, repeat-purchase classification (Logistic Regression and Random Forest) and Apriori market basket analysis (`mlxtend`).
- **3D OLAP cube** (Stage 3): roll-up, drill-down (whole axis or one member, with mixed levels), slice, dice, pivot and CUBE totals.
  - Every operation is a pure transition of one validated state.
  - Results come from DuckDB `GROUP BY CUBE` / `ROLLUP` / `GROUPING SETS` and conditional-aggregation SQL, with `GROUPING()` flags.
  - Exact-decimal integrity checks run on every view.
  - Rendering uses Three.js r128 (vendored) with instanced cubes, so draw calls stay constant. Transitions are animated and always end on exact positions.
- **Self-contained dashboard**: served by FastAPI, no Node.js build step.

---

## 🏗️ Architecture

```text
 Browser dashboard (vanilla JS, Three.js)          selected dataset_id kept in localStorage
        │  POST /api/datasets/uploads (raw body, XHR progress / abort)
        ▼
 FastAPI ── body-size limits ── typed errors {detail, code, hint}
        │
        ├─ Ingestion service ─ SQLite registry (datasets, versions, jobs)
        │      │  background job (thread pool)
        │      ▼
        │   CSV reader (Python csv, 50k-row chunks) → DuckDB staging → validate → clean (optional)
        │      → profile → star schema → verify (12 checks) → publish (atomic rename + registry commit)
        │
        │   data/datasets/<ds_id>/source/original.csv      immutable raw upload
        │   data/datasets/<ds_id>/warehouse/v<N>.duckdb    published star schema of version N
        │
        ├─ Analytics (EDA, RFM, ML, basket) ← v_sales_flat of the selected dataset (small LRU cache)
        ├─ OLAP (src/olap: state → pure operations → CUBE/ROLLUP/GROUPING SETS SQL) ← star schema of the selected dataset
        └─ Optional cloud export to Supabase (disabled by default, unverified)
```

| Layer | Technologies |
| :--- | :--- |
| Storage & warehouse | DuckDB (one database file per dataset version), SQLite registry; optional Supabase/PostgreSQL export |
| Ingestion & processing | Python 3.10+, `csv` streaming reader, DuckDB SQL, pandas |
| Data mining & ML | scikit-learn, mlxtend (Apriori), SciPy |
| Backend & API | FastAPI, Uvicorn, Pydantic v2 |
| Frontend | HTML5, CSS3, JavaScript (ES2020), Three.js r128 (vendored in `src/app/static/vendor/three-r128`, MIT) |

---

## 📥 Data ingestion

### Lifecycle

1. **Upload** – `POST /api/datasets/uploads?filename=<name>` with the file as the raw request body. The body is streamed to `.incoming/<token>.part` with a hard size limit and a SHA-256 digest; on success it becomes the read-only `source/original.csv` of a new dataset ID. Interrupted, oversized, empty or binary uploads leave no file and no registry entry.
2. **Inspect** – the server samples the file (default 2 MB / 5,000 records): encoding (UTF-8, UTF-8/UTF-16 BOM, Windows-1252 fallback with a warning), delimiter, decimal separator, line endings, header, a 50-row preview, per-column profiles, the timestamp format and a proposed role mapping with capability preview. `POST /api/datasets/{id}/inspection` re-reads it with explicit encoding/delimiter/decimal overrides.
3. **Map** – `POST /api/datasets/{id}/ingest` with an explicit mapping (role → source column), optional `date_format` (`iso` / `dmy` / `mdy`, required when dates are ambiguous), `apply_cleaning`, `exclude_service_codes` and dialect overrides. Returns `202` and a job.
4. **Load** – a background job runs the stages `parsing → validating → cleaning → profiling → building_warehouse → verifying → publishing`; poll `GET /api/jobs/{job_id}` or cancel with `POST /api/jobs/{job_id}/cancel`.
5. **Publish** – the warehouse is built as `v<N>.building.duckdb`, verified, checkpointed, renamed to `v<N>.duckdb`, and only then marked current in one registry transaction. The previous version's file is removed after the switch. A failed or cancelled build deletes its files and leaves the previous version published.
6. **Audit** – `GET /api/datasets/{id}/audit` returns the load manifest; `GET /api/datasets/{id}/issues` returns example records (with raw values) per rejection reason, cleaning rule or warning.
7. **Use / delete** – analytics endpoints take `dataset_id`; `DELETE /api/datasets/{id}` removes the registry entry and the dataset directory.

Reloading a dataset with a different mapping or cleaning choice creates a new version; the exact configuration of every version (`config_json` and its SHA-256) is stored in the registry and inside the warehouse (`meta_dataset`), so a load can be reproduced from the raw upload.

### Canonical fields

| Role | Required | Recognised headers (examples) |
| :--- | :---: | :--- |
| `invoice_no` | yes | Invoice, InvoiceNo, Transaction ID, Order ID, Receipt No |
| `stock_code` | yes | StockCode, SKU, Product Code, Item ID, Barcode |
| `quantity` | yes | Quantity, Qty, Units Sold |
| `invoice_date` | yes | InvoiceDate, Date, Timestamp, Order Date |
| `unit_price` | one of price / revenue | Price, UnitPrice, Selling Price |
| `description` | no | Description, Product Name, Item Name |
| `customer_id` | no | Customer ID, CustomerID, Client ID, Member ID |
| `country` | no | Country, Billing Country, Ship Country |
| `revenue` | no | TotalRevenue, Line Total, Amount, Sales |
| `category` | no | Category, Department, Product Group |
| calendar checks | no | Year, Quarter, Month, Month Name, Day, Day of Week, Hour, Year-Month |

Matching ignores case, spaces and punctuation. A role is filled automatically only when exactly one column matches at the best tier; partial-name matches and ties are shown as needing confirmation. Supplied calendar columns are never used as data: date attributes are derived from `invoice_date`, and supplied values are compared against them (`calendar_checks` in the audit).

### Values

- **Identifiers** (`invoice_no`, `stock_code`, `customer_id`) are stored as text. Leading zeros and letters are preserved; spreadsheet artefacts such as `12345.0` are normalised to `12345` only for customer IDs.
- **Timestamps** use a fixed allowlist of formats per group (ISO 8601 with optional `T`, fractions and UTC offsets converted to UTC; day-first and month-first with `/ - .` separators, 2- or 4-digit years, 24h or AM/PM). Two-digit years follow the POSIX pivot (69–99 → 19xx, 00–68 → 20xx). Years outside 1900–2100 are rejected.
- **Revenue** is `quantity × unit_price` computed in exact decimals and stored as `DECIMAL(18,6)`. A supplied revenue column is kept for reconciliation (tolerance `REVENUE_TOLERANCE`, default 0.01) and reported as `revenue_mismatch`; it is used as revenue only when no unit price is mapped.
- **Missing customers / countries** load against explicit Unknown members (`customer_key 0`, `geography_key 0`); no identity is invented.
- **Product description** in `dim_product` = most frequent non-empty line description per stock code; ties go to the most recently used, then the lexicographically smallest. `fact_sales.line_description` keeps each line's own text.

### Rejections, warnings and cleaning

- **Rejected** (one primary reason per record, in this priority): `field_count_mismatch`, `invalid_encoding`, `missing_invoice_no`, `missing_stock_code`, `missing_invoice_date`, `invalid_invoice_date`, `missing_quantity`, `invalid_quantity`, `missing_unit_price`, `invalid_unit_price` (or missing/invalid revenue when no price is mapped), `revenue_out_of_range`. The audit also reports how many records fail each check at all (overlapping).
- **Warnings** (overlapping flags on accepted records): `cancellation`, `non_positive_quantity`, `non_positive_unit_price`, `missing_customer_id`, `missing_description`, `missing_country`, `duplicate_line`, `service_code`, `non_integer_quantity`, `quantity_rounded`, `unit_price_rounded`, `revenue_mismatch`, `invalid_supplied_revenue`, `calendar_mismatch`.
- **Cleaning rules** (`apply_cleaning=true`; applied in order, each record credited to the first rule that removes it): `remove_missing_customer_id`, `remove_missing_description`, `remove_cancellations`, `remove_non_positive_quantity`, `remove_non_positive_unit_price`, `remove_duplicate_lines`; `remove_service_codes` is a separate opt-in (`exclude_service_codes=true`). With cleaning off, the audit includes a preview of what each rule would remove.

### Audit payloads

`GET /api/datasets/{id}/audit` → `{dataset, version, version_status, version_error, published, stage_definitions, manifest}`. The manifest contains:

| Key | Content |
| :--- | :--- |
| `source` | SHA-256, size, encoding, delimiter, decimal separator, date format, record and line counts, repair counters |
| `counts` | `records_read`, `rows_rejected`, `rows_validated`, `rows_excluded`, `rows_loaded`, `retention_rate_pct`, `reconciles` |
| `rejections`, `rejection_checks` | primary reasons (exclusive) and per-check failures (overlapping) |
| `warnings` | overlapping warning counts with definitions |
| `cleaning` | rule list with `rows_before / rows_removed / rows_after`, or `preview_if_applied` |
| `transformations` | every recorded value change (trimming, ID normalisation, rounding, …) with counts |
| `profiles` | `raw`, `validated`, `cleaned`, `warehouse` figures (rows, nulls, duplicates, uniques, date range, totals) |
| `calendar_checks`, `revenue_check` | supplied-vs-derived comparisons |
| `columns`, `capabilities` | role and usage per source column; which analyses are enabled and why not |
| `verification` | the 12 publication checks with results |
| `warehouse`, `timings`, `config` | table sizes, unknown-member usage, stage timings, the full reproducible load configuration |

The upload response is `{dataset, inspection}`; `inspection` contains `file`, `encoding`, `delimiter`, `line_endings`, `decimal_separator`, `header`, `sample` (50 preview rows, estimated total rows), `columns`, `mapping` (`suggested`, `details`, `ambiguities`, `unmapped_required`, `requires_confirmation`), `date_format`, `capabilities`, `warnings` and `blocking_issues`.

---

## 🔌 API

All responses are JSON. Errors use `{"detail": str, "code": str, "hint"?: str}` and never include stack traces, server paths or SQL. Interactive documentation: `/docs`.

**Datasets & ingestion (new)**

| Method | Path | Purpose |
| :--- | :--- | :--- |
| GET | `/api/datasets` | List datasets (status, current version, load summary, capabilities) |
| GET | `/api/datasets/config` | Limits, roles, formats, rules, warning and rejection catalogue |
| POST | `/api/datasets/uploads?filename=` | Stream a CSV (raw body); returns `201 {dataset, inspection}` |
| GET | `/api/datasets/samples` | Bundled samples |
| POST | `/api/datasets/samples/online_retail_ii` | Stage the bundled benchmark like an upload (explicit action) |
| GET | `/api/datasets/{id}` | Detail incl. version history |
| GET / POST | `/api/datasets/{id}/inspection` | Latest inspection / re-inspect with dialect overrides |
| POST | `/api/datasets/{id}/ingest` | Start a load job (`202`) |
| GET | `/api/datasets/{id}/audit?version=` | Load manifest |
| GET | `/api/datasets/{id}/issues?kind=&code=&limit=` | Example records |
| DELETE | `/api/datasets/{id}` | Delete dataset and files |
| GET | `/api/jobs/{job_id}` | Job status and progress |
| POST | `/api/jobs/{job_id}/cancel` | Cancel a queued or running job |

**Changed**: every analytics, OLAP and export endpoint requires `dataset_id` (query parameter, request body field, or `state.dataset_id` for `/api/olap/query` and `/api/olap/operate`). Missing → `400 dataset_not_selected`; malformed → `400 invalid_dataset_id`; unknown → `404 dataset_not_found`; not loaded yet → `409 dataset_not_ready`. Request bodies reject unknown fields; the cube's `top_n` is capped per axis at `OLAP_MAX_TOP_N` (25).

**Removed**: `/api/datasets/available` and the path-based `POST /api/datasets/profile` (they listed and read arbitrary server paths), `/api/datasets/universal-upload`, the `/api/preprocessing/*` router, `/api/olap/upload-csv`, `/api/data/upload-csv`, `/api/olap/datasets*` and the server-side "active dataset". The stateless profiling endpoints (`/api/datasets/profile/upload`, `/inspect`, `/feasibility`, `/profile/latest`) remain. Stage 3 removed `/api/olap/filters` and the legacy pandas endpoints `/api/olap/cube-config`, `/3d-cube` and `/analytics` (and their unprefixed aliases).

**OLAP cube** (contract in [`docs/OLAP_API.md`](docs/OLAP_API.md)):

| Method | Path | Purpose |
| :--- | :--- | :--- |
| GET | `/api/olap/meta?dataset_id=` | Capabilities of the dataset (which dimensions exist and why not), limits, data-driven initial state |
| POST | `/api/olap/query` | Evaluate `{state}`: axes, cells with stable IDs, totals, 2D table, selection totals, integrity checks, executed SQL |
| POST | `/api/olap/operate` | Apply `{state, operation}`; returns the new state, its result (omitted if unchanged) and a roll-up/drill-down reconciliation |
| GET | `/api/olap/customers?dataset_id=&q=` | Customer search for the cube's customer filter |
| GET | `/api/olap/kpis?dataset_id=` | Grand totals straight from `fact_sales` |

**Common error codes** (the `code` field; classes in `src/ingestion/errors.py`): `dataset_not_selected`, `invalid_dataset_id` (400) · `dataset_not_found`, `job_not_found` (404) · `dataset_not_ready`, `conflict`, `dataset_limit_reached` (409) · `upload_too_large` (413) · upload problems such as `unsupported_file_type`, `empty_file`, `no_data_rows`, `binary_file`, `unsupported_encoding`, `malformed_csv`, `header_mismatch`, `upload_interrupted` (422) · mapping problems such as `invalid_mapping`, `missing_required_roles`, `date_format_required` (422).

---

## 🗄️ Warehouse schema (per dataset version)

Defined in `migrations/duckdb/001_retail_star_schema.sql`; the registry schema is `migrations/registry/001_initial.sql`. Both are applied automatically.

```text
 dim_date (date_key YYYYMMDD, full_date, year, quarter, month, month_name, day,
           day_of_week, iso_week, is_weekend, year_month, year_quarter, has_sales)
 dim_product (product_key, stock_code UNIQUE, product_description, description_variants,
              category, is_service_code)
 dim_customer (customer_key, customer_id UNIQUE, is_unknown)      key 0 = Unknown
 dim_geography (geography_key, country UNIQUE, country_name, is_unknown)   key 0 = Unknown
        ▲            ▲             ▲              ▲
        └──────── fact_sales (sales_key, source_record_no UNIQUE, source_line_no, invoice_no,
                              date_key, product_key, customer_key, geography_key (all FK),
                              invoice_date, quantity, unit_price, total_revenue,
                              supplied_revenue, line_description, is_cancellation)
 audit_row_outcome (record_no, line_no, outcome, reason)   one row per source record
 audit_issue_sample (kind, code, record_no, line_no, raw_values)
 meta_dataset, meta_source_columns, view v_sales_flat
```

Grain: one fact row per accepted source record. `dim_date` covers every day from the first to the last transaction (`has_sales` marks trading days).

---

## 📈 Benchmark (Online Retail II, bundled cleaned CSV)

Loaded through the normal pipeline (cleaning off) and asserted by the test suite:

- 779,425 records read, 0 rejected, 779,425 loaded; 2,846 lines carry the `service_code` warning; 0 revenue or calendar mismatches.
- Revenue £17,374,804.27 (exact sum 17,374,804.268): 2009 £683,504.01, 2010 £8,374,496.09, 2011 £8,316,804.16.
- 36,969 invoices, 4,631 stock codes (5,241 distinct line descriptions), 5,878 customers, 41 countries; `dim_date` 739 days, 604 with sales.
- Average order value £469.98 (revenue ÷ distinct invoices). Customer 12346 (recency 326 days) is classified "At Risk".

Figures from earlier stages that were **not re-measured in Stage 2**: the raw file's 1,067,371 rows and 73.02% retention of the offline reference cleaning (`src/preprocessing/pipeline.py`), the top product, the number of association rules and the repeat-purchase model scores.

---

## 🧊 OLAP cube

The **3D OLAP Cube** tab shows "Upload a CSV to build the cube." until a loaded dataset is selected. After that it reads only that dataset.

**Axes and measures**
- X / Y / Z are Time (All → Year → Quarter → Month → Day), Geography (All → Country) and Product (All → stock code). Customer is a filter, not an axis.
- Members are discovered from the data. Each axis shows the top N by the selected measure; the rest are aggregated in SQL into a labelled **Other** member.
- The time axis starts at the coarsest level that has at least two members.
- Measures: revenue `SUM(total_revenue)`, quantity `SUM(quantity)`, invoices `COUNT(DISTINCT invoice_no)` at each cell's grain.

**Operations**

| Operation | What happens |
| :--- | :--- |
| Roll-up | The axis moves one level up. Parents are re-aggregated in SQL. A reconciliation table shows each parent next to the SQL sum of its children; distinct invoices are flagged as non-additive. |
| Drill-down | The whole axis moves one level down, or one member is replaced by its real children while the others keep their level. A breadcrumb and an **Up** button follow. |
| Slice | One member's layer is pulled out of the cube and framed; the rest stays as dimmed or hidden context. The KPIs and the 2D table switch to the filtered SQL result. |
| Dice | Member sets on two or more axes. Members keep their positions, and each contiguous block gets its own wireframe. |
| Pivot | Swap two axes or rotate all three. The animation is a rigid rotation; cells, totals and IDs are unchanged and the 2D table follows. |
| CUBE | Subtotal and grand-total slabs sit on the far walls. Clicking a total focuses the cells it adds up. |

Every view runs integrity checks with exact decimals:
- base table = ROLLUP = grouping sets `()` = displayed cells;
- every subtotal = the sum of its cells;
- 2D table = grouping sets;
- for slice or dice: filtered SQL = cube = selected cells.

A success badge appears only when all of them pass. The SQL that produced the view is listed with timings and bound parameters.

**Visual roles**
- One function, `cellRole()` in `src/app/static/olap/olap-core.js`, decides each cell's role:
  - **LIT**: active data.
  - **CONTEXT**: dim and not interactive.
  - **HIDDEN**: not drawn and not pickable.
  - **GHOST**: outline of a combination without sales. In sparse views with more than 2,500 such combinations they are counted, not outlined.
  - **TOTAL**: a CUBE slab.
- An observed combination that nets to zero is LIT, not a ghost.

The API contract is in [`docs/OLAP_API.md`](docs/OLAP_API.md).

---

## 🛠️ Installation & Setup

### 1. Prerequisites
- Python 3.10+ (64-bit). Stage 2 was verified on Python 3.10.8, DuckDB 1.5.6, pandas 2.2.1, FastAPI 0.110.0.
- No database server or cloud account is needed.

### 2. Install
```bash
git clone https://github.com/pradhan-05p/Smart-Retail-Intelligence.git
cd Smart-Retail-Intelligence
python -m venv venv
.\venv\Scripts\Activate.ps1        # Windows PowerShell
# source venv/bin/activate         # Linux / macOS
pip install -r requirements.txt
```

### 3. Configure (optional)
Copy `.env.example` to `.env`. All settings have defaults; the main ones:

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `DATASETS_DIR` | `data/datasets` | Uploaded files and warehouses (one folder per dataset) |
| `REGISTRY_DB_PATH` | `data/registry.sqlite3` | Dataset registry |
| `SAMPLE_ONLINE_RETAIL_CSV` | `data/processed/online_retail_cleaned.csv` | Bundled sample offered in the UI |
| `MAX_UPLOAD_MB` | 512 | Largest accepted upload |
| `MAX_DATASETS` | 25 | Registered datasets before new uploads are refused |
| `MAX_REQUEST_BODY_KB` | 1024 | JSON request bodies |
| `CSV_MAX_COLUMNS` / `CSV_MAX_FIELD_KB` | 512 / 1024 | Parser limits |
| `INSPECT_SAMPLE_KB` / `INSPECT_SAMPLE_ROWS` | 2048 / 5000 | Inspection sample |
| `INGEST_CHUNK_ROWS` | 50000 | Rows parsed per chunk |
| `INGEST_WORKERS` | 1 | Concurrent load jobs |
| `DUCKDB_MEMORY_LIMIT` / `DUCKDB_THREADS` | 2GB / 4 | Per load job |
| `REVENUE_TOLERANCE` | 0.01 | Supplied-revenue reconciliation tolerance |
| `ANALYTICS_CACHE_ENTRIES` | 2 | Dataset frames cached for the analytics engines |
| `ENABLE_CLOUD_EXPORT` | false | Enables the Supabase export endpoints |
| `OLAP_MAX_TOP_N` | 25 | Visible members per cube axis (the rest are aggregated into "Other") |
| `OLAP_MAX_CELLS` | 20000 | Largest visible base grid (members incl. Other, multiplied over the axes) |
| `OLAP_EXPOSE_SQL` | true | Return executed SQL with each cube response; when false only purpose, fingerprint, timing and rows |
| `OLAP_CACHE_ROWS` | 400000 | Rows kept in the OLAP statement cache (warehouse versions are immutable) |

`data/datasets/` and `data/registry.sqlite3*` are git-ignored; they hold user data.

### 4. Run
```bash
uvicorn src.app.main:app --host 127.0.0.1 --port 8000
```
Open http://127.0.0.1:8000/ (landing page), http://127.0.0.1:8000/dashboard (workspace) or http://127.0.0.1:8000/docs (OpenAPI). The dashboard starts with no dataset selected: upload a CSV, or use **Load the bundled Online Retail II sample** (about 40 s for 779k rows on the test machine).

### Security
The API has **no authentication** and is meant for local, single-user use: keep it bound to `127.0.0.1`, or put it behind an authenticating reverse proxy. Implemented safeguards: generated IDs validated by pattern, paths resolved inside the dataset directory, bound SQL parameters with allowlisted identifiers, request and upload size limits, no server paths or stack traces in responses, and HTML escaping of all file-provided values in the dashboard. Three.js r128 is served from the repository (`src/app/static/vendor/three-r128`), so the cube needs no CDN; the stylesheet still imports the Inter font from Google Fonts, and no Content-Security-Policy is set.

### Optional cloud export
The DuckDB warehouse is the source of truth. The older Supabase star-schema export (`/api/warehouse/*`) has not been verified against a live project, so `POST /api/warehouse/migrate` and `POST /api/warehouse/etl/run` return `503` unless `ENABLE_CLOUD_EXPORT=true` and Supabase credentials are configured. `GET /api/warehouse/etl/preview?dataset_id=` is read-only and always available.

---

## 🧪 Testing

```bash
python -m pytest -q --ignore=tests/ui_cube.py --ignore=tests/ui_smoke.py   # full suite (~35 min measured on the dev laptop; includes the Node tests if Node.js is installed)
python -m pytest -q tests/test_olap_state.py tests/test_olap_engine.py tests/test_olap_stress.py
node --test tests/js/olap_core.test.cjs tests/js/olap_store.test.cjs   # cube frontend unit tests (Node 18+)
python tests/ui_smoke.py --skip-sample    # optional headless Chrome/Edge check of the dashboard
python tests/ui_cube.py                   # optional headless Chrome/Edge check of the 3D cube (60-step stress run)
```

The suite writes only to a temporary directory and needs no credentials. Tests that pin benchmark figures (the five Stage 1 defect checks in `test_benchmark_defects.py` and the ingestion and OLAP benchmark reference tests) load the bundled CSV through the normal pipeline via the session fixture `benchmark_dataset`; they, and the profiling tests that read the bundled files directly, are skipped when those files are absent. `tests/test_ingestion_large.py` generates and loads an 800,000-row file and checks the process working set.

**OLAP tests (Stage 3)**

- **What they check:** every expected cube number is computed from the fixture rows with plain `Decimal` arithmetic (`tests/olap_fixtures.py`), never from the engine. The fixtures cover:
  - zero-prefixed and alphanumeric stock codes, and a product without a description;
  - sub-penny prices, cancellations and a combination that nets to exactly zero;
  - rows without a country next to a real country named "Unknown";
  - sparse members, and an invoice spanning two years;
  - a dataset with no geography and a wide 40×24 dataset.
- **Test files:**
  - `test_olap_state.py`: the pure transitions.
  - `test_olap_engine.py`: SQL and API level, including response-contract validation.
  - `test_olap_stress.py`: randomised sequences of 60 + 25 + 20 operations, each checked against the oracle.
  - `test_olap_frontend.py`: runs the Node tests and feeds real API responses through the browser core.

Test results are in `STAGE3_OLAP_REPORT.md`. The browser tests (`tests/ui_smoke.py`, `tests/ui_cube.py`) need a local Chrome or Edge and are not collected by pytest.

---

## ⚠️ Known limitations

- No authentication or multi-user isolation (see Security).
- CSV only; Excel files must be exported to CSV first. Separate date and time columns are not combined; currency symbols and space thousands separators are not parsed.
- **OLAP cube:**
  - Slice, dice and drill targets are chosen among the visible members; raise Top-N to reach others.
  - The time axis is the only hierarchy with intermediate levels: geography is All → Country and products All → Product.
  - At the maximum Top-N on all three axes (about 17–19k cells) one update costs about 0.3–0.4 s on the main thread, plus about 0.2–1.2 s on the server (779k-row benchmark).
  - See `STAGE3_OLAP_REPORT.md`.
- The Supabase export is unverified and disabled by default.

See `STAGE2_INGESTION_REPORT.md` and `STAGE3_OLAP_REPORT.md` for the Stage 2 and Stage 3 reports.

---

## 👥 Project Team

**Kalinga Institute of Industrial Technology (KIIT Deemed to be University)**  
*School of Computer Engineering — Section DMDW 06, Group 2*

| Roll No. | Contributor Name |
| :--- | :--- |
| **24051820** | Swayam Mohapatra |
| **24052066** | Aryan Kumar Samanta |
| **24052125** | Aadya Kumari |
| **24052160** | Prateek Pradhan |
| **24052163** | Priya Ranjan |
| **24052184** | Soumili Dutta |

**Faculty Mentor:** Dr. Chittaranjan Pradhan

---

## 📜 License

This project is licensed under the [MIT License](LICENSE).
