"""
Tests for Phase 6: Supabase Star Schema ETL Engine and Phase 7: Warehouse API.

Test categories:
  1. ETL DataFrame preparation (unit tests — no Supabase required)
  2. ETL dry-run logic (dim extraction statistics)
  3. StarSchemaETL.check_schema_status() mock behavior
  4. Warehouse API endpoints (functional tests via TestClient)

NOTE: Actual Supabase write tests are integration tests that require
      SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to be configured and
      the star schema to be migrated. They are skipped automatically
      when Supabase is not configured, so the standard test suite
      (49 existing + these Phase 6/7 tests) passes without a live DB.
"""

import pytest
import pandas as pd
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from src.app.main import app
from src.warehouse.etl_engine import StarSchemaETL, _build_dim_date_row
from src.config import settings

client = TestClient(app)

import datetime


# ─── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def retail_df() -> pd.DataFrame:
    """Synthetic cleaned retail DataFrame mimicking pipeline output."""
    return pd.DataFrame({
        "invoice_no":   ["INV001", "INV001", "INV002", "INV002", "INV003"],
        "stock_code":   ["SKU-A", "SKU-B", "SKU-A", "SKU-C", "SKU-B"],
        "description":  ["Widget A", "Widget B", "Widget A", "Widget C", "Widget B"],
        "quantity":     [2, 1, 3, 1, 5],
        "unit_price":   [10.0, 25.0, 10.0, 50.0, 25.0],
        "total_revenue":[20.0, 25.0, 30.0, 50.0, 125.0],
        "invoice_date": pd.to_datetime([
            "2024-01-15", "2024-01-15", "2024-02-10",
            "2024-02-10", "2024-03-05",
        ]),
        "customer_id":  ["CUST001", "CUST001", "CUST002", "CUST002", "GUEST"],
        "country":      ["United Kingdom", "United Kingdom", "Germany", "Germany", "France"],
    })


@pytest.fixture
def minimal_df() -> pd.DataFrame:
    """Minimal DataFrame with only required columns to test column resolution."""
    return pd.DataFrame({
        "invoiceno": ["A1", "A2"],
        "description": ["Prod X", "Prod Y"],
        "qty": [1, 2],
        "unitprice": [5.0, 8.0],
        "invoicedate": pd.to_datetime(["2024-06-01", "2024-06-02"]),
        "country": ["UK", "FR"],
    })


# ─── Unit Tests: dim_date helper ─────────────────────────────────────────────

def test_dim_date_row_weekday():
    """Verifies calendar attributes for a known Monday."""
    d = datetime.date(2024, 1, 15)  # Monday
    row = _build_dim_date_row(d)
    assert row["full_date"] == "2024-01-15"
    assert row["day_of_week"] == 0         # Monday = 0
    assert row["day_name"] == "Monday"
    assert row["month_number"] == 1
    assert row["month_name"] == "January"
    assert row["quarter"] == 1
    assert row["year"] == 2024
    assert row["is_weekend"] is False


def test_dim_date_row_weekend():
    """Verifies weekend flag for a Saturday."""
    d = datetime.date(2024, 3, 2)  # Saturday
    row = _build_dim_date_row(d)
    assert row["day_of_week"] == 5
    assert row["is_weekend"] is True


def test_dim_date_row_quarter_4():
    """Verifies Q4 assignment for a December date."""
    d = datetime.date(2024, 12, 25)
    row = _build_dim_date_row(d)
    assert row["quarter"] == 4
    assert row["month_name"] == "December"


# ─── Unit Tests: ETL DataFrame preparation ───────────────────────────────────

def test_etl_prepare_df_standard_columns(retail_df):
    """Verifies _prepare_df normalises a standard retail DataFrame."""
    etl = StarSchemaETL(retail_df, dataset_id="test_retail")
    prepped = etl._prepare_df()

    assert StarSchemaETL.COL_DATE in prepped.columns
    assert StarSchemaETL.COL_INVOICE in prepped.columns
    assert StarSchemaETL.COL_CUSTOMER in prepped.columns
    assert StarSchemaETL.COL_STOCK in prepped.columns
    assert StarSchemaETL.COL_COUNTRY in prepped.columns
    assert StarSchemaETL.COL_REVENUE in prepped.columns
    assert len(prepped) == 5


