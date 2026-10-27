# OLAP API — contract version 1

The cube API evaluates a **canonical state** against the selected dataset's DuckDB star schema. Operations are pure transitions on that state. Every number in a response comes from SQL over that dataset.

- Models: `src/olap/state.py` (state), `src/olap/operations.py` (operations), `src/app/schemas/olap_schemas.py` (responses).
- The test suite validates real responses against the response models, so this document and the implementation cannot drift apart silently.
- Interactive schema: `/docs`.

## Conventions

- **Dataset**: every request names its dataset: `dataset_id` as a query parameter, or `state.dataset_id` in a request body. Nothing falls back to a default dataset.
- **Decimals**: `revenue` and `quantity` are exact decimal **strings**, at the warehouse scale for revenue (6 decimal places). They are never floats. Format them for display without converting through floating point.
- **Missing vs zero**:
  - A combination with no fact lines is *missing*: `observed: false`, measures `null`, `lines: 0`.
  - An observed combination whose lines net to zero has `observed: true` and `revenue: "0.000000"`.
- **Invoices**: `invoices` is `COUNT(DISTINCT invoice_no)` evaluated at each cell's own grain. It is not additive: a subtotal is not the sum of its cells.
- **Member IDs** are deterministic and collision-free:
  - Real member: `<level>=<key>`. Inside keys, `% | = ~` and control characters are percent-escaped.
  - Unknown country: `country=~null`. This is the genuine NULL member, distinct from a real country named "Unknown".
  - Top-N remainder: `~other`.
  - All: `~all`.
  - Examples: `year=2010`, `quarter=2010-Q1`, `month=2010-01`, `day=2010-01-15`, `country=France`, `product=85123A`, `product=A%7CB`.
- **Cell IDs**: `time:<member id>|geo:<member id>|product:<member id>`. The order is fixed and independent of the pivot. Totals contain `~all` and never collide with member cells.
- **Errors**: `{"detail": str, "code": str, "hint"?: str}`.
  - Request validation errors keep FastAPI's list form and add `"code": "validation_error"`.
  - No stack traces, paths or SQL appear in errors.
  - An unexpected failure is a `500 internal_error`, never a partial or fabricated success.

| Status | `code` | When |
| :-- | :-- | :-- |
| 400 | `dataset_not_selected`, `invalid_dataset_id` | No or malformed dataset ID |
| 404 | `dataset_not_found` | Unknown dataset |
| 409 | `dataset_not_ready` | Uploaded but not loaded, or still loading |
| 422 | `validation_error` | Malformed state or operation (unknown fields, bad member keys, Top-N out of range) |
| 422 | `unknown_member` | The state references a member the dataset does not contain |
| 422 | `member_not_visible` | An operation names a member or cell that is not in the current view |
| 422 | `invalid_operation` | Not applicable, e.g. drilling below Day or rolling All up |
| 422 | `selection_conflict` | Changing the hierarchy of an axis that carries the active slice or dice |
| 422 | `capability_unavailable` | The dataset lacks the dimension, e.g. no country column |
| 422 | `cube_too_large` | Visible grid above `OLAP_MAX_CELLS` |

## State (`OlapState`, schema version 1)

```jsonc
{
  "schema_version": 1,
  "dataset_id": "ds_0123456789ab",
  "levels": {"time": "year", "geo": "country", "product": "product"},  // time: all|year|quarter|month|day
  "expanded": {"time": ["2010", "2010-Q2"], "geo": [], "product": []},   // member drill-down (mixed levels)
  "customers": ["12346", null],              // customer filter; null = Unknown customer
  "selection": null,                          // or {"kind":"slice","axis":"geo","member":{"level":"country","key":"France"}}
                                              // or {"kind":"dice","time":[...],"geo":[...],"product":[...]}  (>= 2 axes)
  "focus": null,                              // or {"kind":"drill","axis":"time","member":{...}}
                                              // or {"kind":"cell","cell":{"time":"year=2010","geo":"~all","product":"~all"}}
  "axis_order": ["time", "geo", "product"],   // drawn on X, Y, Z; the 2D table uses the first two
  "measure": "revenue",                       // revenue | quantity | invoices
  "show_totals": false,                       // include CUBE subtotal / grand-total cells
  "top_n": {"time": 12, "geo": 8, "product": 8},  // 1..OLAP_MAX_TOP_N per axis
  "height_mode": "uniform",                   // uniform | linear | sqrt | log  (cell size by value)
  "hide_context": false
}
```

