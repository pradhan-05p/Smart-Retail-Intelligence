# Smart Retail Intelligence Engine — Architectural Decision Log & Agentic AI Protocol

**Document Version:** 2.0.0  
**Project:** Smart Retail Intelligence Engine  
**File:** `DECISION.md`  
**Purpose:** Central repository for Architectural Decision Records (ADRs), Agentic AI change logs, architectural guardrails, and rationale tracking.  
**Audience:** Autonomous AI coding agents (Antigravity, Gemini, Claude, Copilot) and human engineering leads.  

---

## 1. Agentic AI Operational Protocol

Any autonomous or pair-programming AI agent working on this codebase **MUST** adhere to this protocol before proposing, modifying, or refactoring code.

### 1.1 Non-Negotiable Architectural Guardrails

1. **Data Immutability Guarantee:**
   - Files in `data/raw/` are strictly **read-only**. Never mutate, overwrite, or delete raw transaction uploads.
   - All transformations, cleaned outputs, and basket preparations must be written to `data/processed/` or `outputs/`.
2. **Penny-Accurate Financial Invariant:**
   - Money metrics must never suffer floating-point drift.
   - Base table aggregation, hierarchical `ROLLUP`, and power-set `CUBE` grand totals must reconcile to the exact integer penny:
     $$\text{pence} = \lfloor \text{Revenue} \times 100 + 0.5 \rfloor$$
     $$\text{Base Total} == \text{Rollup Total} == \text{Cube Total}$$
3. **Zero Lookahead Leakage in ML:**
   - In predictive models ([`src/analytics/repeat_purchase_ml.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/repeat_purchase_ml.py)), features must be extracted strictly from an **Observation Window** prior to the target **Prediction Window**.
   - Feature transformers (`StandardScaler`, etc.) must be fitted **only** on the training split.
4. **Non-Destructive Outlier Profiling:**
   - In retail, high-volume orders (e.g., wholesale purchases of 10,000 units) represent authentic commercial revenue.
   - Outliers must be profiled and flagged via IQR fences ($Q_1 - 1.5\text{IQR}, Q_3 + 1.5\text{IQR}$) in audit logs, **never silently discarded**.
5. **Semantic Customer Segmentation Guardrails:**
   - In RFM clustering ([`src/analytics/rfm_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py)), dormant accounts ($\text{Recency} > 180\text{ days}$) must be remapped to `"At Risk"` or `"Hibernating"`, even if their historic monetary spend is exceptionally high.
6. **Strict Threshold Adherence in Apriori:**
   - Association rule mining ([`src/analytics/market_basket.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py)) must strictly respect user-specified Minimum Support and Minimum Confidence thresholds without adaptive fallback lowering.
7. **WebGL GPU Resource Cleanup:**
   - In Three.js components ([`src/app/static/app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js)), previous geometries, materials, line segments, and canvas textures must be explicitly `.dispose()`d on every re-render.
   - Animation loops (`requestAnimationFrame`) must be paused (`cancelAnimationFrame`) when navigating away from the 3D OLAP tab.
8. **Zero-Build Frontend Architecture:**
   - The user interface is served directly by FastAPI static files ([`src/app/static/`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/)). Do not introduce external Node.js/npm build steps (Vite, Webpack, React-scripts) unless explicitly approved by the user.

---

## 2. Decision Log Template for AI Agents

Whenever an AI agent introduces a new architectural pattern, refactors an engine, or modifies core business logic, it must append an entry to **Section 3** using this format:

```markdown
### ADR-XXX: [Descriptive Decision Title]
- **Date:** [YYYY-MM-DD]
- **Author / Agent:** [e.g., Antigravity AI / Gemini 3.8 Flash]
- **Status:** [Proposed | Accepted | Superseded | Deprecated]
- **Context & Problem Statement:** [What problem prompted this architectural change?]
- **Decision Taken:** [What specific change was implemented?]
- **Technical Rationale:** [Why was this approach chosen over alternatives?]
- **Affected Components & Files:**
  - [`path/to/file.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/path/to/file.py)
