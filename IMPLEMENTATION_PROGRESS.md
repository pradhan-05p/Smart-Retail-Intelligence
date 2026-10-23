# Smart Retail Intelligence Engine — Implementation Progress

**Project:** Smart Retail Intelligence Engine — An End-to-End Data Warehouse and Data Mining Platform for Retail Analytics  
**Course/Context:** Academic Data Mining & Data Warehousing (DMDW)  
**Architecture:** FastAPI Backend + Supabase PostgreSQL Warehouse + ML/OLAP Services (UI deferred to Phase 10)  
**Last Updated:** 2026-10-23  

---

## 1. Roadmap & Phase Status Summary

| Phase | Phase Name | Status | Key Deliverables | Verification Status |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1** | **Dataset Discovery & Suitability Assessment** | 🟢 **COMPLETED** | Dataset profiler, canonical schema mapper, 8-task suitability evaluator, `POST /api/datasets/profile`, `GET /api/datasets/available` | 17/17 tests passing (100%) |
| **Phase 2** | **Data Preprocessing and Validation** | 🟢 **COMPLETED** | Dynamic CSV upload ingestion, pre-flight suitability verification, 11-step cleaning pipeline, POS dataset adaptation (GUEST fallback), IQR outlier analysis, market basket input, `POST /api/preprocessing/upload`, `POST /api/preprocessing/run` | 26/26 tests passing (100%) |
| **Universal Feature** | **Universal Dataset Upload, Cleaning & Feasibility Engine** | 🟢 **COMPLETED** | Dataset-independent ingestion, ColumnRoleDetector, 13-workload capability registry, UniversalCleaner with configurable cleaning plans, 6 required acceptance test cases | 36/36 tests passing (100%) |
| **Phase 3** | **Exploratory Data Analysis & Business Insights** | ⏸️ **HOLDING** | Monthly trends, top products/countries, weekday distributions, descriptive stats | Held per user instruction |
| **Phase 4** | Customer Segmentation & Repeat Purchase ML | ⚪ Pending | RFM log-scaled K-Means ($k=4$), temporal 30-day classification (LR & RF) | Dependent on Phase 3 |
| **Phase 5** | Market Basket Analysis Using Apriori | ⚪ Pending | MLxtend Apriori pipeline, support/confidence/lift mining, service code filtering | Dependent on Phase 2 |
| **Phase 6** | Supabase PostgreSQL Star Schema & ETL | ⚪ Pending | `fact_sales` + 4 dimensions, migrations, idempotent bulk ETL loader | Dependent on Phase 2 |
| **Phase 7** | FastAPI Backend Integration | ⚪ Pending | Integrated modular API, routers, CORS, Pydantic schemas, health checks | Dependent on Phase 3-6 |
| **Phase 8** | Automated Testing, Validation & Performance | ⚪ Pending | Comprehensive unit and integration test suite, synthetic & real data validation | Dependent on Phase 7 |
| **Phase 9** | SQL OLAP Engine | ⚪ Pending | Rollup, Cube, Slice, Dice, Pivot SQL services | Dependent on Phase 6 |
| **Phase 10** | Interactive 3D OLAP Visualizer | ⚪ Pending | Next.js + Three.js / React Three Fiber 3D Cube connected to FastAPI OLAP | Deferred to final phase |

---

## 2. Universal Dataset Upload, Cleaning & Analysis Feasibility Engine

### Overview
A dataset-independent pipeline that enables the Smart Retail Intelligence Engine to ingest **arbitrary tabular datasets** (retail transactions, generic sensor telemetry, web traffic logs, catalog data, etc.) without forcing non-retail data into fixed retail-specific rules.

### Key Architecture & Components Implemented

1. **Robust Upload Validation & Multi-Encoding Ingestion (`DatasetLoader`)**:
   - Accepts CSV and Excel files (`.csv`, `.xlsx`, `.xls`).
   - Supports multi-sheet Excel workbooks with automatic sheet detection or stacking.
   - Graceful multi-encoding fallback: `utf-8` $\rightarrow$ `latin1` $\rightarrow$ `utf-8-sig` $\rightarrow$ `cp1252`.
   - Rejects empty files (0 bytes), unsupported extensions, and malformed non-tabular data with clear, user-friendly error messages.
   - **Data Immutability Guarantee:** Uploaded raw files are saved untouched in `data/raw/{dataset_id}_{filename}` and never modified.

2. **Column Role Detector (`ColumnRoleDetector`)**:
   - Automatically infers semantic analytical roles from column headers and distribution patterns:
     - `primary_identifier`, `transaction_identifier`, `customer_identifier`, `product_identifier`
     - `timestamp` / `datetime`
     - `monetary_measure`, `quantity_measure`, `continuous_numeric`
     - `categorical_dimension`, `geographic_dimension`, `binary_flag`, `potential_target`, `constant_column`
   - Inferences are treated as suggestions, allowing user confirmation or override.

