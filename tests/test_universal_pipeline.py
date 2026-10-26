"""
Capability feasibility and stateless inspection of arbitrary tabular uploads.

The former ``/api/datasets/universal-upload`` endpoint (and its UniversalCleaner) was
replaced by the ingestion pipeline (``/api/datasets/uploads`` + ``/ingest``; see the
``test_ingestion_*`` modules for parsing, cleaning, duplicate handling and invalid
uploads). The stateless profiling endpoints ``/api/datasets/inspect`` and
``/api/datasets/feasibility`` remain and are verified here on the original acceptance
datasets:

1. Valid retail transaction dataset (no customer column)
2. Generic numerical dataset with no customer or transaction identifiers
4. Dataset with dates but no monetary values
5. Small dataset with too few records for reliable analysis
6. Invalid uploads to the stateless endpoints (empty, unsupported extension)
"""

import io

import pytest
from fastapi.testclient import TestClient

from src.app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def _feasibility(client: TestClient, filename: str, content: bytes):
    files = {"file": (filename, io.BytesIO(content), "text/csv")}
    response = client.post("/api/datasets/feasibility", files=files)
    assert response.status_code == 200, response.text
    return response.json()


# ===========================================================================
# Case 1: Valid Retail Transaction Dataset
# ===========================================================================

def test_feasibility_case_1_retail_transaction_dataset(client: TestClient):
    """EDA, product sales and OLAP are feasible; RFM is not (no customer id) and says why."""
    csv_content = (
        "transaction_id,date,month,quarter,product_id,product_name,category,city,region,quantity,unit_price,total_sales\n"
        "T001,2026-01-02,January,Q1,P101,Mouse,Electronics,Bhubaneswar,East,1,500,500\n"
        "T002,2026-01-05,January,Q1,P102,Keyboard,Electronics,Kolkata,East,2,900,1800\n"
        "T003,2026-01-08,January,Q1,P201,T-Shirt,Clothing,Mumbai,West,3,400,1200\n"
        "T004,2026-01-11,January,Q1,P202,Jeans,Clothing,Pune,West,4,1200,4800\n"
        "T005,2026-01-14,January,Q1,P301,Rice,Grocery,Bhubaneswar,East,1,60,60\n"
    ).encode("utf-8")

    data = _feasibility(client, "test_case_1_retail.csv", csv_content)
    assert data["row_count"] == 5
    feasibility = data["feasibility_report"]
    assert feasibility["descriptive_statistics_eda"]["status"] == "Supported"
    assert feasibility["product_sales_analysis"]["status"] == "Supported"
    assert feasibility["olap_multidimensional_analysis"]["status"] == "Supported"

    assert feasibility["customer_rfm_segmentation"]["status"] == "Not supported"
    assert "customer_id" in feasibility["customer_rfm_segmentation"]["missing_required"]
    assert "Customer identifier" in feasibility["customer_rfm_segmentation"]["summary"]


# ===========================================================================
# Case 2: Generic Numerical Dataset (No Customer/Transaction IDs)
# ===========================================================================

def test_feasibility_case_2_generic_numerical_dataset(client: TestClient):
    """Numeric telemetry is not forced into the retail workflow."""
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

    data = _feasibility(client, "sensor_telemetry.csv", csv_content)
    assert data["row_count"] == 10  # negative and zero readings are not dropped
    feasibility = data["feasibility_report"]
    assert feasibility["correlation_analysis"]["status"] == "Supported"
    assert feasibility["clustering"]["status"] == "Supported"
    assert feasibility["kmeans_clustering"]["status"] == "Supported"

    assert feasibility["customer_rfm_segmentation"]["status"] == "Not supported"
    assert feasibility["market_basket_apriori"]["status"] == "Not supported"
    assert "Apriori market basket analysis requires transaction-level records" in \
        feasibility["market_basket_apriori"]["summary"]


# ===========================================================================
# Case 4: Dates Present but No Monetary Values
# ===========================================================================

def test_feasibility_case_4_dates_without_monetary_values(client: TestClient):
    """Time-series analysis is feasible; RFM reports the missing monetary value."""
    csv_content = (
        "user_id,session_id,timestamp,page_url,clicks,page_views\n"
        "U101,S001,2026-03-01 09:00:00,/home,5,2\n"
        "U102,S002,2026-03-02 10:15:00,/products,12,6\n"
        "U103,S003,2026-03-03 11:30:00,/checkout,2,1\n"
        "U101,S004,2026-03-04 14:00:00,/contact,3,1\n"
        "U104,S005,2026-03-05 16:45:00,/blog,8,4\n"
    ).encode("utf-8")

    feasibility = _feasibility(client, "web_traffic_logs.csv", csv_content)["feasibility_report"]
    assert feasibility["time_series_analysis"]["status"] == "Supported"
    assert "timestamp" in feasibility["time_series_analysis"]["columns_used"]

    rfm = feasibility["customer_rfm_segmentation"]
    assert rfm["status"] in ["Supported with limitations", "Not supported"]
    assert any("monetary" in m.lower() for m in rfm["missing_required"])


# ===========================================================================
# Case 5: Small Dataset with Too Few Records (< 5 rows)
# ===========================================================================

def test_feasibility_case_5_small_dataset(client: TestClient):
    """A 3-row file does not crash and is flagged as a small sample."""
    csv_content = (
        "x1,x2,x3,label\n"
        "1.0,2.0,3.0,A\n"
        "4.0,5.0,6.0,B\n"
        "7.0,8.0,9.0,A\n"
    ).encode("utf-8")

    data = _feasibility(client, "tiny_sample.csv", csv_content)
    assert data["row_count"] == 3
    feasibility = data["feasibility_report"]
    assert feasibility["descriptive_statistics_eda"]["status"] == "Supported with limitations"
    assert "small sample size" in feasibility["descriptive_statistics_eda"]["summary"].lower()
    assert feasibility["correlation_analysis"]["status"] == "Supported with limitations"


# ===========================================================================
# Case 6: Invalid uploads to the stateless endpoints
# ===========================================================================

@pytest.mark.parametrize("endpoint", ["/api/datasets/feasibility", "/api/datasets/inspect"])
def test_stateless_endpoints_reject_empty_and_unsupported_files(client: TestClient, endpoint):
    empty = client.post(endpoint, files={"file": ("empty.csv", io.BytesIO(b""), "text/csv")})
    assert empty.status_code == 400
    assert "empty" in empty.json()["detail"].lower()

    pdf = client.post(endpoint, files={"file": ("document.pdf", io.BytesIO(b"%PDF-1.4 binary"), "application/pdf")})
    assert pdf.status_code == 400
    assert "unsupported" in pdf.json()["detail"].lower()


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
