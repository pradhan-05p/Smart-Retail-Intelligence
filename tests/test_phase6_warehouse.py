"""
Tests for the optional Supabase export (Phase 6 ETL engine, Phase 7 warehouse API).

The per-dataset DuckDB warehouse is the source of truth (see test_ingestion_warehouse.py).
The cloud export is opt-in via ENABLE_CLOUD_EXPORT and has not been verified against a
live Supabase project, so nothing here talks to a real database:
  1. ETL DataFrame preparation (unit tests)
  2. Export preview on a loaded dataset (read-only)
  3. Opt-in gating and NOT_CONFIGURED behaviour (Supabase client mocked)
  4. Status / summary endpoints with a mocked client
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


def test_etl_prepare_df_missing_keys_do_not_become_none_strings(retail_df):
    """Warehouse frames carry missing customer/country as None; they must not export as the text 'None'."""
    df = retail_df.astype({"customer_id": object, "country": object})
    df.loc[0, "customer_id"] = None
    df.loc[1, "country"] = None
    prepped = StarSchemaETL(df, dataset_id="none_test")._prepare_df()
    assert prepped.loc[0, StarSchemaETL.COL_CUSTOMER] == "GUEST"
    assert prepped.loc[1, StarSchemaETL.COL_COUNTRY] == "Unknown"
    assert "None" not in set(prepped[StarSchemaETL.COL_CUSTOMER]) | set(prepped[StarSchemaETL.COL_COUNTRY])


def test_etl_prepare_df_drops_null_dates(retail_df):
    """Verifies rows with unparseable dates are dropped cleanly."""
    df = retail_df.copy()
    df.loc[0, "invoice_date"] = None
    etl = StarSchemaETL(df, dataset_id="null_date_test")
    prepped = etl._prepare_df()
    assert len(prepped) == 4  # one row dropped


def test_etl_preview_endpoint(retail_dataset):
    """The read-only export preview works on an explicitly selected dataset and writes nothing."""
    res = client.get(f"{settings.API_V1_STR}/warehouse/etl/preview", params={"dataset_id": retail_dataset})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["dataset_id"] == retail_dataset
    data = body["data"]
    assert data["preview_mode"] is True
    assert data["unique_products"] == 12
    assert data["unique_countries"] == 8
    assert data["estimated_fact_rows"] == data["source_rows"] > 0
    assert data["cloud_export_enabled"] is False


def test_etl_preview_requires_a_dataset():
    """No silent fallback: the preview refuses to run without a dataset_id."""
    res = client.get(f"{settings.API_V1_STR}/warehouse/etl/preview")
    assert res.status_code == 400
    assert res.json()["code"] == "dataset_not_selected"


def test_etl_run_disabled_by_default(retail_dataset):
    """Cloud export writes are opt-in (ENABLE_CLOUD_EXPORT); by default /etl/run and /migrate return 503."""
    res = client.post(f"{settings.API_V1_STR}/warehouse/etl/run", json={"dataset_id": retail_dataset})
    assert res.status_code == 503
    assert "ENABLE_CLOUD_EXPORT" in res.json()["detail"]
    res = client.post(f"{settings.API_V1_STR}/warehouse/migrate", json={"confirm": True})
    assert res.status_code == 503


def test_etl_run_not_configured(retail_dataset, monkeypatch):
    """With export enabled but no Supabase client, the run reports NOT_CONFIGURED instead of failing."""
    monkeypatch.setattr(settings, "ENABLE_CLOUD_EXPORT", True)
    with patch("src.warehouse.etl_engine.get_supabase_client", return_value=None):
        res = client.post(f"{settings.API_V1_STR}/warehouse/etl/run", json={"dataset_id": retail_dataset})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "not_configured"
    assert body["data"]["status"] == "NOT_CONFIGURED"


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
