# Stage 2 report — universal ingestion, data quality, dataset isolation and warehouse

Date: 2026-10-27 · Environment: Windows, Python 3.10.8, DuckDB 1.5.6, pandas 2.2.1, FastAPI 0.110.0, 16 CPUs / 32 GB RAM.

## Summary

All uploads now go through one pipeline: streamed upload → inspection → explicit column mapping → background load into an isolated, versioned DuckDB star schema per dataset, with a before/after data-quality audit. A transactional SQLite registry tracks datasets, versions and jobs. Every analytics and OLAP endpoint requires an explicit `dataset_id`, and the benchmark is no longer loaded as a silent fallback. The dashboard has a new upload modal (preview, progress, cancellation, mapping review, job progress, results) and an audit tab showing raw → validated → cleaned → warehouse. The bundled 779,425-row benchmark loads in about 38 s and its revenue matches the reference to the penny (£17,374,804.27). The full pytest suite passes (156 tests). A 36-check headless-browser test of the dashboard also passes.

The precondition for Stage 3 is met: the selected dataset loads reliably and can be queried through the warehouse. The cube rebuild has not been started.

## Files changed

**New**
- `src/ingestion/` — `errors`, `ids`, `roles`, `dates`, `csv_source`, `mapping`, `inspection`, `pipeline`, `registry`, `jobs`, `service`
- `src/analytics/warehouse_frames.py` — warehouse-backed, LRU-cached frames for the pandas engines
- `src/app/middleware.py` (request body limits) · `src/app/routers/profiling.py` (stateless profiling endpoints split out) · `src/app/schemas/ingestion_schemas.py`
- `src/app/static/ingest.js` — upload modal and audit tab
- `migrations/duckdb/001_retail_star_schema.sql` · `migrations/registry/001_initial.sql`
- Tests: `test_ingestion_csv.py`, `test_ingestion_quality.py`, `test_ingestion_registry.py`, `test_ingestion_warehouse.py`, `test_ingestion_large.py`, `tests/ui_smoke.py` (manual browser test)
- `STAGE2_INGESTION_REPORT.md`

**Rewritten / modified**
- `src/config.py` (ingestion limits as env settings, `ENABLE_CLOUD_EXPORT`) · `src/app/main.py` (lifespan, typed error handlers, body limits, health)
- Routers `datasets`, `analytics`, `olap`, `warehouse`, `__init__` · schemas `analytics`, `dataset`, `warehouse`, `__init__`
- `src/analytics/dataset_resolver.py` (no implicit dataset, no file paths) · `src/warehouse/duckdb_engine.py` (per-dataset read-only connections, bound parameters, `topN ≤ 50`) · `src/warehouse/etl_engine.py` (missing keys no longer exported as the text `"None"`) · `src/preprocessing/__init__.py`
- `src/app/static/app.js`, `index.html`, `styles.css` (dataset selection persisted in `localStorage`, no-dataset state, stale-response guards, escaping)
- Tests: `conftest.py` (isolated temp root, ingestion helpers, `retail_dataset` / `benchmark_dataset` fixtures) and all phase/OLAP tests moved to explicit datasets
- `requirements.txt` (`scipy==1.15.3`, `duckdb>=1.5.6`), `.gitignore` (`data/datasets/`, `data/registry.sqlite3*`), `.env.example`, `readme.md`

**Deleted**: `src/preprocessing/universal_cleaner.py`, `src/preprocessing/dataset_registry.py` (JSON registry), `src/warehouse/session_preprocessor.py`, `src/warehouse/olap_sql_engine.py`, `src/app/routers/preprocessing.py`, `src/app/schemas/preprocessing_schemas.py`. `src/preprocessing/pipeline.py` stays as the offline reference implementation; a test checks that the new cleaning rules produce the same results.

## API changes

