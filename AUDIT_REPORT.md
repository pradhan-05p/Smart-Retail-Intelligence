# Smart Retail Intelligence Engine — Audit Report (Phases 1–5)

**Audit Date:** 2026-10-23  
**Auditor:** Automated Senior Engineer Audit  
**Test Suite:** 49/49 tests passing (100%)

---

## Phase-by-Phase Status

| Phase | Status | Tests | Notes |
|-------|--------|-------|-------|
| Phase 1 — Dataset Profiling & Suitability | ✅ Working | 17/17 | Schema detection, column mapping, suitability evaluator all verified |
| Phase 2 — Preprocessing & Validation | ✅ Working | 9/9 | 11-step pipeline, universal upload/clean, dataset registry |
| Phase 3 — Exploratory Data Analysis | ✅ Working | 4/4 | All 7 EDA endpoints return correct computed data |
| Phase 4 — RFM & Repeat Purchase ML | ✅ Working | 5/5 | K-Means clustering, temporal split ML, feasibility guardrails |
| Phase 5 — Apriori Market Basket | ✅ Working | 4/4 | MLxtend Apriori, association rules, product recommendations |
| Universal Pipeline | ✅ Working | 10/10 | 6 acceptance cases, inspect, feasibility endpoints |
| **Dashboard UI** | ✅ **Rebuilt** | Visual | Clean white+green theme, modular code, all 4 tabs functional |

---

## Defects Found and Fixes Applied

### 1. Dataset Switcher Bug (Critical)
- **Problem:** Frontend `loadAvailableDatasets()` called `/api/datasets/available` which returns file-system discovery data (no `dataset_id`, no `is_active_for_olap` field). The dropdown had no way to identify or switch active datasets.
- **Evidence:** Server logs showed `POST /api/preprocessing/datasets/undefined/activate` → 404.
- **Fix:** Changed to use `/api/preprocessing/datasets` which returns the proper registry data with `dataset_id` and `is_active_for_olap`.

### 2. URL Encoding Bug (Critical)
- **Problem:** Old JS built query strings like `` `/api/analytics/eda/products${query}&top_n=8` `` which, when `query` was `?dataset_id=xxx`, produced correct URLs. But when `query` was empty string `''`, the URL became `/api/analytics/eda/products&top_n=8` — the `&` was then URL-encoded to `%26` by the browser.
- **Evidence:** Server logs showed `GET /api/analytics/eda/products%26top_n%3D8 HTTP/1.1" 404 Not Found`.
- **Fix:** Replaced with a `q()` helper using proper `URLSearchParams` that always produces correct query strings.

### 3. Modal Overlay Click-Outside Close
- **Problem:** Clicking the modal background area didn't close it.
- **Fix:** Added `bg.addEventListener('click', e => { if (e.target === bg) bg.classList.remove('open'); })`.

### 4. UI Architecture (Major Refactor)
- **Problem:** Monolithic HTML/CSS/JS with inconsistent class naming, overly nested styles, and mixed concerns.
- **Fix:** Complete rewrite into modular architecture:
  - `styles.css` — 420-line clean design system with CSS custom properties, Inter font, emerald+slate palette
  - `index.html` — Semantic HTML5 with consistent BEM-like class naming
  - `app.js` — 6 named modules (App, Datasets, EDA, RFM, ML, Basket) with proper error handling

---

## Files Changed

| File | Change Type | Reason |
|------|-------------|--------|
| `src/app/static/styles.css` | Rewritten | Clean green+white design system with Inter font, responsive layout |
| `src/app/static/index.html` | Rewritten | Semantic HTML, consistent class naming, modular sections |
| `src/app/static/app.js` | Rewritten | Fixed dataset switcher bug, URL encoding bug, modular architecture |

**No backend files were changed.** All backend logic remains identical and all 49 tests pass.

---

## Test Execution Results

