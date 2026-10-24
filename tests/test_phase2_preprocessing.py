"""
Phase 2 Automated Test Suite: Data Preprocessing, Validation, and Multi-Dataset Ingestion.
Tests 11-step cleaning, IQR outlier analysis, market basket input preparation,
pre-flight suitability checking on arbitrary uploaded CSVs, and OLAP readiness.
"""

import io
from pathlib import Path
import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.preprocessing.pipeline import PreprocessingPipeline
from src.preprocessing.dataset_registry import DatasetRegistry, sanitize_dataset_id
from src.config import settings


@pytest.fixture
def pipeline():
    return PreprocessingPipeline()


@pytest.fixture
def raw_test_df():
    """Generates synthetic dataset with various retail defects."""
    data = {
        "Invoice": ["536365", "536365", "C536366", "536367", "536367", "536368", "536369", "536370", "536370"],
        "StockCode": ["85123A", "71053", "85123A", "84879", "84879", "22745", "POST", "21730", "21730"],
        "Description": [
            "WHITE HANGING HEART", "WHITE METAL LANTERN", "WHITE HANGING HEART",
            "ASSORTED COLOUR BIRD", "ASSORTED COLOUR BIRD", "POPPY'S PLAYHOUSE",
            "POSTAGE", "GLASS STAR FROSTED", "GLASS STAR FROSTED"
        ],
        "Quantity": [6, 2, -1, 10, 10, -5, 1, 12, 12],
        "InvoiceDate": [
            "2010-12-01 08:26:00", "2010-12-01 08:26:00", "2010-12-01 08:28:00",
            "2010-12-01 08:34:00", "2010-12-01 08:34:00", "2010-12-01 09:00:00",
            "2010-12-01 09:15:00", "2010-12-01 09:30:00", "2010-12-01 09:30:00"
        ],
        "Price": [2.55, 3.39, 2.55, 1.69, 1.69, 4.50, 18.00, 0.00, 2.95],
        "Customer ID": [17850.0, 17850.0, 17850.0, None, None, 13047.0, 13047.0, 12583.0, 12583.0],
        "Country": ["United Kingdom", "United Kingdom", "United Kingdom", "France", "France", "France", "Germany", "Germany", "Germany"],
    }
    return pd.DataFrame(data)


# ===========================================================================
# 1. Pipeline Cleaning Steps & Rules Verification
# ===========================================================================

def test_pipeline_cleaning_rules(pipeline, raw_test_df, tmp_path):
    csv_path = tmp_path / "test_raw.csv"
    raw_test_df.to_csv(csv_path, index=False)

    cleaned_out = tmp_path / "test_cleaned.csv"
    basket_out = tmp_path / "test_basket.csv"

    res = pipeline.run_pipeline(
        source=csv_path,
        export_outputs=True,
        cleaned_output_path=cleaned_out,
        basket_output_path=basket_out,
    )

    assert res["can_be_analyzed"] is True
    assert res["status"] == "SUCCESSFULLY_CLEANED"
    assert res["olap_ready"] is True
    assert res["initial_rows"] == 9

    # Check that output CSV was created
    assert cleaned_out.exists()
    assert basket_out.exists()

    df_cleaned = pd.read_csv(cleaned_out, dtype={"invoice_no": str, "customer_id": str})

    # 1. No cancellations (C536366 removed)
    assert not df_cleaned["invoice_no"].astype(str).str.startswith("C").any()

    # 2. No missing CustomerID (rows 3 and 4 with None removed)
    assert df_cleaned["customer_id"].isna().sum() == 0

    # 3. No negative quantity (row 5 with Qty -5 removed)
    assert (df_cleaned["quantity"] > 0).all()

    # 4. No zero or negative price (row 7 with Price 0.00 removed)
    assert (df_cleaned["unit_price"] > 0).all()

    # 5. CustomerID normalized (no trailing .0)
    assert not df_cleaned["customer_id"].astype(str).str.contains(r"\.0$").any()

    # 6. Revenue calculated
    expected_rev = (df_cleaned["quantity"] * df_cleaned["unit_price"]).round(4)
    assert (df_cleaned["total_revenue"] == expected_rev).all()

    # 7. OLAP calendar dimensions generated
    for col in ["year", "month", "month_name", "quarter", "day", "day_of_week", "hour", "year_month"]:
        assert col in df_cleaned.columns


