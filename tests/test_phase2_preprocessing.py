"""
Phase 2 tests for the offline reference cleaning pipeline (src/preprocessing/pipeline.py).

The application ingests data through src/ingestion; its upload, registry and audit
behaviour is tested in tests/test_ingestion_*.py. This file keeps the unit tests of the
pandas reference implementation that produced the bundled benchmark CSV.
"""

import io
from pathlib import Path
import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.preprocessing.pipeline import PreprocessingPipeline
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