- **New**: `GET /api/datasets`, `GET /api/datasets/config`, `POST /api/datasets/uploads?filename=` (raw body, `201`), `GET /api/datasets/samples`, `POST /api/datasets/samples/{sample_id}`, `GET /api/datasets/{id}`, `GET|POST /api/datasets/{id}/inspection`, `POST /api/datasets/{id}/ingest` (`202`), `GET /api/datasets/{id}/audit`, `GET /api/datasets/{id}/issues`, `DELETE /api/datasets/{id}`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/cancel`.
- **Changed**:
  - All analytics, OLAP and export endpoints require `dataset_id`; `/api/olap/query` and `/api/olap/operate` take it as `state.dataset_id`.
  - Error responses: `400 dataset_not_selected` / `invalid_dataset_id`, `404 dataset_not_found`, `409 dataset_not_ready`.
  - Request bodies reject unknown fields, and JSON bodies are limited to 1 MB.
  - Errors are `{detail, code, hint?}` with no stack traces, paths or SQL.
  - `/api/warehouse/migrate` and `/etl/run` return `503` unless `ENABLE_CLOUD_EXPORT=true`.
  - `/api/health` reports registry and dataset counts.
- **Removed**:
  - `/api/datasets/available` and path-based `POST /api/datasets/profile` (they listed or read arbitrary server paths)
  - `/api/datasets/universal-upload`
  - `/api/preprocessing/*`
  - `/api/olap/upload-csv`, `/api/data/upload-csv`, `/api/olap/datasets*`
  - the server-side "active dataset"

## Ingestion lifecycle

1. **Upload**: the browser streams the file with XHR, so progress is real and `abort()` cancels. The server writes `.incoming/<token>.part` under a size limit and computes SHA-256. Interrupted, empty, binary or oversized uploads leave no file and no registry row. A completed upload becomes the read-only `source/original.csv` under a generated `ds_<12 hex>` ID.
2. **Inspect** (sample of 2 MB / 5,000 records):
   - encoding (UTF-8 / BOM / UTF-16 BOM; Windows-1252 fallback with a warning)
   - delimiter, decimal separator, line endings, header
   - 50-row preview and column profiles
   - timestamp group (`iso` / `dmy` / `mdy`), with ambiguity detection
   - suggested mapping (exact name / synonym / partial match; ties are left unassigned) and capability preview
3. **Ingest request**: the mapping is explicit. Day/month-ambiguous dates need `date_format` (`422 date_format_required`). Cleaning is opt-in.
4. **Background job**:
   - parse (Python `csv`, 50k-row chunks, exact line lineage) → validate (one primary rejection reason per record) → clean (ordered rules, first rule gets the credit; a preview is recorded when cleaning is off) → profile (raw / validated / cleaned) → build the star schema → verify (12 checks: every record has exactly one outcome, counts reconcile, grain, lineage, referential integrity, unique natural keys, exact revenue reconciliation, per-row revenue, date keys, cancellation flags, warehouse = cleaned profile).
   - Then publish: checkpoint, `os.replace` to `v<N>.duckdb`, a registry transaction, and finally removal of the old version file.
   - A failure or cancellation deletes the build files and leaves the previous version published.
5. **Audit & use**: the manifest (counts, rejections, warnings, cleaning, transformations, four-stage profiles, calendar/revenue checks, verification, timings, full config) is stored per version. `config_json` and its SHA-256 make a load reproducible from the raw upload.
6. **Delete**: removes the registry rows (cascade) and the dataset directory. Startup recovery marks interrupted jobs failed and removes `.part` files, build files and `tmp/` folders.

## Test results (actual)

- `python -m pytest -q`: **156 passed, 0 failed, 0 skipped** in 143 s. The benchmark-dependent tests ran because the bundled CSV is present.
  - Ingestion modules: csv 26, quality 17, registry 18, warehouse 8, large 2.
  - Legacy and phase modules updated to explicit datasets.
- During this stage, the suite caught and fixed:
  - two-digit years parsed as year 0011 and then rejected (format order)
  - the Windows memory sampler silently measuring nothing (64-bit handle truncation), which made the memory bound vacuous
  - missing customer/country exported as the string `"None"` by the cloud export
  - test cleanup that could not delete the read-only raw uploads on Windows, leaving about 98 MB in `%TEMP%` per run
  - two over-broad test assertions
- `python tests/ui_smoke.py` (headless Chrome 155): **36/36 checks passed**:
  - empty state with no dataset
  - drop handler, plus browser-side refusal of a non-CSV file and an oversized file (synthetic drop events, not an OS-level drag)
  - 50-row browser preview
  - upload → mapping → load → results
  - KPI equals the API value
  - audit with 4 stage columns, rejection listed and 12 verification rows
  - no execution of HTML injected via a description, header or display name
  - selection survives reload
  - switching datasets refreshes the KPIs and audit
  - OLAP tab opens without uncaught exceptions
  - throttled upload cancelled mid-stream leaves no `.part` file and no registry row
  - delete with confirmation
  - bundled sample loaded through the UI showing £17,374,804.27 and 36,969 invoices

## Performance observations

| Measurement | Result |
| :--- | :--- |
| Benchmark (779,425 rows, 102.7 MB): stage sample + inspect | 1.3 s (row estimate 764,478, −1.9%) |
| Benchmark load job | 38.1 s: parse 13.3, validate 3.3, clean 2.3, profile 6.1, warehouse 8.6, verify 0.6 |
| Benchmark working set during load | +650 MB over the 182 MB baseline (DuckDB `memory_limit` 2 GB, 4 threads) |
| Benchmark warehouse file | 87.6 MB (fact 779,425 rows, `dim_date` 739, products 4,631, customers 5,878, countries 41) |
| Synthetic 800,000 rows (66 MB) | 30–34 s load; working set +435 MB |
| Analytics frame (first request / cached) | EDA overview 1.8 s / 0.8 s |
| OLAP (DuckDB) on the benchmark | filters 0.08 s, KPIs 0.05 s, default query 0.16 s |
| Slow pandas paths (unchanged in Stage 2) | EDA trends 5.2 s, RFM k=4 4.3 s on the benchmark |
| Full test suite | 143 s, of which the benchmark fixture takes 40 s and the 800k-row test 34 s |

Benchmark reference values asserted by tests:
- 0 rejections; 2,846 `service_code` warnings; 0 calendar/revenue mismatches
- revenue 17,374,804.268 total, by year 683,504.01 / 8,374,496.09 / 8,316,804.16
- 36,969 invoices, 4,631 products, 5,878 customers, 41 countries
- AOV £469.98
- `dim_date` 739 days, 604 with sales

In a manual run, enabling cleaning on the benchmark removed 0 rows, because the bundled CSV is already cleaned.

## Unresolved limitations

1. **No authentication.** The API is intended for localhost. CORS origins are fixed in code. No CSP; Three.js is loaded from CDNs without SRI.
2. **Deferred to Stage 3:**
   - OLAP findings C3–C7 and F3 from the Stage 1 audit (the Invoices KPI counts rows)
   - the legacy pandas OLAP endpoints
   - the slow pandas EDA trends and RFM paths
3. **Supabase export unverified.** Kept behind `ENABLE_CLOUD_EXPORT` (default off). It still substitutes `GUEST` / `Unknown` for missing keys.
4. **Input formats:**
   - CSV only; no XLSX ingest
   - separate date and time columns are not combined
   - no currency symbols, space thousands separators or UTF-16 without BOM
   - timestamps limited to the documented allowlist
5. **Concurrency:** single-process design. Jobs run in an in-process thread pool (`INGEST_WORKERS=1`), so a restart fails running jobs instead of resuming them. Running several API processes against one registry is untested.
6. **Different "duplicate" definitions:**
   - the warning and cleaning rule compare mapped canonical fields ("Duplicate lines")
   - the raw profile counts records identical on every source field ("Exact duplicate records")
   - the audit labels and defines these two separately; the offline reference pipeline uses its own rule
7. **Browser test is manual.** `tests/ui_smoke.py` is not collected by pytest because it needs Chrome or Edge, and it checks behaviour rather than visual layout. Accessibility was not audited with assistive technologies.
8. **Benchmark tests need the bundled files.** The OLAP invariants, the defect checks, the benchmark reference test and the real-file profiling tests skip when `data/processed/online_retail_cleaned.csv` (or the raw workbook) is absent.
9. **Unused legacy files, not deleted (your call):**
   - the tracked `data/warehouse/*.duckdb` files and `outputs/dataset_registry.json`
   - the untracked `data/raw/ds_test_*.csv` files written by the old upload flow