def test_pipeline_outlier_analysis_retains_data(pipeline, tmp_path):
    # Dataset with an extreme wholesale order
    data = {
        "InvoiceNo": ["10001", "10002", "10003", "10004"],
        "StockCode": ["A1", "A2", "A3", "A4"],
        "Description": ["Item 1", "Item 2", "Item 3", "Item 4"],
        "Quantity": [1, 2, 2, 10000],  # 10000 is extreme outlier
        "InvoiceDate": ["2010-12-01 10:00:00"] * 4,
        "UnitPrice": [10.0, 15.0, 12.0, 10.0],
        "CustomerID": ["12345"] * 4,
        "Country": ["United Kingdom"] * 4,
    }
    df = pd.DataFrame(data)
    csv_path = tmp_path / "wholesale.csv"
    df.to_csv(csv_path, index=False)

    res = pipeline.run_pipeline(
        source=csv_path,
        export_outputs=False,
    )

    # Outliers should be detected in outlier_analysis
    qty_stats = res["outlier_analysis"]["Quantity"]
    assert qty_stats["outlier_count"] >= 1
    assert qty_stats["max"] == 10000

    # BUT rows must NOT be deleted: all 4 rows should remain cleaned
    assert res["cleaned_rows"] == 4


def test_prepare_basket_input_excludes_service_codes(pipeline, tmp_path):
    data = {
        "InvoiceNo": ["INV1", "INV1", "INV1", "INV2", "INV3"],
        "StockCode": ["ITEM_A", "ITEM_B", "POST", "ITEM_C", "DOT"],
        "Description": ["Product A", "Product B", "Postage Service", "Product C", "Dotcom Service"],
        "Quantity": [2, 1, 1, 3, 1],
        "InvoiceDate": ["2010-12-01 10:00:00"] * 5,
        "UnitPrice": [5.0, 10.0, 15.0, 4.0, 20.0],
        "CustomerID": ["12345"] * 5,
        "Country": ["United Kingdom"] * 5,
    }
    df = pd.DataFrame(data)
    csv_path = tmp_path / "basket_test.csv"
    df.to_csv(csv_path, index=False)

    basket_out = tmp_path / "basket.csv"
    cleaned_out = tmp_path / "basket_cleaned.csv"
    res = pipeline.run_pipeline(
        source=csv_path,
        export_outputs=True,
        cleaned_output_path=cleaned_out,
        basket_output_path=basket_out,
    )

    basket_df = pd.read_csv(basket_out)

    # POST and DOT service codes must be excluded from basket pairs
    assert "POST" not in basket_df["stock_code"].values
    assert "DOT" not in basket_df["stock_code"].values

    # Invoices with fewer than 2 distinct physical products (INV2 had only ITEM_C) dropped from basket
    assert "INV2" not in basket_df["invoice_no"].values

    # INV1 had ITEM_A and ITEM_B, so it remains as a multi-item basket
    assert "INV1" in basket_df["invoice_no"].values
    assert len(basket_df) == 2


# ===========================================================================
# 2. Dynamic Suitability Check & Rejection of Invalid Files
# ===========================================================================

def test_pipeline_rejects_unsuitable_non_retail_file(pipeline, tmp_path):
    # Completely non-retail CSV (e.g. students and grades)
    data = {
        "student_id": [101, 102, 103],
        "student_name": ["Alice", "Bob", "Charlie"],
        "grade_math": [95, 88, 72],
        "grade_physics": [90, 85, 78],
    }
    df = pd.DataFrame(data)
    csv_path = tmp_path / "students.csv"
    df.to_csv(csv_path, index=False)

    res = pipeline.run_pipeline(source=csv_path, export_outputs=False)

    assert res["can_be_analyzed"] is False
    assert res["status"] == "REJECTED_UNSUITABLE"
    assert res["olap_ready"] is False
    assert "missing critical transaction fields" in res["message"]


# ===========================================================================
# 3. Dynamic Upload Ingestion of ANY CSV File via API
# ===========================================================================

