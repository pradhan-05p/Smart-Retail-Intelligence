# Stage 1 — Repository Audit, Root-Cause Analysis & Engineering Plan

**Project:** Smart Retail Intelligence Engine
**Audit date:** 2026-10-26
**Git state at audit:** branch `main`, commit `f4110ad`, working tree clean
**Method:** static code reading of the full `src/` tree, the frontend, tests, migrations and docs; read-only DuckDB/pandas probes of the committed data; one full, sandboxed `pytest` run. No production/schema/data mutations were made. Real `data/` and `outputs/` were protected by redirecting path env vars to a sandbox; a before/after hash snapshot confirms they were untouched.

Every finding is tagged **CONFIRMED** (read in code or reproduced) or **SUSPECTED** (inferred, not executed). All temp audit files live under `.audit_tmp/` (git-ignored, safe to delete).

---

## 1. Actual stack (verified, not assumed)

| Layer | Reality | Notes |
|---|---|---|
| Runtime | Python 3.10.8 (64-bit) | `where python` → user Python, no venv active |
| API | FastAPI 0.110.0, Starlette 0.36.3, Uvicorn 0.28.0, Pydantic 2.14.1 | |
| Data | pandas 2.2.1, numpy 1.26.4, openpyxl 3.1.2 | `pyarrow` **not installed** |
| ML / mining | scikit-learn 1.7.2, mlxtend 0.23.4, joblib 1.5.3 | `scipy` **used** (`eda_engine.py`) but **absent from `requirements.txt`** (installed transitively) |
| Analytical warehouse | **DuckDB 1.5.6** — one isolated `.duckdb` file per dataset under `data/warehouse/` | This is the real engine, not PostgreSQL |
| Cloud warehouse (optional) | Supabase 2.33.0, psycopg2-binary 2.9.13 | ETL path present but largely non-functional (see H5); real keys live in untracked `.env` |
| Frontend | Zero-build vanilla HTML/CSS/JS served by FastAPI `StaticFiles` | Three.js **r128** + OrbitControls 0.128 via two CDNs |
| Node | v22.19 present | Only `package.json` dep is `@supabase/server` (unused); no build pipeline |

**Immediate documentation contradictions (CONFIRMED):**
- README/PRD/STAGES call PostgreSQL the primary warehouse — false; DuckDB is primary, Postgres is an optional (broken) ETL target. README itself later says Postgres is "not required".
- README/CODEBASE_GUIDE/PRD claim **Chart.js** — not present anywhere in `src/app/static`.
- `SWAYAM_REPORT_SECTIONS.md` claims a **React 18 + Babel** frontend — false; it is vanilla JS.
- `scipy` is a real dependency but is missing from `requirements.txt`.

---

## 2. Dependency map (UI → calculation)

The frontend (`app.js`) issues 18 `fetch` calls through one `api()` wrapper. Backend routers mount under `/api`; the OLAP router is mounted **twice** (`/api` and `/api/v1`) and also exposes prefix-less aliases (`/api/filters`, `/api/kpis`, `/api/cube-config`, `/api/3d-cube`, `/api/analytics`, `/api/data/upload-csv`).

| Feature (tab) | UI entry | Endpoint(s) | Service / engine | Data source actually read |
|---|---|---|---|---|
| Upload & clean | header Upload | `POST /api/datasets/universal-upload` | `UniversalCleaner` | raw upload → `data/processed/{id}_cleaned.csv` |
| EDA / KPIs | Overview tab | `GET /api/analytics/eda/*` (6 calls) | `EDAEngine` via `DatasetResolver` | `data/processed/online_retail_cleaned.csv` (re-read per call) |
| Data-quality audit | Audit tab | `GET /api/preprocessing/audit` | router inline | **hardcoded literals** for benchmark (C8) |
| RFM | Segments tab | `GET /api/analytics/rfm/segments` | `RFMEngine` (KMeans, re-fit per call) | cleaned CSV |
| Repeat-purchase ML | ML tab | `POST /api/analytics/repeat-purchase/train` | `RepeatPurchaseML` (re-train per call) | cleaned CSV |
| Market basket | Basket tab | `POST /api/analytics/basket/mine`, `GET /basket/recommend` | `MarketBasketEngine` (re-mine per call) | cleaned CSV |
| 3D OLAP cube | OLAP tab | `POST /api/olap/query`, `GET /api/olap/filters` | `DuckDBOlapEngine` | `data/warehouse/warehouse_{id}.duckdb` |
| OLAP CSV upload | OLAP modal | `POST /api/olap/upload-csv` | `DuckDBWarehouse.build_warehouse_from_csv` | raw upload → per-dataset DuckDB |
| Dataset switch/delete | header | `GET/POST/DELETE /api/preprocessing/datasets*` | `DatasetRegistry` | `outputs/dataset_registry.json` |