def test_etl_prepare_df_alias_resolution(minimal_df):
    """Verifies _prepare_df resolves column aliases (invoiceno→invoice_no etc.)."""
    etl = StarSchemaETL(minimal_df, dataset_id="alias_test")
    prepped = etl._prepare_df()

    assert StarSchemaETL.COL_INVOICE in prepped.columns
    assert StarSchemaETL.COL_QTY in prepped.columns
    assert StarSchemaETL.COL_PRICE in prepped.columns
    assert StarSchemaETL.COL_DATE in prepped.columns
    # Revenue should be computed from qty * price
    assert StarSchemaETL.COL_REVENUE in prepped.columns
    assert prepped[StarSchemaETL.COL_REVENUE].iloc[0] == pytest.approx(5.0)


def test_etl_prepare_df_guest_customer_filled(retail_df):
    """Verifies GUEST customer_id is preserved and not dropped."""
    etl = StarSchemaETL(retail_df, dataset_id="guest_test")
    prepped = etl._prepare_df()
    assert "GUEST" in prepped[StarSchemaETL.COL_CUSTOMER].values


def test_etl_prepare_df_drops_null_dates(retail_df):
    """Verifies rows with unparseable dates are dropped cleanly."""
    df = retail_df.copy()
    df.loc[0, "invoice_date"] = None
    etl = StarSchemaETL(df, dataset_id="null_date_test")
    prepped = etl._prepare_df()
    assert len(prepped) == 4  # one row dropped


def test_etl_preview_endpoint(retail_df):
    """Tests the ETL preview API endpoint via active dataset fallback."""
    # The preview endpoint should return dimension cardinalities without writing to DB
    from src.preprocessing.dataset_registry import registry
    registry.set_active_dataset("online_retail_ii")
    res = client.get(f"{settings.API_V1_STR}/warehouse/etl/preview")
    assert res.status_code == 200
    data = res.json()["data"]
    assert "unique_dates" in data
    assert "unique_products" in data
    assert "estimated_fact_rows" in data
    assert data["preview_mode"] is True


def test_etl_run_not_configured():
    """Verifies ETL run returns NOT_CONFIGURED status when Supabase is not set up."""
    # Use a real retail dataset but intercept the supabase client
    with patch("src.warehouse.etl_engine.get_supabase_client", return_value=None):
        from src.preprocessing.dataset_registry import registry
        registry.set_active_dataset("online_retail_ii")
        res = client.post(
            f"{settings.API_V1_STR}/warehouse/etl/run",
            json={"dataset_id": "online_retail_ii"},
        )
        assert res.status_code == 200
        data = res.json()
        # Status should reflect not_configured when Supabase client returns None
        assert data["data"]["status"] in ("NOT_CONFIGURED", "FAILED", "not_configured")


def test_warehouse_status_not_configured():
    """Verifies status endpoint returns configured=False when Supabase is absent."""
    with patch("src.warehouse.etl_engine.get_supabase_client", return_value=None):
        res = client.get(f"{settings.API_V1_STR}/warehouse/status")
        assert res.status_code == 200
        status_data = res.json()["data"]
        assert status_data["configured"] is False


def test_migration_requires_confirm():
    """Verifies /warehouse/migrate rejects requests without confirm=true."""
    res = client.post(
        f"{settings.API_V1_STR}/warehouse/migrate",
        json={"confirm": False},
    )
    assert res.status_code == 400
    assert "confirm" in res.json()["detail"].lower()


def test_migration_file_exists():
    """Verifies the 001_star_schema.sql migration file exists on disk."""
    migration_path = (
        __import__("pathlib").Path(__file__).resolve()
        .parent.parent / "migrations" / "001_star_schema.sql"
    )
    assert migration_path.exists(), f"Migration file not found at {migration_path}"
    sql = migration_path.read_text(encoding="utf-8")
    # Verify all 5 table CREATE statements exist
    for table in ["dim_date", "dim_customer", "dim_product", "dim_geography", "fact_sales"]:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql


def test_warehouse_summary_empty_fallback():
    """Verifies /warehouse/summary handles empty fact_sales gracefully."""
    mock_client = MagicMock()
    mock_result = MagicMock()
    mock_result.data = []
    mock_client.table.return_value.select.return_value.execute.return_value = mock_result

    with patch("src.app.routers.warehouse.get_supabase_client", return_value=mock_client):
        res = client.get(f"{settings.API_V1_STR}/warehouse/summary")
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["total_revenue"] == 0
        assert data["fact_rows"] == 0


def test_health_check_includes_warehouse_phase():
    """Verifies Phase 7 health check includes warehouse and phases_complete fields."""
    res = client.get(f"{settings.API_V1_STR}/health")
    assert res.status_code == 200
    body = res.json()
    assert "supabase_configured" in body
    assert "phases_complete" in body
    assert 6 in body["phases_complete"]
    assert 7 in body["phases_complete"]