```
============================= test session starts ==============================
49 passed, 59 warnings in 58.42s
=============================== test complete ==================================

Phase 1 (17 tests):
  ✅ test_schema_detector_recognizes_canonical_names
  ✅ test_schema_detector_recognizes_variations_and_aliases
  ✅ test_schema_detector_identifies_missing_and_unmapped_columns
  ✅ test_data_loader_inspect_csv
  ✅ test_data_loader_preserves_identifiers_as_strings
  ✅ test_data_loader_unsupported_extension
  ✅ test_profiler_detects_all_retail_defects
  ✅ test_suitability_evaluator_short_date_span
  ✅ test_suitability_evaluator_missing_customer_id
  ✅ test_api_health
  ✅ test_api_available_datasets
  ✅ test_api_post_profile_sample
  ✅ test_api_post_profile_upload
  ✅ test_api_get_latest_profile
  ✅ test_api_profile_nonexistent_file
  ✅ test_real_cleaned_csv_profiling
  ✅ test_real_raw_excel_profiling_sample

Phase 2 (9 tests):
  ✅ test_pipeline_cleaning_rules
  ✅ test_pipeline_outlier_analysis_retains_data
  ✅ test_prepare_basket_input_excludes_service_codes
  ✅ test_pipeline_rejects_unsuitable_non_retail_file
  ✅ test_api_upload_and_preprocess_any_csv
  ✅ test_api_upload_unsuitable_csv_returns_clear_rejection
  ✅ test_api_preprocessing_status_and_registry
  ✅ test_api_preprocessing_report
  ✅ test_pipeline_cleans_pos_dataset_without_customer_id

Phase 3 (4 tests):
  ✅ test_dataset_resolver_discovers_pos_columns
  ✅ test_eda_pos_dataset_execution
  ✅ test_eda_customer_tracked_dataset
  ✅ test_api_eda_endpoints_with_active_dataset

Phase 4 (5 tests):
  ✅ test_rfm_suitability_rejection_on_pos_data
  ✅ test_rfm_clustering_on_customer_dataset
  ✅ test_repeat_purchase_ml_suitability_rejections
  ✅ test_repeat_purchase_ml_temporal_split_and_training
  ✅ test_api_analytics_endpoints_rfm_and_repeat_purchase

Phase 5 (4 tests):
  ✅ test_market_basket_suitability_check
  ✅ test_market_basket_apriori_rule_mining
  ✅ test_product_recommendations
  ✅ test_api_basket_endpoints

Universal Pipeline (10 tests):
  ✅ test_acceptance_case_1_retail_transaction_dataset
  ✅ test_acceptance_case_2_generic_numerical_dataset
  ✅ test_acceptance_case_3_missing_duplicates_mixed_types
  ✅ test_acceptance_case_4_dates_without_monetary_values
  ✅ test_acceptance_case_5_small_dataset
  ✅ test_acceptance_case_6_empty_file_rejected
  ✅ test_acceptance_case_6_unsupported_format_rejected
  ✅ test_acceptance_case_6_corrupted_non_tabular_rejected
  ✅ test_inspect_endpoint_returns_column_roles_and_preview
  ✅ test_feasibility_endpoint_groups_dashboard_categories
```

---

## Remaining Risks & Configuration Requirements

1. **Supabase/PostgreSQL:** Database credentials from `.env` — not exercised in current local testing. Phase 6 (star schema ETL) will require an active Supabase instance.
2. **Large Dataset Performance:** The Online Retail II Excel dataset (~541K rows) loads and processes correctly. Apriori uses a 15K sample cap for performance.
3. **Saturday Revenue Anomaly:** The seasonality data shows Saturday at 0.06% share (£9,803) — this is accurate for the Online Retail II dataset (B2B wholesale, almost no Saturday trading). The dashboard reports it as-is without unsupported causal claims.

---

## Exact Next Steps Before Phase 6

1. ✅ All Phases 1–5 verified and passing
2. ✅ UI rebuilt — clean, modular, functional
3. Configure Supabase credentials in `.env` for Phase 6 (star schema & ETL)
4. Proceed to Phase 6: PostgreSQL star schema design and ETL pipeline