**Legacy/dead reachable paths:** `GET /api/olap/cube-config`, `/olap/3d-cube`, `/olap/analytics` and the OLAP-upload *ValueError fallback* route into the **legacy pandas `OLAPEngine`** (`src/warehouse/olap_engine.py`), a different engine from the live `DuckDBOlapEngine`. The UI never calls these three, but they are public.

---

## 3. Application run (STEP 3 result)

- **Setup used:** `pip install -r requirements.txt`; app entry `uvicorn src.app.main:app`. No `.env` required for local DuckDB mode.
- **Test suite (sandboxed, real dirs protected):** `python -m pytest -q` → **95 passed, 0 failed, 179 warnings, 298 s (~5 min)**. Log: `.audit_tmp/pytest_run1.txt`.
  - This **contradicts README's "79 passed / 100% pass rate"** — there are 95 test functions in 10 files, not 79 in 8.
  - **Slowest tests (measured):** `test_api_basket_endpoints` 63.3 s, `test_api_eda_endpoints_with_active_dataset` 43.9 s, `test_api_olap_endpoints` 30.2 s, `test_api_analytics…rfm_and_repeat_purchase` 15.6 s. These prove the "sub-50 ms / sub-second" performance claims are false at the request level — the 100 MB CSV is re-read and models re-fit on every call (P1).
  - 179 warnings (sklearn `UserWarning`, pandas/`httpx`/`datetime.utcnow` `DeprecationWarning`).
- **Server start / browser console:** not launched in this environment (headless). Frontend defects below are code-confirmed, not browser-observed; this is called out per finding. Edge 156 and Chrome 155 are installed if interactive verification is wanted in Stage 2.
- **Supabase/Postgres:** not exercised against a live project. ETL correctness assessed from code + migration only.

**Environmental blockers (recorded, not worked around):** no live browser automation run; no live Supabase round-trip. Everything else was executed.

---

## 4. Findings

Format per item: **ID. Title** — Severity · CONFIRMED/SUSPECTED. *Evidence* · *Root cause* · *Impact* · *Fix*.

### 4.1 Critical correctness bugs

**C1. `unit_price` is used as revenue for any dataset without a revenue-named column** — Critical · CONFIRMED (code).
*Evidence:* `dataset_resolver.py` `discover_column_roles` picks the first `ROLE_MONETARY` column as `revenue_col` (~line 179); `column_role_detector` tags any `price/cost/rate/fee/amount` numeric column as `ROLE_MONETARY`. `_ensure_revenue_metric` early-returns if a revenue col exists, so the qty×price branch is unreachable.
*Root cause:* role heuristic conflates "monetary" with "revenue"; no qty×price precedence.
*Impact:* revenue, AOV, trends, Pareto, RFM monetary and all ML monetary features become sums of unit prices for uploads and raw-file fallback. **Benchmark is unaffected** (it has a real `total_revenue` column).
*Fix:* compute revenue as qty×price when no explicit revenue column; never treat a bare price column as revenue; unit-test with a price-only dataset.

**C2. DuckDB warehouse revenue does not reconcile to the cleaned CSV / pipeline — penny drift** — Critical · CONFIRMED (reproduced).
*Evidence:* `duckdb_engine.build_warehouse_from_csv` casts `unit_price` to `DECIMAL(12,2)` then computes `CAST(quantity*unit_price AS DECIMAL(12,2))` (~lines 179, 214). Measured on the committed warehouse vs CSV: **£17,374,804.25 (warehouse) vs £17,374,804.27 (CSV/pipeline)**; 2010 total £8,374,496.08 vs £8,374,496.09. 18 rows carry sub-penny prices (e.g. `PADS` at 0.001).
*Root cause:* rounding `unit_price` to 2 dp before multiplying; 0.001 prices truncate to 0.00.
*Impact:* directly violates **ADR-004** ("exact penny match £17,374,804.27") and the UI's "Equal to the penny" integrity badge; with cleaning rules on, the 0.001-price rows get dropped (price ≤ 0).
*Fix:* store `unit_price` as `DECIMAL(12,4)` (or `DOUBLE`) and carry `total_revenue` from the already-computed CSV column; round only for display.

**C3. OLAP grand total, invoice count and integrity check ignore the active query's filters** — Critical · CONFIRMED (code).
*Evidence:* `DuckDBOlapEngine.query` computes `totals.grand_total`, `row_count` and the three integrity totals from **unfiltered** `fact_sales` (`duckdb_engine.py` ~704–731, 773), independent of slice/dice/where.
*Root cause:* integrity/grand-total block hard-queries the base table instead of the filtered CTE.
*Impact:* slicing to "United Kingdom" still shows the global £17.3M; the **"Invoices" KPI shows `count(*)` of fact rows, not distinct invoices** (distinct invoices are computed but never returned). The invariant test `test_invariant_slice_and_clear_conservation` "passes" only because of this bug.
*Fix:* derive totals from the same filtered result set; return `count(distinct invoice_no)` for the invoices KPI.

