"""
Phase 1 Automated Test Suite: Dataset Discovery, Profiling, and Suitability Assessment.
Tests schema mapping, quality metrics, analytical suitability, API endpoints, and real data profiling.
"""

import io
from pathlib import Path
import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.profiling.schema_detector import SchemaDetector
from src.profiling.data_loader import DatasetLoader
from src.profiling.suitability_evaluator import SuitabilityEvaluator, SuitabilityStatus
from src.profiling.profiler import DatasetProfiler
from src.config import settings


# ===========================================================================
# 1. Schema Detection and Column Mapping Tests
# ===========================================================================

def test_schema_detector_recognizes_canonical_names():
    detector = SchemaDetector()
    canonical_cols = [
        "invoice_no", "stock_code", "description", "quantity",
        "invoice_date", "unit_price", "customer_id", "country"
    ]
    res = detector.detect_schema(canonical_cols)
    assert res["is_canonical"] is True
    assert len(res["missing_required"]) == 0
    assert res["mapped_columns"]["invoice_no"] == "invoice_no"
    assert res["mapped_columns"]["customer_id"] == "customer_id"


def test_schema_detector_recognizes_variations_and_aliases():
    detector = SchemaDetector()
    raw_variations = [
        "Invoice", "StockCode", "Description", "Quantity",
        "InvoiceDate", "Price", "Customer ID", "Country"
    ]
    res = detector.detect_schema(raw_variations)
    assert res["is_canonical"] is True
    assert res["mapped_columns"]["invoice_no"] == "Invoice"
    assert res["mapped_columns"]["unit_price"] == "Price"
    assert res["mapped_columns"]["customer_id"] == "Customer ID"
    assert res["mapping_confidence"]["invoice_no"] >= 0.90


def test_schema_detector_identifies_missing_and_unmapped_columns():
    detector = SchemaDetector()
    arbitrary_cols = ["order_ref", "item_sku", "unrelated_column_xyz"]
    res = detector.detect_schema(arbitrary_cols)
    assert res["is_canonical"] is False
    assert "quantity" in res["missing_required"]
    assert "customer_id" in res["missing_required"]
    assert "unrelated_column_xyz" in res["unmapped_columns"]


# ===========================================================================
# 2. Data Loader and Identifier Preservation Tests
# ===========================================================================

def test_data_loader_inspect_csv(sample_csv_buffer):
    meta = DatasetLoader.inspect_file(sample_csv_buffer, filename="sample.csv")
    assert meta["extension"] == ".csv"
    assert meta["size_bytes"] > 0
    assert meta["is_excel"] is False


def test_data_loader_preserves_identifiers_as_strings(sample_csv_buffer):
    df, meta = DatasetLoader.load_data(sample_csv_buffer, filename="sample.csv")
    assert meta["total_rows"] == 6
    # Customer ID should be cleaned of float '.0' suffix and kept as string
    assert df["Customer ID"].iloc[0] == "17850"
    assert isinstance(df["Customer ID"].iloc[0], str)
    assert df["Invoice"].iloc[0] == "536365"
    assert isinstance(df["Invoice"].iloc[0], str)


def test_data_loader_unsupported_extension():
    buf = io.BytesIO(b"data")
    with pytest.raises(ValueError, match="Unsupported file format"):
        DatasetLoader.inspect_file(buf, filename="data.txt")


# ===========================================================================
# 3. Quality Metrics and Defects Detection Tests
# ===========================================================================

def test_profiler_detects_all_retail_defects(profiler, sample_csv_buffer):
    report = profiler.profile_dataset(sample_csv_buffer, filename="sample_defects.csv", save_report=False)
    metrics = report["quality_metrics"]

    assert metrics["total_rows"] == 6
    # In sample: C536366 is cancellation
    assert metrics["cancellation_rows"] == 1
    # In sample: quantities are 6, -2, -1, 10, 0, 1 -> non-positive are -2, -1, 0 (3 rows)
    assert metrics["non_positive_quantity_count"] == 3
    # In sample: prices are 2.55, 3.39, 2.55, 1.69, -5.00, 18.00 -> -5.00 is non-positive (1 row)
    assert metrics["non_positive_unit_price_count"] == 1
    # In sample: 1 invalid date string
    assert metrics["invalid_dates_count"] == 1
    # In sample: 1 missing customer ID
    assert metrics["missing_customer_id_count"] == 1
    # In sample: 'POST' service code
    assert metrics["service_code_rows"] == 1


# ===========================================================================
# 4. Suitability Evaluator Workload Tests
# ===========================================================================

def test_suitability_evaluator_short_date_span():
    # If date span is 0 or few days, repeat purchase prediction must be UNSUPPORTED
    metrics = {
        "date_span_days": 15,
        "missing_customer_id_pct": 5.0,
        "unique_customers": 50,
        "multi_item_invoice_pct": 65.0,
        "service_code_rows": 2,
    }
    mapped = {
        "invoice_no": "Invoice", "stock_code": "StockCode", "description": "Description",
        "quantity": "Quantity", "invoice_date": "InvoiceDate", "unit_price": "Price",
        "customer_id": "CustomerID", "country": "Country"
    }
    dummy_df = pd.DataFrame()
    evals = SuitabilityEvaluator.evaluate_all(dummy_df, mapped, metrics)

    assert evals["preprocessing_and_data_quality"]["status"] == SuitabilityStatus.SUPPORTED.value
    assert evals["exploratory_data_analysis"]["status"] == SuitabilityStatus.SUPPORTED.value
    assert evals["customer_rfm_segmentation"]["status"] == SuitabilityStatus.SUPPORTED.value
    assert evals["market_basket_analysis_apriori"]["status"] == SuitabilityStatus.SUPPORTED.value
    assert evals["star_schema_warehousing"]["status"] == SuitabilityStatus.SUPPORTED.value
    assert evals["olap_multidimensional_analysis"]["status"] == SuitabilityStatus.SUPPORTED.value

    # Repeat purchase prediction must warn about longitudinal span < 90 days and data leakage
    assert evals["repeat_purchase_prediction"]["status"] == SuitabilityStatus.UNSUPPORTED.value
    leakage_warnings = [
        w for w in evals["repeat_purchase_prediction"]["warnings_and_leakage_risks"] if "LEAKAGE" in w
    ]
    assert len(leakage_warnings) > 0


