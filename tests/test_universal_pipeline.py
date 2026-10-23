"""
Automated Test Suite for Mandatory Universal Dataset Engine.
Verifies the 6 Required Acceptance Test Cases:
1. Valid retail transaction dataset
2. Generic numerical dataset with no customer or transaction identifiers
3. Dataset containing missing values, duplicates, and mixed data types
4. Dataset with dates but no monetary values
5. Small dataset with too few records for reliable advanced analysis (< 10 rows)
6. Invalid or unsupported uploads (empty, unsupported extension, corrupt content)
"""

import io
from pathlib import Path
import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.profiling.column_role_detector import ColumnRoleDetector
from src.profiling.suitability_evaluator import SuitabilityEvaluator, SuitabilityStatus
from src.preprocessing.universal_cleaner import UniversalCleaner, CleaningConfig
from src.app.main import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def cleaner():
    return UniversalCleaner()


# ===========================================================================
# Case 1: Valid Retail Transaction Dataset
# ===========================================================================

def test_acceptance_case_1_retail_transaction_dataset(client: TestClient):
    """
    Case 1: Upload a valid retail transaction dataset.
    Verifies domain detection, non-destructive cleaning, and accurate capability feasibility.
    """
    csv_content = (
        "transaction_id,date,month,quarter,product_id,product_name,category,city,region,quantity,unit_price,total_sales\n"
        "T001,2026-01-02,January,Q1,P101,Mouse,Electronics,Bhubaneswar,East,1,500,500\n"
        "T002,2026-01-05,January,Q1,P102,Keyboard,Electronics,Kolkata,East,2,900,1800\n"
        "T003,2026-01-08,January,Q1,P201,T-Shirt,Clothing,Mumbai,West,3,400,1200\n"
        "T004,2026-01-11,January,Q1,P202,Jeans,Clothing,Pune,West,4,1200,4800\n"
        "T005,2026-01-14,January,Q1,P301,Rice,Grocery,Bhubaneswar,East,1,60,60\n"
    ).encode("utf-8")

    files = {"file": ("test_case_1_retail.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    assert data["dataset_domain"] == "retail_transaction"
    assert data["summary_metrics"]["cleaned_rows"] == 5
    assert data["registered_in_catalog"] is True

    feasibility = data["feasibility_report"]
    # EDA, product sales, and OLAP must be supported
    assert feasibility["descriptive_statistics_eda"]["status"] == "Supported"
    assert feasibility["product_sales_analysis"]["status"] == "Supported"
    assert feasibility["olap_multidimensional_analysis"]["status"] == "Supported"

    # RFM must be unsupported due to missing customer_id and explain why
    assert feasibility["customer_rfm_segmentation"]["status"] == "Not supported"
    assert "customer_id" in feasibility["customer_rfm_segmentation"]["missing_required"]
    assert "Customer identifier" in feasibility["customer_rfm_segmentation"]["summary"]


# ===========================================================================
# Case 2: Generic Numerical Dataset (No Customer/Transaction IDs)
# ===========================================================================

def test_acceptance_case_2_generic_numerical_dataset(client: TestClient, cleaner: UniversalCleaner):
    """
    Case 2: Generic numerical telemetry dataset with negative temperatures.
    Verifies that system does NOT force dataset into retail workflow and does NOT delete negative values.
    """
    csv_content = (
        "sensor_id,temperature_c,pressure_kpa,humidity_pct,vibration_hz\n"
        "S1,-5.2,101.3,45.0,12.4\n"
        "S2,-12.0,102.1,50.5,15.1\n"
        "S3,0.0,100.8,55.2,11.0\n"
        "S4,18.5,99.4,62.0,14.8\n"
        "S5,25.4,98.9,70.1,19.2\n"
        "S6,32.1,98.2,68.4,18.0\n"
        "S7,-2.4,101.5,49.2,13.5\n"
        "S8,15.0,100.1,58.0,14.2\n"
        "S9,22.0,99.8,61.5,16.0\n"
        "S10,28.5,98.5,65.0,17.5\n"
    ).encode("utf-8")

    files = {"file": ("sensor_telemetry.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    assert data["dataset_domain"] == "generic_tabular"
    # CRITICAL: Negative temperatures and zero readings must NOT be deleted!
    assert data["summary_metrics"]["cleaned_rows"] == 10
    assert data["summary_metrics"]["rows_removed"] == 0

    feasibility = data["feasibility_report"]
    # Correlation and clustering must be supported on numeric features
    assert feasibility["correlation_analysis"]["status"] == "Supported"
    assert feasibility["clustering"]["status"] == "Supported"
    assert feasibility["kmeans_clustering"]["status"] == "Supported"

    # Retail workloads must be unsupported with clear explanations
    assert feasibility["customer_rfm_segmentation"]["status"] == "Not supported"
    assert feasibility["market_basket_apriori"]["status"] == "Not supported"
    assert "Apriori market basket analysis requires transaction-level records" in feasibility["market_basket_apriori"]["summary"]


# ===========================================================================
# Case 3: Missing Values, Duplicates, and Mixed Data Types
# ===========================================================================

def test_acceptance_case_3_missing_duplicates_mixed_types(client: TestClient):
    """
    Case 3: Dataset containing exact duplicates, missing values, and mixed types.
    Verifies deduplication, configurable imputation, and audit logging.
    """
    csv_content = (
        "item_id,item_name,category,rating,stock_count\n"
        "101,Widget A,Hardware,4.5,100\n"
        "101,Widget A,Hardware,4.5,100\n"  # Duplicate row 1
        "102,Widget B,,3.8,50\n"            # Missing category
        "103,Widget C,Hardware,,25\n"       # Missing rating
        "104,Widget D,Software,4.9,\n"      # Missing stock_count
        "104,Widget D,Software,4.9,\n"      # Duplicate row 2
        "105,Widget E,Electronics,4.0,200\n"
    ).encode("utf-8")

    files = {"file": ("mixed_catalog.csv", io.BytesIO(csv_content), "text/csv")}
    data_payload = {
        "remove_exact_duplicates": "true",
        "impute_categorical_strategy": "fill_unknown",
        "impute_numeric_strategy": "median",
    }
    response = client.post("/api/datasets/universal-upload", files=files, data=data_payload)

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    # Initial 7 rows -> 2 duplicates removed -> 5 cleaned rows
    assert data["summary_metrics"]["initial_rows"] == 7
    assert data["summary_metrics"]["cleaned_rows"] == 5
    assert data["summary_metrics"]["rows_removed"] == 2
    assert data["summary_metrics"]["initial_duplicates"] == 2
    assert data["summary_metrics"]["cleaned_duplicates"] == 0

    # Verify cleaning plan was provided
    assert "proposed_steps" in data["cleaning_plan"]
    assert len(data["cleaning_plan"]["proposed_steps"]) >= 4


# ===========================================================================
# Case 4: Dates Present but No Monetary Values
# ===========================================================================

def test_acceptance_case_4_dates_without_monetary_values(client: TestClient):
    """
    Case 4: Website user activity log with dates, sessions, and clicks, but no monetary values.
    Verifies time-series analysis is supported, while RFM explains monetary limitation.
    """
    csv_content = (
        "user_id,session_id,timestamp,page_url,clicks,page_views\n"
        "U101,S001,2026-03-01 09:00:00,/home,5,2\n"
        "U102,S002,2026-03-02 10:15:00,/products,12,6\n"
        "U103,S003,2026-03-03 11:30:00,/checkout,2,1\n"
        "U101,S004,2026-03-04 14:00:00,/contact,3,1\n"
        "U104,S005,2026-03-05 16:45:00,/blog,8,4\n"
    ).encode("utf-8")

    files = {"file": ("web_traffic_logs.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    feasibility = data["feasibility_report"]

    # Time-series analysis must be supported
    assert feasibility["time_series_analysis"]["status"] == "Supported"
    assert "timestamp" in feasibility["time_series_analysis"]["columns_used"]

    # RFM must be supported with limitations or unsupported, noting missing monetary values
    rfm = feasibility["customer_rfm_segmentation"]
    assert rfm["status"] in ["Supported with limitations", "Not supported"]
    assert any("monetary" in m.lower() for m in rfm["missing_required"])


# ===========================================================================
# Case 5: Small Dataset with Too Few Records (< 10 rows)
# ===========================================================================

def test_acceptance_case_5_small_dataset(client: TestClient):
    """
    Case 5: Tiny dataset with only 3 records.
    Verifies that system does not crash, but flags sample size limitations appropriately.
    """
    csv_content = (
        "x1,x2,x3,label\n"
        "1.0,2.0,3.0,A\n"
        "4.0,5.0,6.0,B\n"
        "7.0,8.0,9.0,A\n"
    ).encode("utf-8")

    files = {"file": ("tiny_sample.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["success"] is True
    assert data["summary_metrics"]["cleaned_rows"] == 3

    feasibility = data["feasibility_report"]
    # EDA and correlation should warn about small sample size (< 5 rows)
    assert feasibility["descriptive_statistics_eda"]["status"] == "Supported with limitations"
    assert "small sample size" in feasibility["descriptive_statistics_eda"]["summary"].lower()
    assert feasibility["correlation_analysis"]["status"] == "Supported with limitations"


# ===========================================================================
# Case 6: Invalid or Unsupported Upload
# ===========================================================================

def test_acceptance_case_6_empty_file_rejected(client: TestClient):
    """Case 6A: Completely empty file (0 bytes) rejected with clear HTTP 400 error."""
    files = {"file": ("empty.csv", io.BytesIO(b""), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)
    assert response.status_code == 400
    assert "empty" in response.json()["detail"].lower()


def test_acceptance_case_6_unsupported_format_rejected(client: TestClient):
    """Case 6B: Unsupported file extension (.pdf) rejected with clear error."""
    files = {"file": ("document.pdf", io.BytesIO(b"%PDF-1.4 binary data"), "application/pdf")}
    response = client.post("/api/datasets/universal-upload", files=files)
    assert response.status_code == 400
    assert "unsupported" in response.json()["detail"].lower()


def test_acceptance_case_6_corrupted_non_tabular_rejected(client: TestClient):
    """Case 6C: Corrupted file with no tabular rows rejected gracefully."""
    corrupted_data = b"\x00\x01\x02\x03\x04\xff\xfe random binary garbage without headers"
    files = {"file": ("corrupt.csv", io.BytesIO(corrupted_data), "text/csv")}
    response = client.post("/api/datasets/universal-upload", files=files)
    assert response.status_code == 400
    assert "failed" in response.json()["detail"].lower() or "tabular" in response.json()["detail"].lower()


# ===========================================================================
# Inspection & Feasibility API Endpoints Tests
# ===========================================================================

def test_inspect_endpoint_returns_column_roles_and_preview(client: TestClient):
    """Verifies that POST /api/datasets/inspect returns inferred roles and data preview."""
    csv_content = (
        "order_id,customer_name,country,total_amount,order_status\n"
        "ORD1,Alice,India,1500,completed\n"
        "ORD2,Bob,USA,2400,pending\n"
    ).encode("utf-8")

    files = {"file": ("orders.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/inspect", files=files)

    assert response.status_code == 200
    data = response.json()

    assert data["row_count"] == 2
    assert data["column_count"] == 5
    assert "inferred_roles" in data
    assert data["inferred_roles"]["order_id"]["suggested_role"] == "transaction_identifier"
    assert data["inferred_roles"]["total_amount"]["suggested_role"] == "monetary_measure"
    assert data["inferred_roles"]["country"]["suggested_role"] == "geographic_dimension"


def test_feasibility_endpoint_groups_dashboard_categories(client: TestClient):
    """Verifies that POST /api/datasets/feasibility returns structured feasibility groups."""
    csv_content = (
        "id,feature_1,feature_2,feature_3\n"
        "1,10.5,20.2,30.1\n"
        "2,12.0,22.4,31.5\n"
        "3,14.2,25.1,33.0\n"
        "4,16.8,28.0,35.4\n"
        "5,18.0,30.5,38.0\n"
    ).encode("utf-8")

    files = {"file": ("features.csv", io.BytesIO(csv_content), "text/csv")}
    response = client.post("/api/datasets/feasibility", files=files)

    assert response.status_code == 200
    data = response.json()

    summary = data["feasibility_summary"]
    assert "supported_analyses" in summary
    assert "limited_analyses" in summary
    assert "unsupported_analyses" in summary
    assert "correlation_analysis" in summary["supported_analyses"]
    assert "customer_rfm_segmentation" in summary["unsupported_analyses"]