**C4. CUBE subtotals are computed only over the visible top-N members** — Critical · CONFIRMED (code).
*Evidence:* the CUBE query is bounded by `cube_where` = `expr IN (visible top-N)` (~573–585), so `GROUP BY CUBE(...)` sees only the ≤6 members per axis.
*Root cause:* top-N bounding applied to the aggregation, not just to the display grid.
*Impact:* the `()` grand total and every subtotal in CUBE mode disagree with the true grand total whenever any axis is truncated — **always true on the benchmark** (4,631 products, topN 6). The on-screen "Multi-Level Aggregation Integrity Verified / Equal to the penny" panel is therefore misleading.
*Fix:* compute CUBE/ROLLUP over the full table (or over an explicit "Other" bucket) so subtotals reconcile; only bound the rendered grid.

**C5. Drill-down into a member returns an empty cube** — Critical · CONFIRMED (code).
*Evidence:* `op_drilldown` sets the **child-level** filter to the parent member (`duckdb_engine.py` ~829–831), e.g. drilling year→quarter stores `filters.time=['2010']`, which the query then compares against the quarter expression `CONCAT(year,'-Q',quarter) IN ('2010')` (~484–487) → no rows.
*Root cause:* parent selection stored at the wrong hierarchy level; no parent-path state.
*Impact:* the headline OLAP interaction (double-click/drill) yields an empty grid; drill-down path/parent is not preserved.
*Fix:* keep a parent-path filter at the parent level while descending the child level; add a drill-down path test.

**C6. Pivot does nothing on the server** — High · CONFIRMED (code).
*Evidence:* `axis_defs`, `a1_name/a2_name/a3_name` are computed but never used (~558–566); cells are always keyed `time/geo/product`; only `axisOrder` is echoed.
*Impact:* pivot only reorders columns client-side; the documented "axis rotation, zero data change" is cosmetic and the server contract is inconsistent.
*Fix:* either implement real axis mapping server-side or document pivot as a pure client reorder and remove the dead server code.

**C7. NULL dimension values and subtotal rows are indistinguishable (`__ALL__`)** — High · CONFIRMED (code).
*Evidence:* `query` maps SQL `NULL` to `"__ALL__"` (~638–640), the same token used for CUBE subtotals; NULL members surface as the string `"None"` in member lists.
*Root cause:* no use of `GROUPING()` flags to separate real NULLs from rollup slabs (the flags are selected but the NULL/subtotal collapse defeats them).
*Impact:* violates **ADR-003**; genuine NULL members vanish from the grid yet still count in the (unfiltered) grand total.
*Fix:* use `GROUPING(col)` to label subtotals; render real NULLs as an explicit "(unknown)" member distinct from `All`.

**C8. The Data-Quality "audit" endpoint returns fabricated, internally inconsistent numbers** — Critical · CONFIRMED (code).
*Evidence:* `preprocessing.py` `/audit` (~410–462) returns hardcoded literals for `online_retail_ii`: raw 1,067,371; missing 243,007; duplicates 34,166; **"total_columns before 8 / after 19"** while the real cleaned file has **17 columns**; step 11 reports `rows_removed: 0` while rows go 986,379 → 779,425 (**206,954 rows silently unexplained**, almost certainly the dropped missing-customer rows mislabelled as "kept as GUEST"). A test (`test_phase2 #12`) asserts these literals, so the fabrication is "verified" by a tautological test.
*Root cause:* audit numbers typed into the handler instead of computed from before/after frames.
*Impact:* the audit tab is fake data presented as a reconciled audit; directly contradicts the project's own "NO FAKE DATA" rule (`prompt0_extracted.txt`).
*Fix:* compute before/after from the raw vs cleaned frames (or from a persisted cleaning manifest); delete the literal block and the tautological test.

**C9. Service / non-merchandise codes are counted as merchandise revenue** — High · CONFIRMED (reproduced).
*Evidence:* warehouse revenue by code: `M` £151,777.67, `POST` £124,648.04, `C2` £12,546, `DOT` £11,906, `ADJUST` £3,538, `BANK CHARGES` £450, `TEST001/TEST002`, etc. — ~**£306k (~1.8%)**. The pipeline only strips these from the *basket* input, not from cleaned data/revenue. `MarketBasketEngine` filters a service-code set against the **Description** column, not StockCode, so `POSTAGE` still enters baskets. Three different service-code sets exist (`pipeline.NON_PRODUCT_CODES`, `market_basket.NON_MERCHANDISE_CODES`, `profiler`), none identical.
*Impact:* inflated revenue/top-products; inconsistent "net sales" across tabs.
*Fix:* one canonical service-code list applied by StockCode; decide once whether service lines count toward revenue and apply everywhere.