- **Validation & Test Evidence:** [Which unit/integration tests prove this works?]
- **Consequences & Trade-offs:** [Positive outcomes and any potential side effects]
```

---

## 3. Architectural Decision Records (ADRs)

### ADR-001: Line-Item Grain Kimball Star Schema
- **Date:** 2026-10-20
- **Author / Agent:** Core Data Architecture Team
- **Status:** **Accepted**
- **Context & Problem Statement:** Retail transaction files combine customer details, product descriptions, geographic regions, and financial quantities into single de-normalized rows. An analytical model was required to support slice-and-dice queries across millions of transactions without data redundancy or anomalies.
- **Decision Taken:** Implemented a dimensional star schema centered on [`fact_sales`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L278-L296) surrounded by 4 dimension tables: [`dim_date`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L229-L236), [`dim_product`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L254-L274), [`dim_customer`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L247-L250), and [`dim_geography`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L240-L244).
- **Technical Rationale:** The line-item grain enables arbitrary multi-dimensional aggregations while synthetic surrogate integer keys optimize index scans and foreign key joins.
- **Affected Components:**
  - [`migrations/001_star_schema.sql`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/migrations/001_star_schema.sql)
  - [`src/warehouse/etl_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/etl_engine.py)
  - [`src/warehouse/duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)
- **Validation & Test Evidence:** Verified in `tests/test_warehouse_etl.py` (14/14 tests passing). Zero orphan foreign keys.

---

### ADR-002: Dual-Warehouse Strategy (DuckDB + PostgreSQL / Supabase)
- **Date:** 2026-10-21
- **Author / Agent:** Senior Data Systems Engineer
- **Status:** **Accepted**
- **Context & Problem Statement:** Requiring an active, paid cloud PostgreSQL / Supabase instance caused environment friction during local evaluation, testing, and offline demonstrations. Furthermore, Pandas-based grouping was too slow for 1M+ rows.
- **Decision Taken:** Adopted a dual-engine warehouse architecture:
  1. Primary In-Process OLAP Engine: Embedded columnar DuckDB storing isolated database files per dataset (`data/warehouse/warehouse_{dataset_id}.duckdb`).
  2. Enterprise Cloud Warehouse: Supabase / PostgreSQL star schema with automated health checking and graceful fallback.
- **Technical Rationale:** DuckDB provides vectorized SIMD query execution with native ANSI SQL `GROUP BY CUBE` / `ROLLUP` support, executing queries in sub-50ms without external server dependencies.
- **Affected Components:**
  - [`src/warehouse/duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)
  - [`src/app/routers/olap.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/olap.py)
- **Validation & Test Evidence:** Sub-50ms execution verified on 779k+ rows in `tests/test_olap_engine.py`.

---

### ADR-003: Pure ANSI SQL OLAP Execution with `GROUPING()` Flags
- **Date:** 2026-10-22
- **Author / Agent:** Data Warehouse Architect
- **Status:** **Accepted**
- **Context & Problem Statement:** Slicing, dicing, and cube operations previously relied on Pandas `pivot_table` or iterative `groupby` operations, which were slow and failed to distinguish between real database nulls and rollup aggregate slabs.
- **Decision Taken:** Replaced all in-memory grouping loops with pure ANSI SQL queries compiled dynamically by [`DuckDBOlapEngine.query()`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L430-L794) using `GROUP BY CUBE (...)` and `GROUPING(col)` flags.
- **Technical Rationale:** `GROUPING(col)` returns `1` for rows generated by subtotal/grand total rollups and `0` for base cells, enabling unambiguous mapping in the 3D voxel visualizer.
- **Affected Components:**
  - [`src/warehouse/duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py)