3. **Universal Cleaning Engine (`UniversalCleaner`)**:
   - Generates dataset-tailored cleaning plans based on detected domain (`retail_transaction`, `time_series_tabular`, or `generic_tabular`).
   - Configurable strategies (`CleaningConfig`):
     - `normalize_headers`: Strips whitespace, standardizes to clean `snake_case`.
     - `remove_exact_duplicates`: Removes identical records and records count in transformation log.
     - `impute_numeric_strategy`: Configurable per-column or globally (`keep`, `median`, `mean`, `drop`).
     - `impute_categorical_strategy`: Configurable (`fill_unknown`, `keep`, `drop`).
     - **Domain-Specific Rule Isolation:**
       - In `retail_transaction` mode: filters cancellation invoices ('C' prefix) and non-positive prices/quantities.
       - In `generic_tabular` mode: **does NOT automatically remove negative values or zeros** (preserving authentic observations such as negative temperatures, financial variances, or sensor metrics).
     - **Non-Destructive Outlier Analysis:** Computes IQR fences (Q1, Q3, IQR, upper/lower fences) and logs outlier counts without silently deleting records.
     - Maintains a comprehensive step-by-step transformation audit log and before/after summary statistics.

4. **13-Workload Analytical Capability Registry (`SuitabilityEvaluator`)**:
   - Evaluates dataset feasibility independently across 13 distinct analytical workloads:
     1. Descriptive statistics & exploratory data analysis (EDA)
     2. Correlation analysis
     3. Time-series analysis
     4. Product or customer frequency and sales analysis
     5. Customer RFM segmentation
     6. K-Means clustering
     7. Repeat-purchase prediction (with 90-day leakage guardrails)
     8. Apriori market basket analysis
     9. Supervised classification
     10. Supervised regression
     11. Generic unsupervised clustering
     12. Star-schema warehousing
     13. OLAP multidimensional analysis
   - Standardized 4 Feasibility Statuses:
     - **`Supported`**
     - **`Supported with limitations`**
     - **`Not supported`**
     - **`Needs user confirmation`**
   - For every analysis, returns the 5 mandatory structured explanations:
     1. `status` & `summary`: Specific reason why supported, limited, or unsupported.
     2. `columns_used`: Exact dataset columns utilized.
     3. `missing_required`: Missing fields or conditions.
     4. `data_quality_issues`: Data quality and data-leakage risks.
     5. `remedy_recommendations`: Recommended steps to enable or improve the analysis.

5. **Universal API Endpoints (`src/app/routers/datasets.py`)**:
   - `POST /api/datasets/inspect`: Validates upload, infers column roles, detects missing values, returns preview.
   - `POST /api/datasets/feasibility`: Evaluates 13 analytical capabilities, groups them into dashboard categories.
   - `POST /api/datasets/plan-cleaning`: Generates transparent, reviewable cleaning plan before execution.
   - `POST /api/datasets/universal-upload`: End-to-end ingestion, tailored cleaning, feasibility assessment, raw and cleaned file separation, and catalog registration.

---

## 3. Required Acceptance Test Verification

All 6 required acceptance test cases implemented and verified in `tests/test_universal_pipeline.py`:

| Test Case | Description | Dataset Tested | Result | Verification |
| :--- | :--- | :--- | :---: | :--- |
| **Case 1** | **Valid Retail Dataset** | 24-row retail POS transaction log | 🟢 PASSED | Cleaned with 100% retention; EDA, product sales, OLAP supported; RFM unsupported (no customer IDs). |
| **Case 2** | **Generic Numerical Dataset** | Sensor telemetry with negative temperatures ($-12^\circ\text{C}$ to $32^\circ\text{C}$) | 🟢 PASSED | Domain detected as `generic_tabular`; negative values preserved; correlation/clustering supported; retail Apriori/RFM unsupported. |
| **Case 3** | **Missing, Duplicate & Mixed Types** | Product catalog with duplicate rows & missing cells | 🟢 PASSED | Duplicates removed; numeric median imputation; transformation log audit verified. |
| **Case 4** | **Dates Without Monetary Values** | Web traffic access logs (`user_id, timestamp, page_url, clicks`) | 🟢 PASSED | Time-series supported; RFM reports limitation on missing monetary values. |
| **Case 5** | **Small Sample Size** | 3-row dataset | 🟢 PASSED | Does not crash; flags sample size limitations (< 5 rows) on EDA, correlation, and clustering. |
| **Case 6** | **Invalid / Unsupported Uploads** | Empty file (0 bytes), `.pdf` format, corrupted non-tabular binary | 🟢 PASSED | Clear HTTP 400 error responses returned without crashing the engine. |

**Full Test Suite Status:** **36 / 36 tests passing (100%)** across Phase 1, Phase 2, and Universal Pipeline.