### 4.2 High-priority architecture & data-integrity

**H1. `DatasetResolver` silently substitutes the benchmark and mislabels datasets** — High · CONFIRMED.
Benchmark CSV is returned (relabelled `online_retail_ii`) when an implicit/`active` request has no usable active file (`dataset_resolver.py` ~102–117); a `POST` body with both `dataset_id` and `file_path` returns the file's data under the *other* id. Arbitrary `file_path` is read from disk (see P4). *Fix:* explicit-id never falls back; return a visible flag when substitution happens; drop `file_path` from client input.

**H2. Dataset registry is non-atomic, unlocked and self-destructs on corrupt JSON** — High · CONFIRMED.
`_save` is `open('w')`+`json.dump` (no temp+rename, no lock); `_load` swallows a parse error into `{}` and, because the file still exists, the benchmark seed is skipped and the next save **persists an empty registry permanently**. `list_datasets`/`get_active_dataset`/`cleanup_invalid_datasets` run on GET and rewrite the file. *Fix:* atomic write (`os.replace`), file lock, keep a backup, never overwrite on parse failure.

**H3. Deletion violates raw-immutability and orphans warehouses** — High · CONFIRMED.
`delete_dataset` unlinks `raw_path` (violates **ADR-001** "data/raw is read-only"), unlinks the benchmark *basket* file (unprotected), and never deletes the `.duckdb` warehouse (orphans). Three DELETE endpoints exist with different semantics (`/api/datasets/{id}`, `/api/preprocessing/datasets/{id}` identical; `/api/olap/datasets/{id}` additionally drops the DB before checking existence → can 404 after deleting). The UI "Remove from dropdown" button actually deletes files (`delete_files` defaults `True`). *Fix:* never touch `data/raw`; one delete path; delete the DuckDB file; confirm destructive intent in the UI.

**H4. Three competing OLAP engines + two clashing state models** — High · CONFIRMED.
`duckdb_engine` (live), `olap_engine` (legacy pandas, reachable via 3 legacy GETs + upload fallback), `olap_sql_engine` (test-only, misleading docstring claiming psycopg2→Supabase→pandas; its Supabase `select` references columns the schema lacks and is swallowed). Two `OlapState`/`OlapFilters`/`OlapLevels` classes with the same names but incompatible fields (`axisOrder`/`showTotals`/`topN` vs `axis_order`/`show_subtotals`/`top_n`). The acceptance test posts snake_case fields that Pydantic silently drops. *Fix:* keep `duckdb_engine` only; delete `olap_sql_engine`; migrate or remove the 3 legacy routes; one state model.

**H5. Supabase/Postgres ETL is largely non-functional and insecure** — High · CONFIRMED (code) / SUSPECTED (live limits).
`/warehouse/migrate` splits the SQL on `;`, but the file header "Run this script once; it is fully idempotent" breaks the split and then depends on an `exec_ddl` RPC that does not exist → no tables created. `_upsert_dim_*` put 5,878 / 4,631 natural keys into a single `.in_()` URL with no pagination (PostgREST default 1,000-row cap silently truncates → facts dropped at the `continue`), and the fact `UNIQUE(invoice_no,product_key,date_key)` + `ignore_duplicates` **collapses 10,560 benchmark rows (~£87k)**. No transactions (partial loads commit), service-role key on every call, migration has **no RLS/grants**. `/warehouse/status` and `/health` report failures as "schema missing"/"healthy". *Fix:* if the cloud path is required, rewrite with batched/paginated upserts, transactions, RLS and a working migration runner; otherwise move it behind an explicit opt-in and off the default surface.

**H6. Three divergent cleaning engines + three upload flows** — High · CONFIRMED.
`pipeline.py` (canonical, produced the 779,425-row benchmark), `universal_cleaner.py` (dedups all columns *before* retail filters, fills `UNKNOWN` instead of dropping, parses numeric columns as 1970 datetimes, computes no revenue), `session_preprocessor.py` (**clips outliers destructively — violates ADR-005**), and `duckdb_engine` build rules (no dedup, 2-dp price). The same file through `/datasets/universal-upload` vs `/preprocessing/upload` vs `/olap/upload-csv` yields different row counts/revenue. *Fix:* one cleaning module; the DuckDB build and all upload routes call it.

**H7. Dataset isolation is inconsistent across endpoints** — High · CONFIRMED.
`/olap/filters` and `/olap/kpis` default to `online_retail_ii`; `/olap/3d-cube` and `/olap/analytics` use the active dataset; `/olap/cube-config` mixes both in one response; `OlapState.dataset_id` defaults to `online_retail_ii` so the active-dataset fallback rarely fires. In the UI the **OLAP tab stays on `online_retail_ii`** regardless of the header dataset selector. *Fix:* a single dataset-resolution rule; OLAP state follows the active dataset.