- **Validation & Test Evidence:** Validated in `tests/test_olap_engine.py`. Correct identification of base vs. total cells.

---

### ADR-004: Multi-Level Financial Invariant & Penny Reconciliation
- **Date:** 2026-10-22
- **Author / Agent:** Financial Systems Evaluator
- **Status:** **Accepted**
- **Context & Problem Statement:** Floating-point rounding discrepancies between individual line-item revenues and aggregated cube subtotals could undermine user trust in analytical reports.
- **Decision Taken:** Enforced a three-way reconciliation invariant across base table `SUM(total_revenue)`, hierarchical `ROLLUP(year)`, and ANSI CUBE `GROUPING SETS (())`. Every query converts totals to integer pence ($\text{round}(\text{total} \times 100)$) and emits `totals.integrity_check.pence_match: true`.
- **Technical Rationale:** Prevents IEEE-754 floating-point drift and guarantees audit-level financial fidelity.
- **Affected Components:**
  - [`src/warehouse/duckdb_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/duckdb_engine.py#L702-L731)
  - [`src/app/static/app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js)
- **Validation & Test Evidence:** Exact penny match (£17,374,804.27) verified across all 779,425 rows.

---

### ADR-005: Non-Destructive IQR Outlier Profiling
- **Date:** 2026-10-23
- **Author / Agent:** Principal Data Engineer
- **Status:** **Accepted**
- **Context & Problem Statement:** Standard cleaning tutorials discard records beyond $1.5\times\text{IQR}$. In retail, large orders (e.g., 10,000 units of cake stands) are legitimate commercial transactions. Silently deleting them would artificially depress revenue figures by millions of pounds.
- **Decision Taken:** Implemented non-destructive IQR profiling in [`PreprocessingPipeline`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/pipeline.py#L320-L360). Quantities and prices beyond fences are counted, logged, and profiled in audit reports, but **retained in cleaned datasets**.
- **Technical Rationale:** Preserves full commercial revenue while providing data hygiene transparency via the Data Quality Audit dashboard.
- **Affected Components:**
  - [`src/preprocessing/pipeline.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/pipeline.py)
  - [`src/preprocessing/universal_cleaner.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/preprocessing/universal_cleaner.py)
- **Validation & Test Evidence:** Tested in `tests/test_preprocessing.py`. Zero authentic transactions dropped.

---

### ADR-006: Log-Transformed K-Means with Recency Guardrails
- **Date:** 2026-10-23
- **Author / Agent:** Lead ML Engineer
- **Status:** **Accepted**
- **Context & Problem Statement:** Customer monetary spend exhibits extreme right-skew. Furthermore, unconstrained clustering allowed lapsed wholesale buyers who had not ordered in over 300 days to be labeled "Champions" due to historic spend volume.
- **Decision Taken:**
  1. Applied $\log(x + 1)$ transformation and `StandardScaler` to RFM features.
  2. Fitted $K$-Means with $k=4$ and fixed seed (`random_state=42`).
  3. Enforced a deterministic **Recency Guardrail**: Any account with Recency $> 180\text{ days}$ is strictly assigned to `"At Risk"` or `"Hibernating"`.
- **Technical Rationale:** Prevents misleading CRM actions where marketing teams offer loyalty VIP perks to churned accounts.
- **Affected Components:**
  - [`src/analytics/rfm_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py)
- **Validation & Test Evidence:** Verified in `tests/test_customer_ml.py` (5/5 tests passing).

---

### ADR-007: Zero-Leakage Temporal Windowing for Repeat-Purchase ML
- **Date:** 2026-10-24
- **Author / Agent:** Academic DMDW Evaluator
- **Status:** **Accepted**
- **Context & Problem Statement:** Predicting customer repeat purchases without temporal partitioning causes severe data leakage, as transactions from the future influence feature calculations.
- **Decision Taken:** Partitioned longitudinal customer logs into an **Observation Window** (for feature aggregation) followed by an isolated 30-day **Prediction Window** (for target label $Y \in \{0, 1\}$). Fitted scalers strictly on the training set.
- **Technical Rationale:** Guarantees strict academic rigor and realistic out-of-sample model evaluation.
- **Affected Components:**
  - [`src/analytics/repeat_purchase_ml.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/repeat_purchase_ml.py)
- **Validation & Test Evidence:** Verified in `tests/test_customer_ml.py`. Zero feature leakage confirmed.

---

### ADR-008: WebGL Resource Lifecycle & Animation Deactivation
- **Date:** 2026-10-25
- **Author / Agent:** Senior Frontend Engineer
- **Status:** **Accepted**
- **Context & Problem Statement:** Three.js scenes accumulated orphaned geometries and textures in GPU VRAM during cube re-renders. Additionally, `requestAnimationFrame` ran continuously in the background when users visited other tabs, consuming client CPU/GPU resources.
- **Decision Taken:**
  1. Implemented full recursive deallocation on meshes, materials, line bounding boxes, and canvas textures on every re-render:
     ```javascript
     mesh.geometry.dispose();
     mesh.material.dispose();
     ```
  2. Implemented `stopOlapAnimation()` and `startOlapAnimation()` hooks that halt the WebGL render loop when Tab 6 is inactive.
- **Technical Rationale:** Prevents client-side browser crashes and memory leaks during prolonged sessions.
- **Affected Components:**
  - [`src/app/static/app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js)
- **Validation & Test Evidence:** Verified in browser Developer Tools memory profiler. Zero GPU memory accumulation.

---

### ADR-009: Strict Threshold Adherence in Apriori Mining
- **Date:** 2026-10-25
- **Author / Agent:** Data Mining Specialist
- **Status:** **Accepted**
- **Context & Problem Statement:** Some implementations silently lower minimum support thresholds when no rules are discovered, surprising business users with unrequested low-confidence associations.
- **Decision Taken:** Configured [`MarketBasketEngine`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py) to preserve user-specified thresholds strictly (`allow_adaptive_fallback=False`). If no rules meet the criteria, the engine returns an empty rule set with a clear explanation.
- **Technical Rationale:** Maintains analytical integrity and adheres to user intent.
- **Affected Components:**
  - [`src/analytics/market_basket.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/market_basket.py)
- **Validation & Test Evidence:** Verified in `tests/test_market_basket.py`. User thresholds strictly enforced.

---

### ADR-010: Zero-Build Self-Contained Web Application Architecture
- **Date:** 2026-10-26
- **Author / Agent:** Full-Stack Systems Architect
- **Status:** **Accepted**
- **Context & Problem Statement:** Heavy modern frontend frameworks (Next.js, React) require extensive Node.js/npm build pipelines, node_modules dependencies, and dual-server deployment setups.
- **Decision Taken:** Implemented a self-contained web architecture utilizing Vanilla HTML5, Vanilla CSS3 (Custom Emerald Design System), and modern ES6+ JavaScript served directly by FastAPI's `StaticFiles`.
- **Technical Rationale:** Delivers instant startup, zero Node.js build dependencies, single-process hosting, and complete cross-platform portability.
- **Affected Components:**
  - [`src/app/main.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/main.py)
  - [`src/app/static/index.html`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/index.html)
  - [`src/app/static/styles.css`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/styles.css)
  - [`src/app/static/app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js)
- **Validation & Test Evidence:** Successfully served at `http://127.0.0.1:8000/` with 0 external build tools.

---

## 4. Defect Resolutions & Historical Stabilization Log

| Defect ID | Severity | Problem Description | Resolution Implemented | Fixed In Files |
| :--- | :--- | :--- | :--- | :--- |
| **D1** | **High** | 3D Cube HTTP 422 error on startup due to empty query strings (`date_from=&date_to=`) rejected by Pydantic. | Implemented `parse_query_date()` helper converting empty strings to `None`. | [`src/app/routers/olap.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/olap.py) |
| **D2** | **Medium** | Missing `quarter` and `year` attributes in `OLAPEngine._prepare_dataframe()`. | Extracted `dt.quarter` and `dt.year` into DataFrame. | [`src/warehouse/olap_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/olap_engine.py) |
| **D3** | **Medium** | Emissive intensity calculations produced `NaN`/`Infinity` on empty slices. | Applied `np.nan_to_num()` and strictly clamped emissive values to $[0.0, 1.0]$. | [`src/warehouse/olap_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/olap_engine.py) |
| **D4** | **Medium** | OLAP `pivot` branch returned a static mock string instead of computing real data. | Implemented genuine 2D cross-tabulation matrix calculation with margins. | [`src/warehouse/olap_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/warehouse/olap_engine.py) |
| **D5** | **High** | WebGL memory leak and continuous background animation loop when switching tabs. | Implemented recursive resource `.dispose()` and tab inactivity pause. | [`src/app/static/app.js`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/app.js) |
| **D6** | **High** | Churned wholesale accounts misclassified as "Champions" in RFM segmentation. | Added deterministic recency guardrail ($>180$ days $\rightarrow$ "At Risk"). | [`src/analytics/rfm_engine.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/analytics/rfm_engine.py) |
| **D7** | **Medium** | Absence of interactive UI for Data Quality & Preprocessing audit metrics. | Created Tab 2 (Audit Pane) and `GET /api/preprocessing/audit` endpoint. | [`src/app/routers/preprocessing.py`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/routers/preprocessing.py)<br>[`src/app/static/index.html`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/src/app/static/index.html) |
| **D8** | **Low** | Root documentation claimed a Next.js / React stack conflicting with real Vanilla JS app. | Synchronized `README.md` and codebase guides with the actual architecture. | [`readme.md`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/readme.md)<br>[`CODEBASE_GUIDE.md`](file:///c:/Users/KIIT/Desktop/SmartRetailIntelligence/CODEBASE_GUIDE.md) |

---

## 5. Active Decision Index & Status Tracker

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│                            ACTIVE DECISION INDEX                            │
├─────────┬───────────────────────────────────────────┬──────────────┬────────┤
│ ADR ID  │ Title                                     │ Status       │ Date   │
├─────────┼───────────────────────────────────────────┼──────────────┼────────┤
│ ADR-001 │ Line-Item Grain Kimball Star Schema       │ ACCEPTED     │ Oct 20 │
│ ADR-002 │ Dual-Warehouse Strategy (DuckDB + Supabase│ ACCEPTED     │ Oct 21 │
│ ADR-003 │ Pure ANSI SQL OLAP Execution with GROUPING│ ACCEPTED     │ Oct 22 │
│ ADR-004 │ Multi-Level Penny Financial Invariant     │ ACCEPTED     │ Oct 22 │
│ ADR-005 │ Non-Destructive IQR Outlier Profiling     │ ACCEPTED     │ Oct 23 │
│ ADR-006 │ Log-Transformed K-Means + Guardrails      │ ACCEPTED     │ Oct 23 │
│ ADR-007 │ Zero-Leakage Temporal ML Windowing        │ ACCEPTED     │ Oct 24 │
│ ADR-008 │ WebGL Resource Cleanup & Loop Pausing     │ ACCEPTED     │ Oct 25 │
│ ADR-009 │ Strict Threshold Adherence in Apriori     │ ACCEPTED     │ Oct 25 │
│ ADR-010 │ Zero-Build Vanilla HTML/CSS/JS Web App    │ ACCEPTED     │ Oct 26 │
└─────────┴───────────────────────────────────────────┴──────────────┴────────┘
```

---
*End of Architectural Decision Log (DECISION.md). Smart Retail Intelligence Engine v2.0.0.*
