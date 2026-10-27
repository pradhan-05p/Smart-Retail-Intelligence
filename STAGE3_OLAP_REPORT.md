# Stage 3 report — OLAP engine and interactive 3D cube

Date: 2026-10-27 · Environment: Windows, 16 CPUs / 32 GB RAM, Python 3.10.8, DuckDB 1.5.6, FastAPI 0.110.0, pydantic 2.14.1, Node 22.19.0, Chrome (headless) on ANGLE / AMD Radeon integrated graphics (Direct3D 11).

## Summary

The OLAP subsystem was replaced, not repaired.

- **State.** The cube is one validated, immutable state (`src/olap/state.py`).
- **Operations.** The six operations are pure transitions of that state (`src/olap/operations.py`).
- **SQL.** Every number is computed in SQL over the selected dataset's DuckDB star schema:
  - `GROUP BY CUBE`, `ROLLUP` and `GROUPING SETS`;
  - conditional aggregation for the 2D table;
  - `GROUPING()` flags to identify totals;
  - exact decimals, and `COUNT(DISTINCT invoice_no)` at each cell's own grain.
- **Integrity checks.** Each view carries checks that recompute its totals by independent SQL paths. The UI reports "passed" only when every check passed.
- **Browser.** The cube is drawn with instanced Three.js meshes. Every visual role comes from one tested function.
- **Empty state.** Without a dataset, the cube reads "Upload a CSV to build the cube."

**Verification results**

| Suite | Result | Includes |
| :-- | :-- | :-- |
| pytest (full) | 206 passed, none skipped | 105 randomised operations checked against a `Decimal` oracle; 23 Node tests of the browser modules |
| Headless-browser cube test | 31/31 | 60 random operations through the real UI; no position drift; no GPU-resource growth |
| Dashboard smoke test | 36/36 | The 779k-row sample loaded through the UI |