**H8. `/api/olap/datasets` calls a method that doesn't exist** — High · CONFIRMED.
`list_olap_datasets` calls `registry.get_all_datasets()`, which is not defined anywhere → 500. Not caught because the UI never calls it. *Fix:* use `list_datasets()`.

**H9. `GUEST` vs `GUEST_` guest-filter mismatch** — Medium · CONFIRMED.
Producers write `"GUEST"`; every analytics engine filters `startswith("GUEST_")`. POS datasets then show `has_customer_tracking=true` with 1 customer; RFM/ML include the guest bucket. *Fix:* one guest sentinel and one predicate shared across engines.

### 4.3 Frontend, interaction & visual

**F1. Every tab click throws `ReferenceError`; the WebGL loop never pauses** — High · CONFIRMED (code).
`app.js:63/65` call `onOlapTabActive()` and `stopOlapAnimation()`, **neither defined**; there is no `cancelAnimationFrame` anywhere. Tab switching still works (the class toggle runs first) but the render loop runs forever — violates **ADR-008**. *Fix:* implement both functions; pause/resume `requestAnimationFrame` on tab change.

**F2. Stored XSS via OLAP focus values and CSV-derived labels** — High · CONFIRMED (code) / SUSPECTED (browser exec).
`focus.value` flows into `innerHTML` in the breadcrumb (`app.js:911/915/920`) and info panel (`1177/1185`); `select` options are built with `innerHTML +=` from CSV-derived countries/stock codes (`1695–1722`). No CSP, no auth raises impact. *Fix:* `textContent` or escape all server/CSV-derived values; add CSP.

**F3. Mislabeled / misleading KPIs and badges** — High · CONFIRMED.
"Invoices — Distinct orders" shows `row_count` (= `count(*)`); "Grand Total" always prefixes `£` even for quantity/invoices measures; the trends "Share" column is share-of-peak-month, not share-of-total; "Integrity Verified / Equal to the penny" shows unconditionally and never reads `pence_match` (which is itself false under CUBE, C4). *Fix:* bind labels to the actual measure; show integrity only when `pence_match` is true and totals are filter-aware.

**F4. Dataset switching leaves stale/!wrong state** — High · CONFIRMED.
Main upload shows the *old* dataset name (dropdown reloaded before state updates); OLAP upload never refreshes the other tabs; `refreshAll` calls `loadBasket()` with no args, ignoring the thresholds the user typed; EDA/RFM/ML/basket have no request-abort, so a slow response for dataset A overwrites dataset B. *Fix:* centralize dataset state; abort/guard in-flight requests; refresh all tabs on switch.

**F5. Three.js resource leak + fragile vendor loading** — Medium · CONFIRMED (code) / SUSPECTED (leak magnitude).
Disposal frees only direct children; edge `LineSegments`/materials attached as mesh children are never disposed and `baseEdgesGeo` is rebuilt every render (ADR-008). CDN `<script>`s have no SRI, are render-blocking, and come from two different CDNs; Google Fonts `@import` leaks the client IP and chains a blocking request. *Fix:* recursive dispose; vendor the JS locally with SRI or `defer`; self-host the font.

**F6. Accessibility, responsiveness, and broken CSS** — Medium · CONFIRMED.
Tabs/modals lack ARIA roles, focus trap and Esc handling; dropzones are keyboard-inaccessible; many `<label>`s are unassociated; contrast fails AA for muted text (`#94a3b8` ≈ 2.6:1) and white-on-emerald buttons (≈ 3.8:1); a single 768px breakpoint and a fixed-size canvas leave the cube non-responsive; no `prefers-reduced-motion`. **Undefined CSS classes** (`modal-overlay`, `modal-card`, `btn-secondary`, `btn-sm`, `badge-rose`, `form-label`) and **undefined vars** (`--radius`, `--radius-xs`, `--rose-600`, `--text-primary`) mean the OLAP modal and several buttons render unstyled. *Fix:* add roles/labels/focus management, define the missing classes/vars, add a reduced-motion rule and more breakpoints.

**F7. "Zero fake data" claims contradicted by the UI** — Medium · CONFIRMED.
`olap.py` header says "Zero fake data" yet `/olap/cube-config` returns a hardcoded fallback config on error; the audit tab is hardcoded (C8); the upload modal shows fake 30%/65% progress before the request is sent and advertises "up to 1GB" with no limit. *Fix:* remove fake fallbacks/progress; show real state.

### 4.4 Performance, memory & security

**P1. No caching; 100 MB CSV re-read and models re-fit on every request** — High · CONFIRMED (measured).
No cache in `src/analytics`; each call does `read_csv` + full role inference + `df.copy()`. A dataset switch fires ~13 requests; RFM re-fits KMeans, ML re-trains RF/LR, Apriori re-mines, and `/basket/recommend` re-mines on every search. Measured endpoint latencies 15–63 s. *Fix:* cache per `(dataset_id, file mtime)`; push aggregation into DuckDB; persist trained models.