**Validation and canonical form**

- Unknown fields are rejected.
- Keys must match their level. For example, `2010-Q5` and `2010-02-30` are rejected.
- An expanded member's ancestors must also be expanded.
- Slice and dice members must be shown at the current levels.
- The customer filter, expansions and dice members are kept in a canonical order, so equal states have equal `query_key`s. Focus and view options are not part of the key.

**Visible members**

- Candidates are members observed under the customer filter, ranked by the measure (ties by key).
- Pinned members are always visible: selected members, and the children of expanded members.
- The rest of the top N fill the remaining slots.
- Everything else is aggregated into `~other`, computed in SQL. Distinct invoices of `Other` are counted over its own lines.
- Time members are shown chronologically. Geography and products are shown in rank order.

## Endpoints

### `GET /api/olap/meta?dataset_id=`
Returns `{dataset, capabilities, initial_state, limits}`.

**`capabilities`** describes the dataset:

- `time.levels`: member counts per level.
- `time.date_from` and `time.date_to`.
- `geo.available`, plus `geo.reason` when it isn't. Geography is unavailable when no country was mapped or every country is missing.
- `customer.available` and `customer.reason`.
- `product.descriptions`.
- `cancellations`.

**`initial_state`** is data-driven:

- Time starts at the coarsest level with at least 2 members.
- Geography is collapsed to All when it is unavailable.
- `top_n` is 12/8/8.

### `POST /api/olap/query`
Body: `{"state": OlapState}`. Returns `{state, result_key, result: View}`.

### `POST /api/olap/operate`
Body: `{"state": OlapState, "operation": Operation, "known_result_key"?: str}`.

**Steps**

1. Evaluate the current state; this is cached.
2. Check the operation against that view.
3. Apply the pure transition.
4. Evaluate the new state.

**Response**: `{state, result_key, result | null, operation, elapsed_ms}`.

- `result` is `null` when `result_key == known_result_key`, so focus and view changes resend nothing.
- `operation` contains:
  - `op`, `summary` and `query_changed`.
  - `before` and `after`: grand totals.
  - `reconciliation`: for roll-up and drill-down, each parent next to the sum of its children. Both are computed in SQL.
  - `sql`: the reconciliation SQL.

| `op` | Parameters | Effect |
| :-- | :-- | :-- |
| `rollup` | `axis`, `member?` | One level up. Expansions collapse deepest-first. With `member`, collapses that expanded member, or the parent of a child. Focus is cleared. |
| `drilldown` | `axis`, `member?` | Without `member`, the whole axis goes one level down; drilling All goes to the first level. With a time `member`, that member is replaced by its children and becomes the drill focus. |
| `slice` | `axis`, `member` | Filters the result to one visible member. The cube keeps the other layers as context. |
| `dice` | `time?`, `geo?`, `product?` (member lists) | Member sets on ≥ 2 axes. |
| `clear_selection` | — | Removes the slice or dice. Restores the previous state exactly. |
| `pivot` | `swap: [a, b]` or `rotate: forward\|backward` | Changes `axis_order` only. |
| `cube` | `show_totals` | Shows or hides CUBE totals. |
| `focus_cell` / `clear_focus` | `cell` (coords) / — | Visual focus. A total focuses the cells it adds up. |
| `set_measure`, `set_top_n`, `set_view`, `filter_customers`, `reset` | see `operations.py` | Settings and filters. `reset` returns the initial state. |

### `GET /api/olap/customers?dataset_id=&q=&limit=`
Customers matching `q` (case-insensitive substring), ordered by revenue. Used by the customer filter.

### `GET /api/olap/kpis?dataset_id=`
`{dataset_id, version, lines, invoices, quantity, revenue}`, straight from `fact_sales`.

## View (`result`)

| Field | Content |
| :-- | :-- |
| `contract_version`, `dataset`, `query_key`, `measure` | Identity of the result |
| `axes.<axis>` | See below |
| `cells[]` | See below |
| `grid` | `grouped_axes`, `shape` (positions per axis incl. Other), `base_cells`, `observed`, `missing`, `total_cells`, `totals_included` |
| `totals` | The `()` grouping set under the customer filter: revenue, quantity, invoices, lines |
| `value_range` | min/max of the measure for base, Other and subtotal cells |
| `table` | See below |
| `selection` | For slice or dice: `label`, `members` (IDs), `totals` (independent filtered SQL), `cube_totals`, `cells_sum` |
| `integrity` | `{passed, checks[], scope}`. `passed` is true only if every check passed. |
| `notes[]` | Data facts: Other buckets, customer filter, cancellations, missing dimensions |
| `sql[]` | Per statement: `purpose`, `sql` (null when `OLAP_EXPOSE_SQL=false`), `params` (truncated), `fingerprint`, `elapsed_ms`, `rows`, `cached` |
| `elapsed_ms`, `served_from_cache` | Assembly time; whether the whole view came from the cache |