def test_api_upload_and_preprocess_any_csv(client: TestClient):
    """
    Simulates uploading an arbitrary CSV with non-standard column names
    (BillNo, SKU, ItemName, Qty, BillDate, ItemPrice, CustID, Location).
    Tests that it dynamically inspects, maps, cleans, and activates for OLAP!
    """
    csv_content = (
        "BillNo,SKU,ItemName,Qty,BillDate,ItemPrice,CustID,Location\n"
        "B001,SKU_100,Premium Tea,5,2023-01-15 10:30:00,4.50,CUST_99,USA\n"
        "B001,SKU_101,Coffee Mug,2,2023-01-15 10:30:00,8.00,CUST_99,USA\n"
        "CB002,SKU_100,Premium Tea,-1,2023-01-15 11:00:00,4.50,CUST_99,USA\n"  # Cancelled (CB prefix)
        "B003,SKU_102,Notebook,10,2023-01-16 14:00:00,3.25,CUST_88,Canada\n"
        "B004,SKU_103,Pen Set,-2,2023-01-17 12:00:00,5.00,CUST_77,Canada\n"   # Negative quantity
    ).encode("utf-8")

    files = {"file": ("custom_store_transactions.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/preprocessing/upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["can_be_analyzed"] is True
    assert data["status"] == "SUCCESSFULLY_CLEANED"
    assert data["olap_ready"] is True
    assert data["is_active_for_olap"] is True
    assert data["initial_rows"] == 5
    # Row 3 (cancelled CB002) and Row 5 (negative Qty -2) must be removed -> 3 rows remain
    assert data["cleaned_rows"] == 3
    assert data["unique_invoices"] == 2  # B001 and B003
    assert data["unique_customers"] == 2  # CUST_99 and CUST_88
    assert data["total_revenue"] > 0

    # Clean up uploaded dataset and restore benchmark as active
    from src.preprocessing.dataset_registry import registry
    registry.delete_dataset(data["dataset_id"], delete_files=True)
    registry.set_active_dataset("online_retail_ii")



def test_api_upload_unsuitable_csv_returns_clear_rejection(client: TestClient):
    """Verifies that uploading an arbitrary non-retail CSV is properly caught and rejected."""
    csv_content = (
        "employee_id,first_name,last_name,department,salary\n"
        "E1,John,Doe,Engineering,90000\n"
        "E2,Jane,Smith,Marketing,85000\n"
    ).encode("utf-8")

    files = {"file": ("employees.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/preprocessing/upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["can_be_analyzed"] is False
    assert data["status"] == "REJECTED_UNSUITABLE"
    assert data["olap_ready"] is False
    assert "missing critical transaction fields" in data["message"]


# ===========================================================================
# 4. Multi-Dataset Registry & Activation Endpoints
# ===========================================================================

def test_api_preprocessing_status_and_registry(client: TestClient):
    response = client.get("/api/preprocessing/status")
    assert response.status_code == 200
    status = response.json()
    assert "olap_ready" in status
    assert "primary_cleaned_file_exists" in status

    # List registered datasets
    ds_resp = client.get("/api/preprocessing/datasets")
    assert ds_resp.status_code == 200
    ds_data = ds_resp.json()
    assert "total_datasets" in ds_data
    assert "datasets" in ds_data


def test_api_preprocessing_report(client: TestClient):
    response = client.get("/api/preprocessing/report")
    assert response.status_code == 200
    rep = response.json()
    assert "cleaning_summary" in rep
    assert "data_quality_report" in rep
    assert len(rep["cleaning_summary"]) >= 1


def test_pipeline_cleans_pos_dataset_without_customer_id(pipeline, tmp_path):
    """Verifies that point-of-sale datasets lacking customer IDs are cleaned and made OLAP-ready."""
    csv_content = (
        "transaction_id,date,month,quarter,product_id,product_name,category,city,region,quantity,unit_price,total_sales\n"
        "T001,2026-01-02,January,Q1,P101,Mouse,Electronics,Bhubaneswar,East,1,500,500\n"
        "T002,2026-01-05,January,Q1,P102,Keyboard,Electronics,Kolkata,East,2,900,1800\n"
        "T003,2026-01-08,January,Q1,P201,T-Shirt,Clothing,Mumbai,West,3,400,1200\n"
    )
    raw_csv = tmp_path / "pos_sales.csv"
    raw_csv.write_text(csv_content, encoding="utf-8")

    cleaned_out = tmp_path / "pos_sales_cleaned.csv"
    res = pipeline.run_pipeline(
        source=raw_csv,
        cleaned_output_path=cleaned_out,
        export_outputs=True,
    )

    assert res["can_be_analyzed"] is True
    assert res["status"] == "SUCCESSFULLY_CLEANED"
    assert res["olap_ready"] is True
    assert res["cleaned_rows"] == 3

    df_cleaned = pd.read_csv(cleaned_out)
    assert "category" in df_cleaned.columns
    assert "city" in df_cleaned.columns
    assert "country" in df_cleaned.columns
    assert (df_cleaned["customer_id"] == "GUEST").all()


def test_dataset_registry_delete(tmp_path):
    """Verifies that delete_dataset removes dataset from registry and cleans up files."""
    test_reg_file = tmp_path / "test_reg.json"
    reg = DatasetRegistry(registry_file=test_reg_file)

    dummy_raw = tmp_path / "dummy_raw.csv"
    dummy_raw.write_text("a,b\n1,2", encoding="utf-8")
    dummy_cleaned = tmp_path / "dummy_cleaned.csv"
    dummy_cleaned.write_text("a,b\n1,2", encoding="utf-8")

    reg.register_dataset(
        dataset_id="test_remove_me",
        name="test_remove_me.csv",
        raw_path=str(dummy_raw),
        cleaned_path=str(dummy_cleaned),
        format=".csv",
        size_bytes=len("a,b\n1,2"),
        can_be_analyzed=True,
        suitability_summary={"olap": "SUPPORTED"},
        cleaning_status="cleaned",
    )

    assert reg.get_dataset("test_remove_me") is not None
    assert dummy_cleaned.exists()

    # Delete dataset with files
    deleted = reg.delete_dataset("test_remove_me", delete_files=True)
    assert deleted is True
    assert reg.get_dataset("test_remove_me") is None
    assert not dummy_cleaned.exists()

    # Deleting non-existent returns False
    assert reg.delete_dataset("non_existent_dataset") is False


def test_api_delete_dataset(client: TestClient, tmp_path):
    """Verifies DELETE /api/preprocessing/datasets/{dataset_id} endpoint."""
    from src.preprocessing.dataset_registry import registry
    
    dummy_file = tmp_path / "api_test_del.csv"
    dummy_file.write_text("Invoice,StockCode,Description,Quantity,Price\n101,A1,Item,1,10.0\n", encoding="utf-8")

    registry.register_dataset(
        dataset_id="dataset_to_delete",
        name="api_test_del.csv",
        raw_path=str(dummy_file),
        cleaned_path=str(dummy_file),
        format=".csv",
        size_bytes=dummy_file.stat().st_size,
        can_be_analyzed=True,
        suitability_summary={"olap": "SUPPORTED"},
        cleaning_status="cleaned",
    )

    # Delete via API
    resp = client.delete("/api/preprocessing/datasets/dataset_to_delete")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "success"
    assert data["dataset_id"] == "dataset_to_delete"

    # Attempting to delete again returns 404
    resp_404 = client.delete("/api/preprocessing/datasets/dataset_to_delete")
    assert resp_404.status_code == 404

    # Also test /api/datasets/{dataset_id} 404
    resp_ds_404 = client.delete("/api/datasets/dataset_to_delete")
    assert resp_ds_404.status_code == 404

    registry.set_active_dataset("online_retail_ii")


def test_data_quality_audit_endpoint_benchmark(client: TestClient):
    """
    Phase 3: Verifies the Data Quality & Preprocessing Audit endpoint for the benchmark dataset.
    Ensures 8 Before/After overview metrics, 11-step transformation breakdown,
    retention rate, and quality improvement metrics are returned.
    """
    res = client.get("/api/preprocessing/audit?dataset_id=online_retail_ii")
    assert res.status_code == 200
    data = res.json()

    assert data["dataset_id"] == "online_retail_ii"
    assert data["cleaning_status"] == "cleaned"

    # KPIs
    kpis = data["kpis"]
    assert kpis["raw_records"] == 1067371
    assert kpis["cleaned_records"] == 779425
    assert kpis["removed_records"] == 287946
    assert kpis["retention_rate_pct"] == 73.02

    # Overview comparison metrics
    overview = data["overview"]
    for expected_key in [
        "total_records", "total_columns", "missing_values", "duplicate_records",
        "invalid_records", "unique_customers", "unique_products", "date_range"
    ]:
        assert expected_key in overview
        assert "before" in overview[expected_key]
        assert "after" in overview[expected_key]
        assert "change" in overview[expected_key]

    assert overview["total_records"]["before"] == 1067371
    assert overview["total_records"]["after"] == 779425
    assert overview["total_columns"]["before"] == 8
    assert overview["total_columns"]["after"] == 19

    # Transformation steps breakdown
    steps = data["transformation_steps"]
    assert len(steps) == 11
    assert steps[0]["step"] == 1
    assert steps[0]["operation"] == "Original Dataset Ingestion"
    assert steps[-1]["step"] == 11
    assert steps[-1]["rows_after"] == 779425

    # Quality improvements
    improvements = data["quality_improvements"]
    assert improvements["missing_value_reduction_pct"] == 100.0
    assert improvements["duplicate_reduction_pct"] == 100.0
    assert improvements["invalid_record_reduction_pct"] == 100.0
    assert "Non-destructive IQR" in improvements["outlier_retention_policy"]