**P2. `olap_sql_engine._df_cache` is class-level, unkeyed, never cleared** — Medium · CONFIRMED. Stale across datasets (test-only module today, but a trap). *Fix:* delete the module or key+invalidate the cache.

**P3. SQL injection / unbounded identifiers in DuckDB SQL** — High · CONFIRMED (code) / SUSPECTED (exploit).
`query` f-string-interpolates filter values, members and the CSV path (`~135, 174–182, 486–498`); `topN` is an unbounded int; `olap_engine` `block_limit` is unbounded → `MultiIndex.from_product` memory DoS. *Fix:* parameterize values, whitelist identifiers, bound `topN`/`block_limit`.

**P4. No authentication; arbitrary file read/write/delete; info leaks** — High · CONFIRMED.
No auth/middleware on any route. `POST /api/datasets/profile` and `/api/preprocessing/run` read any `.csv/.xlsx/.xls` path on disk (existence oracle + first-rows disclosure); unsanitized `dataset_id`/filename allow path traversal on write; `/run` + `DELETE` form an arbitrary-file-deletion chain. Service-role key used for all Supabase calls. `detail=str(exc)` leaks internals and absolute paths. Whole files read into memory; `openpyxl` parses untrusted zip/XML (bomb exposure); async handlers do blocking pandas/DuckDB work. Only mitigation: default `HOST=127.0.0.1`. *Fix:* add auth before any network exposure; drop client `file_path`; sanitize ids/filenames and enforce path containment; size limits; generic error messages; least-privilege key.

**P5. Market-basket memory blow-up + swallowed errors** — High · CONFIRMED.
`TransactionEncoder` builds a dense matrix with no item cap; `min_support` accepts 0.0001; `sample_size` is unbounded. Broad `except` turns an `apriori` failure into `NO_RULES_FOUND` and an `association_rules` failure into `SUCCESS` with 0 rules. *Fix:* cap items/transactions, floor `min_support`, surface real errors.

### 4.5 Redundant code & dependencies

- **R1. Dead/test-only modules:** `olap_sql_engine.py` (imported only by one test), `session_preprocessor.py` (one test). Legacy `olap_engine.py` reachable only via legacy routes/upload fallback. *Recommend* removal or consolidation.
- **R2. Duplicated logic:** data-prep ×4, guest filter ×6, revenue calc ×3, calendar derivation ×4, cleaning rules ×3–4, identical DELETE handler ×2, basket builders ×2, three different service-code sets.
- **R3. Dependency issues:** `package.json` `@supabase/server` unused (unusual name — verify it is not a typosquat before any `npm install`); `scipy` missing from `requirements.txt`; `pyarrow` not installed; psycopg2 path largely dead.
- **R4. Committed test artifacts in git:** 6 × `data/warehouse/warehouse_*_test.duckdb`, `data/raw/ds_test_*_test.csv`, `outputs/preprocessing/*.csv` (a 3-row test output currently served by `/preprocessing/report`), and profiling JSON. `.gitignore` has no `data/warehouse` rule. *Recommend* untrack + ignore.
- **R5. AI-tooling leftovers committed:** `.agents/` (252 files), `.claude/` (131 files), `prompt0_extracted.txt`, `skills-lock.json` — not used by the app; repo bloat.

### 4.6 Documentation vs reality (summary)

CONFIRMED mismatches to correct: 79→**95** tests; referenced files that **don't exist** (`tests/test_warehouse_etl.py`, `test_olap_engine.py`, `test_preprocessing.py`, `test_customer_ml.py`, `test_market_basket.py`, plus several more in STAGES/PRD; `src/warehouse/star_schema_etl.py`; `supabase_client.py`; `LICENSE`); documented endpoints that don't exist (`/warehouse/health`, `/olap/config`, `/olap/cube/3d-data`, …); PostgreSQL-primary, Chart.js and React/Babel claims false; sub-50 ms / 60 FPS / zero-GPU-accumulation unverifiable (no timing or memory assertions exist); rule count 57 vs 33; products 4,631 vs 4,646; columns 19 vs 17; a Phase 8 that `main.py` omits; inconsistent tab numbering. DECISION.md ADRs **contradicted by code**: ADR-001 (delete unlinks raw), ADR-003 (NULL/GROUPING), ADR-004 (penny match), ADR-005 (destructive clip in `session_preprocessor`), ADR-008 (undefined stop function). ADR-009 (strict Apriori thresholds) largely **holds** on the API surface (adaptive fallback is gated off).

---

## 5. Existing tests & missing coverage