**`axes.<axis>`**

- `title`, `base_level`, `levels` (levels present), `collapsed`.
- `top_n`, `member_count`, `visible_count`, `other_count`, `pinned_count`.
- `members[]`, in display order:
  - `id`, `kind` (`member` / `other` / `all`), `level`, `key`, `label`, `index`.
  - `rank`, `pinned`, `observed`.
  - `ancestors[]`, `parent_id`, `can_drill`, `unknown`.
  - `description`: the product description exactly as loaded, or null.
  - `count`: Other only.
- `total`: the position of the All slab when `show_totals` is on.

**`cells[]`**

- `id`, `kind` (`base` / `subtotal` / `grand_total`), `coords` (member ID per axis), `observed`.
- `revenue`, `quantity`, `invoices`, `lines`.
- The base grid is complete: every combination of visible members, Other included, is present, observed or not.
- Total cells are included when `show_totals` is on.
- Totals are identified by SQL `GROUPING()` flags, never by NULL values.

**`table`** is the 2D table, computed with conditional aggregation:

- The fact lines are first reduced to one row per invoice in each table cell, and per invoice in each column for the column-total row: `GROUP BY GROUPING SETS ((row, col, invoice), (col, invoice))`.
- Each column is then `SUM(CASE WHEN col = k …)`.
- An invoice is counted once per cell, once per column total, and once per row total (`COUNT(DISTINCT invoice_no)`), even when it spans several rows or columns.

- `kind`: `pivot` (first two axes of `axis_order`), `slice` (the plane) or `dice`.
- `rows`, `cols`, `values`, `row_totals`, `col_totals`, `grand_total`.
- `verification`: every value compared with the CUBE (or dice GROUPING SETS) rows.

### Integrity checks

| `id` | Compares |
| :-- | :-- |
| `grand_total.revenue`, `grand_total.quantity`, `grand_total.lines` | Base fact table, `GROUP BY ROLLUP (year)` grand total, `GROUPING SETS (())` row, and the sum of the displayed base cells. Exact decimals. |
| `grand_total.invoices` | Base table, ROLLUP and grouping sets. The sum of cell counts is shown for information only, because distinct counts are not additive. |
| `rollup.years` | The ROLLUP year rows add up to its grand total. |
| `cube.subtotals` | Every subtotal and grand-total cell equals the sum of its base cells. Grand totals come from `()`, never from adding overlapping subtotals. |
| `table.pivot` | Every 2D-table value equals the grouping-set rows. |
| `selection.*` | For slice or dice: independent filtered SQL = cube result = sum of the selected cells. Invoices are compared between SQL results only. |

## SQL produced per view

All statements use named parameters (`$name`). Identifiers and SQL fragments come from allowlists (`src/olap/hierarchy.py`, `src/olap/sql.py`).

| `purpose` | Statement |
| :-- | :-- |
| `validate:<axis>` | Existence of referenced members (unscoped), only when the state references members |
| `members:<axis>` | Ranking with `ROW_NUMBER() OVER (ORDER BY measure DESC, key)` and `QUALIFY rank <= $top_n OR pinned` |
| `cube` | Members mapped to integer buckets on the dimension tables (`list_position`), fact table grouped with `GROUP BY CUBE (time, geo, product)` and `GROUPING()` flags |
| `table:<kind>` | Conditional-aggregation pivot: a per-invoice reduction with `GROUPING SETS ((r, c, invoice), (c, invoice))`, then `SUM(CASE …)` per column |
| `dice:grouping_sets` | `GROUP BY GROUPING SETS ((r,c),(r),(c),())` under the dice filter (verification source) |
| `selection:total` | Totals of the fact table under the slice or dice filter |
| `integrity:base_table`, `integrity:rollup` | Independent grand totals |
| `reconcile:<axis>` | `/operate` only: parents vs. the sum of children for roll-up and drill-down |