def test_suitability_evaluator_missing_customer_id():
    # Dataset without customer_id
    metrics = {"date_span_days": 365, "missing_customer_id_pct": 100.0, "unique_customers": 0}
    mapped = {
        "invoice_no": "Invoice", "stock_code": "StockCode", "description": "Description",
        "quantity": "Quantity", "invoice_date": "InvoiceDate", "unit_price": "Price",
        "country": "Country"
    }
    dummy_df = pd.DataFrame()
    evals = SuitabilityEvaluator.evaluate_all(dummy_df, mapped, metrics)

    assert evals["customer_rfm_segmentation"]["status"] == SuitabilityStatus.UNSUPPORTED.value
    assert evals["repeat_purchase_prediction"]["status"] == SuitabilityStatus.UNSUPPORTED.value
    # But product sales & star schema fact should still be partially/fully supported
    assert evals["product_frequency_and_sales"]["status"] == SuitabilityStatus.SUPPORTED.value


# ===========================================================================
# 5. FastAPI Endpoints Integration Tests
# ===========================================================================

def test_api_health(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "timestamp" in data


def test_server_path_endpoints_were_removed(client: TestClient):
    """Endpoints that listed server files or read arbitrary server paths no longer exist."""
    # "available" is now just an (invalid) dataset id for GET /api/datasets/{dataset_id}.
    listing = client.get("/api/datasets/available")
    assert listing.status_code == 400
    assert listing.json()["code"] == "invalid_dataset_id"
    payload = {"file_path": "data/processed/online_retail_cleaned.csv", "sample_size": 1000}
    profile = client.post("/api/datasets/profile", json=payload)
    assert profile.status_code in (404, 405)
    assert "online_retail_cleaned" not in profile.text


def test_api_post_profile_upload(client: TestClient, sample_retail_df):
    csv_bytes = sample_retail_df.to_csv(index=False).encode("utf-8")
    files = {"file": ("uploaded_retail.csv", io.BytesIO(csv_bytes), "text/csv")}
    response = client.post("/api/datasets/profile/upload", files=files)
    assert response.status_code == 200
    data = response.json()
    assert data["metadata"]["file_info"]["filename"] == "uploaded_retail.csv"
    assert data["quality_metrics"]["total_rows"] == 6
    assert data["quality_metrics"]["cancellation_rows"] == 1


def test_api_get_latest_profile(client: TestClient):
    # Ensure profile was saved, then fetch latest
    response = client.get("/api/datasets/profile/latest")
    assert response.status_code == 200
    data = response.json()
    assert "quality_metrics" in data
    assert "suitability_assessments" in data


def test_profile_upload_rejects_unsupported_format(client: TestClient):
    files = {"file": ("notes.txt", io.BytesIO(b"a,b\n1,2\n"), "text/plain")}
    response = client.post("/api/datasets/profile/upload", files=files)
    assert response.status_code == 400


# ===========================================================================
# 6. Real Repository Dataset Profiling Integrity Tests (read-only, skipped if absent)
# ===========================================================================

def test_real_cleaned_csv_profiling(profiler: DatasetProfiler):
    cleaned_path = settings.CLEANED_DATA_FILE
    if not cleaned_path.exists():
        pytest.skip("online_retail_cleaned.csv is not present")

    # Profile full cleaned dataset
    report = profiler.profile_dataset(cleaned_path, sample_size=None, save_report=True)
    metrics = report["quality_metrics"]

    # Verify known benchmark facts from Online Retail II cleaned dataset
    assert metrics["total_rows"] == 779425
    assert metrics["cancellation_rows"] == 0
    assert metrics["non_positive_quantity_count"] == 0
    assert metrics["non_positive_unit_price_count"] == 0
    assert metrics["missing_customer_id_count"] == 0
    assert metrics["date_span_days"] >= 700

    # Verify all 8 workloads are SUPPORTED
    suitability = report["suitability_assessments"]
    for task_name, task_eval in suitability.items():
        assert task_eval["status"] == SuitabilityStatus.SUPPORTED.value, f"{task_name} should be SUPPORTED"


def test_real_raw_excel_profiling_sample(profiler: DatasetProfiler):
    raw_path = settings.PROJECT_ROOT / "data" / "raw" / "online_retail_II.xlsx"
    if not raw_path.exists():
        pytest.skip("online_retail_II.xlsx is not present")

    # Profile first sheet sample (10,000 rows)
    report = profiler.profile_dataset(
        raw_path, sheet_name="Year 2009-2010", sample_size=10000, save_report=False
    )
    metrics = report["quality_metrics"]

    assert metrics["total_rows"] == 10000
    # In raw Online Retail II, cancellations and missing customer IDs are present
    assert metrics["cancellation_rows"] > 0
    assert metrics["missing_customer_id_count"] > 0
    assert metrics["non_positive_quantity_count"] > 0