**State:** 95 tests, all passing, but with structural weaknesses.
- **Side effects on real dirs:** without the env sandbox I applied, the suite writes into `data/raw`, `data/processed`, `data/warehouse`, `outputs/preprocessing`, `outputs/profiling` and `outputs/dataset_registry.json`; `conftest.cleanup_test_artifacts` deletes real files by **substring** (it removes `latest_profile.json` because it contains `test_profile`) and prunes every non-benchmark registry entry. Six `*_test.duckdb` files and `ds_test_*` CSVs are left behind (now committed).
- **Real network:** `test_api_health` and the `olap_v2` suite make live Supabase calls when `.env` is set.
- **Tautological / weak tests:** audit literals (C8); slice "conservation" passes only because of C3; `pence_match` compares full-table aggregates; the cell-role test re-implements the JS inside the test; baseline `roc_auc ≥ 0.5` always holds for a `DummyClassifier`; market-basket "threshold integrity" only checks echoed metadata. Several are order-dependent (`latest_profile`, active-dataset).
- **Test-only production code:** `olap_sql_engine.py`, `session_preprocessor.py`.

**Missing coverage (none exist today):** NULL-vs-subtotal via `GROUPING()`; subtotal = Σ(children); `()` = true grand total; drill-down parent/path and member drill-down on DuckDB; pivot value-invariance; slice/dice cell-level filter correctness; zero vs missing cells; dataset isolation across endpoints; deletion semantics; registry concurrency/atomicity; **any** frontend/JS test; XSS; upload size limits; SQL-injection.

---

## 6. Recommended architecture & stack decisions

1. **Keep DuckDB as the single analytical warehouse.** It already delivers real ANSI `ROLLUP/CUBE/GROUPING`, embedded, zero-config, fast. Build the warehouse once per dataset and serve EDA/RFM/top-N from SQL too, instead of re-reading the CSV in pandas.
2. **Quarantine or remove the Supabase/Postgres path.** It is non-functional (H5) and insecure (no RLS, service-role everywhere). Unless a genuine cloud requirement exists, move `/warehouse/*` off the default surface; if retained, rewrite migration/pagination/transactions/RLS. *Migration impact:* low — nothing in the UI depends on it.
3. **Collapse to one OLAP engine and one `OlapState`.** Delete `olap_sql_engine.py`; retire `olap_engine.py` (either back the 3 legacy routes with DuckDB or remove them). *Impact:* deletes ~2 modules + 7 test functions that cover unused code.
4. **One cleaning module** (promote `pipeline.py`); the DuckDB build and all upload routes call it; store `unit_price` at 4 dp and carry `total_revenue` through (fixes C2); keep `Invoice/StockCode/Customer ID` as strings end-to-end.
5. **Consolidate to one upload endpoint and one delete path;** never write/delete under `data/raw`.
6. **Compute the audit from data;** delete the hardcoded block (C8).
7. **Security baseline before any deployment:** auth/API-key (or keep localhost-only and say so), input validation (size, extension+content, path containment, id/filename sanitization), parameterized SQL, generic errors.
8. **Frontend:** fix C-level data bugs' surfaces (KPIs, integrity badge), define the missing functions/CSS, escape all injected values, dispose Three.js resources and pause the loop, add SRI/local vendoring, a11y and reduced-motion.
9. **Docs:** rewrite README/DECISION/STAGES/PRD to match reality (test count, stack, endpoints, warehouse); remove dead references; add or drop the LICENSE badge.
10. **Add a results cache** keyed by `(dataset_id, mtime)` and persist trained models to kill the 15–63 s latencies (P1).

---

## 7. File-by-file implementation sequence (evidence-based)

Ordered to fix correctness first, then integrity, then UX/security, then cleanup. Each step is independently verifiable.