The benchmark reference figures are reproduced exactly; see [Verification](#verification).

## Root causes (Phase A)

Defects 1–8 were reproduced against the old engine (`src/warehouse/duckdb_engine.py`) with a diagnostic script, before deletion. The data was a synthetic dataset plus two rows: one with no country, one with a real country named "Unknown". The remaining items were found by reading the old code.

| # | Symptom | Cause |
| :-- | :-- | :-- |
| 1 | Slice reported the unfiltered grand total: 40,282.39, while France alone is 4,173.05 | Totals ignored the slice filter. Selection and drill focus shared one `filters` object. |
| 2 | CUBE grand-total cell was 11,109.93 vs a base total of 40,282.39, yet `pence_match` was true | Totals were aggregated over the top-N members only. The integrity flag did not compare the CUBE cell with the base total. |
| 3 | Drilling into 2010 returned 0 non-empty cells | The drill moved the level to quarters but put `"2010"` into `filters.time`, so no quarter key matched |
| 4 | Pivot returned identical cells | `op_pivot` only set `axisOrder` and a focus marker |
| 5 | At month level with top-N 4, only the first four months appeared, summing to 7,177.35 | Time members were selected by `ORDER BY member LIMIT top_n`. Nothing represented the remaining members. |
| 6 | Slice at month level returned 0 cells | Slice members were year keys compared against month keys |
| 7 | The missing country merged with the real country "Unknown" | Members were keyed by `country_name`, which is "Unknown" for both geography key 0 and the real country |
| 8 | The Invoices KPI showed 2,163 instead of 902 | It displayed the line count |
| 9 | GPU resources grew with use | The old `app.js` cube used one mesh and material per cell, and edge materials and `ArrowHelper`s were never disposed |
| 10 | No correct animation was possible | Every response triggered a full scene rebuild, with no cell identity across updates |
| 11 | Totals overlapped the first member | Totals were placed at index 0 through the `'__ALL__'` key |
| 12 | Colours were washed out | The colour maximum included totals |
| 13 | The integrity badge could show success after a failed check | It ignored `pence_match` |
| 14 | State handling was fragile | Handlers were scattered, and the Esc handler was document-wide |
| 15 | The legacy pandas engine (`src/warehouse/olap_engine.py`) showed fabricated categories | It invented product categories from description keywords |

These are defects of the state model, member identity, totals and rendering. Fixing them in place would have meant rewriting every layer, so both engines and the old frontend module were removed.

## Design decisions

- **DuckDB stays the source of truth.** Each dataset version is an immutable, read-only file, so caching by `(dataset, version, SQL, parameters)` is safe. DuckDB supports `CUBE`, `GROUPING SETS` and `QUALIFY`. PostgreSQL was rejected: no server is available, and the Supabase export is unverified.
- **The state reducer runs in Python.** The client sends `{state, operation}`. The server validates the state, checks the operation against the current view, applies the transition and evaluates the new state. Undo/redo keeps canonical states in the client store. A JS reducer was rejected because it would duplicate the logic and weaken validation.
- **Visual roles are decided in the browser.** One function, `cellRole()` in `olap-core.js`, covered by Node tests. Focus changes return `result: null` when the result key is unchanged, so nothing is re-sent.
- **Selection and focus are separate.**
  - Selection (slice, dice) filters the numbers and the visuals.
  - Focus (a drilled member or a cell) changes only the visuals.
  - Rolling up or drilling an axis that carries the selection is refused with `422 selection_conflict`; the selection is never dropped silently.
- **The context cube stays unfiltered.** Selection totals come from an independent filtered SQL statement. They are compared with the cube rows and with the sum of the selected cells.
- **Top-N per axis.**
  - Default 12/8/8, maximum `OLAP_MAX_TOP_N` = 25, ranked by the active measure.
  - The remainder is an "Other" bucket computed in SQL.
  - Selected members and the children of a drilled member are always pinned (shown).
  - Time members are displayed chronologically.
- **Member identity.**
  - Member IDs are deterministic and collision-free.
  - Totals are identified only by `GROUPING()`, never by NULL.
  - The unknown country is its own member, `country=~null`.
- **Rendering.**
  - Three.js r128 is vendored (no CDN).
  - Instanced solid and glass meshes plus one instanced-edge shader keep draw calls at 3–7 at any cube size.
  - CUBE totals are thin slabs on the far walls, so they never hide base cells.

## Operations and SQL

| Operation | State change | SQL and evidence in the response |
| :-- | :-- | :-- |
| Roll-up | Level up, or collapse a drilled member | Cube at the new grain. `reconcile:<axis>` lists every parent next to the sum of its children. |
| Drill-down | Whole axis one level down, or one time member replaced by its children (mixed levels) with drill focus | Same reconciliation |
| Slice | Selection = one visible member | `selection:total` (independent filtered SQL) = cube rows = sum of the selected cells. Plane table under the filter. |
| Dice | Member sets on ≥ 2 axes | Filtered totals. The result table is verified against `dice:grouping_sets`. |
| Pivot | `axis_order` only | The CUBE statement is reused from the cache. Only the 2D-table SQL runs. |
| CUBE | `show_totals` | The CUBE statement always contains every grouping set, so toggling needs no new SQL |

`focus_cell`, `set_measure`, `set_top_n`, `set_view`, `filter_customers` and `reset` complete the operation set.

**2D table.** Computed by conditional aggregation:

1. The fact lines are reduced per invoice: `GROUP BY GROUPING SETS ((row, col, invoice), (col, invoice))`.
2. Each column is a `SUM(CASE WHEN col = k …)`.

Distinct invoice counts stay exact for cells, column totals and row totals. Before this change the statement used one `COUNT(DISTINCT CASE …)` per column. The new statement returns identical rows and is about 3× faster: 340 → 117 ms by default, and 1.1–1.4 s → 0.35–0.41 s at the maximum Top-N.

**Integrity checks per view**

- `grand_total.*`: base table = `ROLLUP` = `GROUPING SETS (())` = sum of the base cells, in exact decimals.
- `rollup.years`: the ROLLUP year rows add up to its grand total.
- `cube.subtotals`: every subtotal equals the sum of its cells.
- `table.pivot`: every 2D-table value equals the corresponding grouping-set row.
- `selection.*`: for slice and dice, the independent filtered SQL matches the cube.

The full contract is in [`docs/OLAP_API.md`](docs/OLAP_API.md).

## Rendering and state

**Roles** (`cellRole()`)

| Situation | Roles |
| :-- | :-- |
| No focus | Observed cells are LIT, missing combinations GHOST, totals TOTAL |
| Slice | The plane is LIT; the rest is CONTEXT, or HIDDEN when `hide_context` is set |
| Dice | Cells inside every member set are LIT |
| Drill focus | The drilled member's children are LIT; siblings are CONTEXT |
| Cell focus on a total | The cells the total adds up are LIT |

- Only LIT and TOTAL cells are interactive.
- An observed cell that nets to zero is drawn as a cell, never as a ghost.
- Ghost outlines are omitted when more than 2,500 missing cells are in scope.

**Layout and transitions**

- The layout is deterministic: a pivot permutes coordinates, and clearing a slice restores exact positions.
- Transitions follow planned paths and always end exactly on the target, also when interrupted.
- Colour uses a square-root scale normalised over the active cells.
- Labels are HTML overlays on the silhouette edges, decluttered.

**Render loop and store**

- Rendering happens on demand and pauses while the tab is hidden.
- The store tags requests with sequence numbers and aborts superseded ones. A stale response, or one for a previous dataset, can never overwrite newer state.

## Files

**New**
- `src/olap/`: `hierarchy`, `state`, `errors`, `operations`, `sql`, `engine`
- `src/app/schemas/olap_schemas.py`: the response models
- `src/app/static/olap/`:
  - `olap-core.js`: roles, layout, transitions, picking, formatting
  - `olap-store.js`: state, history, stale-response guard
  - `olap-scene.js`: instanced renderer
  - `olap-ui.js`: panels and controls
- `src/app/static/vendor/three-r128/`: `three.min.js`, `OrbitControls.js`, `LICENSE`
- `docs/OLAP_API.md`
- Tests:
  - `tests/olap_fixtures.py`
  - `test_olap_state.py`, `test_olap_engine.py`, `test_olap_stress.py`, `test_olap_frontend.py`, `test_benchmark_defects.py`
  - `tests/js/` (`fixtures.cjs`, `olap_core.test.cjs`, `olap_store.test.cjs`, `contract_check.cjs`)
  - `tests/ui_cube.py`

**Rewritten / modified**
- `src/app/routers/olap.py`: `meta`, `query`, `operate`, `customers`, `kpis`
- `src/app/main.py`: GZip; `validation_error` code on request-validation errors
- `src/config.py`: `OLAP_MAX_TOP_N`, `OLAP_MAX_CELLS`, `OLAP_EXPOSE_SQL`, `OLAP_CACHE_ROWS`
- `src/app/static/app.js`: the old cube module removed (1,172 lines)
- `index.html`, `styles.css`: the OLAP pane
- `tests/conftest.py`, `tests/test_ingestion_registry.py`
- `readme.md`, `CODEBASE_GUIDE.md`, `STAGES.md`, `.env.example`, `package.json` (`test:js`)

**Deleted**
- `src/warehouse/duckdb_engine.py`, `src/warehouse/olap_engine.py`
- `tests/test_duckdb_olap_invariants.py`, `test_olap_v2_acceptance.py`, `test_phase9_10_olap.py`. The five Stage 1 defect checks moved unchanged to `test_benchmark_defects.py`.
- The `/api/olap/filters` endpoint and the legacy `/api/olap/cube-config`, `/3d-cube` and `/analytics` endpoints.

## Verification

| Suite | Result | What it checks |
| :-- | :-- | :-- |
| `pytest` (full) | 206 passed, 0 skipped, 169 s | Everything below plus the Stage 1/2 suites |
| `test_olap_state.py` | 32 passed | Transitions, inverses (roll-up ↔ drill-down, slice → clear, pivot twice), validation, canonical form, member-ID collisions |
| `test_olap_engine.py` | 32 passed | See below |
| `test_olap_stress.py` | 3 passed | 60 + 25 + 20 random operations. After every step: all integrity checks pass, grand and selection totals equal the oracle, and the roll-up/drill reconciliation passes. Every 10th step: all base cells are checked against the oracle and re-evaluated with cold caches, with identical results. At the end, the first state replays identically. |
| `test_olap_frontend.py` | 2 passed | The 23 Node tests, and real API responses fed through the browser core |
| `tests/ui_cube.py` (headless Chrome) | 31/31 | Six operations through the controls, tooltip values, focus/Esc, undo/redo, dataset switch, 60-step stress run, no drift after reset, constant GPU resources, render loop stops when hidden, no console errors |
| `tests/ui_smoke.py` (headless Chrome) | 36/36 | Dashboard regression, including the bundled sample loaded through the UI in 45 s |

`test_olap_engine.py` checks every cube number against `Decimal` arithmetic over the fixture rows, at every time level. It covers:

- `GROUPING()` totals, missing vs zero, exact precision and distinct invoices;
- SQL reconciliation, slice/dice against filtered SQL, pivot identity;
- the customer filter, Other buckets and the size limit;
- a dataset without geography, dataset isolation, and explicit errors with no leaks;
- bound SQL parameters and the benchmark.

**Fixture coverage**

- zero-prefixed and alphanumeric stock codes, and a product without a description;
- sub-penny prices, cancellations and a combination that nets to exactly zero;
- a missing country next to a real country named "Unknown";
- an invoice spanning two years;
- a dataset with no geography, and a wide 40×24 dataset.

**Additional checks during development**

- **Mutation checks.** Four deliberate engine defects were injected one at a time; each made 10–15 tests fail:
  - invoices counted without `DISTINCT`;
  - the Other bucket dropped;
  - decimals rounded to pence in responses;
  - the unknown-country member relabelled as a total.
- **Many-seed stress.** 36 seeds × 80 operations passed.
- **Lint.** `pyflakes` is clean; it was installed temporarily and removed. All JS files pass `node --check`.

**Benchmark reference figures** (bundled Online Retail II, 779,425 lines), recomputed through the API (`/olap/query`, `/olap/operate`):

| Figure | Reference | Recomputed | |
| :-- | --: | --: | :-- |
| Grand total | 17,374,804.27 | 17,374,804.27 (exact: 17,374,804.268000) | ✓ |
| Invoices | 36,969 | 36,969 | ✓ |
| 2009 / 2010 / 2011 | 683,504.01 / 8,374,496.09 / 8,316,804.16 | same | ✓ |
| Nov 2011 slice | 1,156,205.61, 21 countries | 1,156,205.61; 21 countries (direct SQL), no unknown-country lines | ✓ |
| Q4 2010 | 2,769,995 | 2,769,994.76 | ✓ (reference is rounded) |

No differences were found.

## Performance

**API on the benchmark.** In-process `TestClient`, caches cleared before each cold run:

| Request | Time |
| :-- | --: |
| Initial view (243 cells), cold / cached | 0.62 s / 19 ms |
| Roll-up / slice / drill-down, cold | 0.33 / 0.33 / 0.48 s |
| CUBE totals toggle | 34 ms |
| Maximum Top-N (16,900 cells, 4.2 MB JSON), cold | 1.2 s |
| Pivot of the maximum view (new 2D-table SQL) | 0.56 s server-side |

The cold initial view is mostly SQL:

| Statement | Time |
| :-- | --: |
| `cube` | 198 ms |
| `members:product` | 143 ms |
| `table:pivot` | 105 ms |
| Each of the rest | ≤ 46 ms |

**Browser, fixture cube** (100 observed cells, `ui_cube.py`), 600 animated frames in the stress run:

- Frame interval: p50 16.7 ms, p95 17.1 ms, max 18.5 ms.
- CPU work per frame: p50 0.8 ms, p95 1.3 ms.
- Before vs after the run: geometries 4 → 4, textures 0, programs 5, and no position drift.

**Browser, benchmark at maximum Top-N** (about 17–19k instances; measured during development with the same renderer):

- Per-frame CPU work: p50 8–14 ms. Draw calls: 3–7.
- Each update causes one main-thread long task of about 0.35–0.4 s:

| Part | Time |
| :-- | --: |
| JSON parse | about 55 ms |
| Scene update | 35–100 ms |
| Panels | 5–11 ms |
| The rest (not profiled further; likely GC and layout) | remainder |

## Limitations and what was not verified

- **Browsers and devices.** Rendering was verified only in headless Chrome on one Windows machine with integrated AMD graphics. Not tested:
  - other GPUs, Firefox and Safari;
  - touch input;
  - screen readers.

  Keyboard use (Esc, focusable viewport) is covered. WCAG conformance would need manual testing with assistive technology.
- **Security and load.** There is no authentication, and the API is intended for local single-user use. Concurrent load was not tested.
- **Hierarchies.** Only the time axis has intermediate levels. Geography is All → Country; products are All → Product.
- **Reachable members.** Slice, dice and drill targets are limited to visible members (Top-N ≤ 25 per axis). The visible grid is capped at `OLAP_MAX_CELLS` = 20,000.
- **Responsiveness.** At the maximum Top-N an update blocks the main thread for about 0.35–0.4 s, and takes 0.2–1.2 s on the server.
- **Ghost outlines.** Not drawn when more than 2,500 missing cells are in scope.
- **History.** Undo/redo lives in the browser and is lost on reload.
- **External resources.** The stylesheet still imports the Inter font from Google Fonts, and no Content-Security-Policy is set.
- **Caching.** The statement and view caches rely on published dataset versions being immutable, which Stage 2 enforces. Reloading a dataset creates a new version.