1. **`src/warehouse/duckdb_engine.py`** — C2 (4-dp price / carry revenue), C3 (filter-aware totals + distinct invoices), C4 (full-table CUBE), C5 (drill-down parent path), C7 (`GROUPING()`-based NULL/subtotal labelling), P3 (parameterize/whitelist, bound `topN`). *Biggest correctness surface; everything OLAP depends on it.*
2. **`src/analytics/dataset_resolver.py`** — C1 (revenue = qty×price; never bare price), H1 (no silent benchmark substitution; drop `file_path`), caching hook. *All analytics flow through here.*
3. **`src/app/routers/preprocessing.py`** — C8 (compute audit from data), H3 (safe delete), P4 (drop `file_path`, sanitize ids). 
4. **`src/preprocessing/dataset_registry.py`** — H2 (atomic+locked writes, corrupt-safe load), H3 (don't unlink raw / benchmark basket; remove DuckDB on delete), `get_all_datasets`/`list_datasets` naming (H8).
5. **`src/app/routers/olap.py`** — H7 (one dataset rule; OLAP follows active), H8 (method name), F7 (remove hardcoded fallback), retire/relocate legacy GETs.
6. **Cleaning consolidation** — promote `src/preprocessing/pipeline.py`; make `duckdb_engine.build_warehouse_from_csv`, `universal_cleaner.py` and the upload routes converge on it; remove destructive clip in `session_preprocessor.py` (H6, ADR-005). 
7. **`src/analytics/{eda_engine,rfm_engine,repeat_purchase_ml,market_basket}.py`** — H9 (guest sentinel), C9 (service codes by StockCode), P5 (bounds + real errors), de-duplicate shared prep.
8. **`src/app/static/app.js`** — F1 (define `onOlapTabActive`/`stopOlapAnimation` + `cancelAnimationFrame`), F2 (escape injected values), F3 (correct KPIs/integrity), F4 (dataset state + abort), F5 (dispose).
9. **`src/app/static/index.html` + `styles.css`** — F6 (ARIA/focus/labels/contrast/breakpoints/reduced-motion; define missing classes/vars), F5 (SRI/local vendor/self-host font), F7 (real progress, drop "1GB").
10. **`src/warehouse/olap_sql_engine.py`, `session_preprocessor.py`, legacy `olap_engine.py`** — R1 removal/consolidation after step 5.
11. **`requirements.txt`, `.gitignore`, `package.json`** — R3/R4 (add scipy, ignore `data/warehouse`, untrack test `.duckdb`, review/remove `@supabase/server`).
12. **Docs (`readme.md`, `DECISION.md`, `STAGES.md`, `PRD.md`, audit docs)** — §4.6 corrections.
13. **`migrations/001_star_schema.sql` + `src/warehouse/etl_engine.py` + `src/app/routers/warehouse.py`** — H5, only if the cloud path is retained.

---

## 8. Verification plan (per fix)

- **C1:** unit test a price-only dataset → revenue == Σ(qty×price), not Σ(price); regression test that the benchmark total stays £17,374,804.27.
- **C2:** after switching to 4-dp price, assert warehouse `sum(total_revenue)` == CSV `17,374,804.27` to the penny and per-year 2010 == 8,374,496.09; keep the integrity test but make it compare filtered totals.
- **C3/C4:** new tests — slice UK ⇒ grand_total == independent `WHERE country='United Kingdom'` sum; CUBE `()` cell == full-table sum; every subtotal == Σ of its children; Invoices KPI == `count(distinct invoice_no)`.
- **C5:** drill year→quarter on 2010 returns only 2010 quarters, non-empty; parent path preserved across a further drill.
- **C6:** pivot swap leaves every cell value unchanged (compare multisets before/after).
- **C7:** a dataset with a real NULL country shows a distinct "(unknown)" member separate from `All`; `GROUPING()` flags correct.
- **C8:** audit numbers recomputed from frames match an independent pandas count; delete the literal-asserting test.
- **C9/H9:** service codes excluded by StockCode everywhere; a POS dataset reports guest correctly.
- **H2/H3:** kill-test — corrupt the registry JSON, confirm the benchmark survives and no empty file is written; delete a dataset and confirm `data/raw` is untouched and the `.duckdb` is removed.
- **H5:** against a disposable Supabase project, confirm migration creates all tables, the full benchmark loads without row loss, and RLS blocks anon writes.
- **H7/F4:** switch dataset in the UI and assert all tabs (incl. OLAP) query the new id (network inspection / integration test).
- **F1/F5/F6/F2:** headless Chrome/Edge (both installed) — no console errors on tab switch; `requestAnimationFrame` stops on leaving the OLAP tab; WebGL context/memory stable across 50 re-renders; injected `<img onerror>` in a country name does not execute; axe/Lighthouse a11y pass.
- **P1:** second identical request served from cache (assert ≪ first); dashboard switch issues one batched/needed set of calls.
- **P3/P4:** fuzz filter values with quotes/`--`; attempt `file_path=/etc/hosts` and `dataset_id=../../x` → rejected; oversized upload → 413.
- **Suite hygiene:** add a `conftest` that redirects all data/output dirs to `tmp_path` (as this audit did) and remove real-dir writes; add the missing OLAP/dataset-isolation/XSS/upload-limit tests; wire a minimal JS test runner.
- **Every change:** re-run `pytest` (expect 95→higher, 0 failed) and a production-style `uvicorn` smoke test before sign-off.

---

## 9. Stage 1 completion statement

The repository was examined systematically: the real stack is documented (§1), every feature is traced UI→SQL (§2), the application and its 95-test suite were actually run in a protected sandbox with real data verified untouched (§3), data correctness and the OLAP engine were diagnosed with reproduced evidence (§4.1), and the issue list, architecture decision, file-by-file sequence and verification plan are evidence-based (§4–§8). Confirmed bugs are separated from suspected ones throughout. No destructive or schema/data changes were made during diagnosis.

**Top 10 to fix first (by risk):** C2, C3, C1, C8, C4, C5, P4, F1, H5, H3.
