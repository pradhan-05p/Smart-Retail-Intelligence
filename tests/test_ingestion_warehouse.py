"""
Star-schema warehouse: keys, constraints, grain, lineage, deterministic dimension
attributes and analytics consumption of the published version.
"""

import shutil
from decimal import Decimal

import duckdb
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.analytics.dataset_resolver import DatasetResolver
from src.app.main import app
from src.ingestion import ids
from src.ingestion.errors import DatasetNotReady
from src.ingestion.service import get_ingestion_service
from tests.conftest import ingest, upload_and_ingest, upload_csv

client = TestClient(app)


def _sql(dataset_id, sql):
    con = get_ingestion_service().open_warehouse(dataset_id)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_row_counts_keys_and_referential_integrity(retail_dataset):
    audit = client.get(f"/api/datasets/{retail_dataset}/audit").json()["manifest"]
    loaded = audit["counts"]["rows_loaded"]
    assert _sql(retail_dataset, "SELECT count(*) FROM fact_sales") == [(loaded,)]
    # Surrogate keys are unique and contiguous; natural keys are unique.
    for table, key, natural in (("dim_product", "product_key", "stock_code"),
                                ("dim_geography", "geography_key", "country"),
                                ("dim_customer", "customer_key", "customer_id")):
        n, n_key, n_nat, lo, hi = _sql(retail_dataset, f"""
            SELECT count(*), count(DISTINCT {key}), count(DISTINCT {natural}) + count(*) FILTER (WHERE {natural} IS NULL),
                   min({key}) FILTER (WHERE {key} > 0), max({key}) FROM {table}""")[0]
        assert n == n_key == n_nat, table
        assert lo == 1 and hi == n - (1 if _sql(retail_dataset, f"SELECT count(*) FROM {table} WHERE {key} = 0")[0][0] else 0)
    for dim, key in (("dim_date", "date_key"), ("dim_product", "product_key"),
                     ("dim_customer", "customer_key"), ("dim_geography", "geography_key")):
        orphans = _sql(retail_dataset, f"SELECT count(*) FROM fact_sales f LEFT JOIN {dim} d USING ({key}) WHERE d.{key} IS NULL")
        assert orphans == [(0,)], dim
    assert all(c["passed"] for c in audit["verification"])


def test_constraints_are_enforced_by_the_database(retail_dataset, tmp_path):
    copy = tmp_path / "copy.duckdb"
    shutil.copy(get_ingestion_service().resolve_ready(retail_dataset).path, copy)
    con = duckdb.connect(str(copy))
    try:
        with pytest.raises(duckdb.ConstraintException):
            con.execute("""INSERT INTO fact_sales VALUES (999999999, 999999999, 1, 'X', 19000101, 1, 0, 1,
                           TIMESTAMP '1900-01-01 00:00:00', 1, 1, 1, NULL, NULL, FALSE)""")
        with pytest.raises(duckdb.ConstraintException):
            con.execute("INSERT INTO dim_product SELECT 99999, stock_code, NULL, 0, NULL, FALSE FROM dim_product LIMIT 1")
        with pytest.raises(duckdb.ConstraintException):
            con.execute("INSERT INTO dim_customer VALUES (99999, NULL, 'x', FALSE)")
    finally:
        con.close()


def test_fact_grain_lineage_and_consistency(retail_dataset):
    assert _sql(retail_dataset, """
        SELECT count(*) = count(DISTINCT source_record_no) FROM fact_sales""") == [(True,)]
    assert _sql(retail_dataset, """
        SELECT count(*) FROM audit_row_outcome o FULL OUTER JOIN fact_sales f ON f.source_record_no = o.record_no
        WHERE (o.outcome = 'loaded') IS DISTINCT FROM (f.sales_key IS NOT NULL)""") == [(0,)]
    assert _sql(retail_dataset, """
        SELECT count(*) FROM fact_sales
        WHERE date_key <> CAST(strftime(invoice_date, '%Y%m%d') AS INTEGER)
           OR total_revenue <> CAST(CAST(quantity AS DECIMAL(38,4)) * CAST(unit_price AS DECIMAL(38,6)) AS DECIMAL(18,6))
           OR is_cancellation <> (upper(invoice_no) LIKE 'C%')""") == [(0,)]
    meta = dict(_sql(retail_dataset, "SELECT key, value FROM meta_dataset"))
    assert meta["dataset_id"] == retail_dataset and meta["schema_version"] == "1"


def test_calendar_dimension_is_continuous_and_derived(retail_dataset):
    rows = _sql(retail_dataset, """
        SELECT count(*), min(full_date), max(full_date), count(*) FILTER (WHERE has_sales),
               bool_and(date_key = year * 10000 + month * 100 + day),
               bool_and(quarter = ((month - 1) // 3) + 1),
               bool_and(is_weekend = (iso_day_of_week IN (6, 7)))
        FROM dim_date""")[0]
    n, lo, hi, with_sales, keys_ok, quarters_ok, weekend_ok = rows
    assert n == (hi - lo).days + 1
    assert with_sales == _sql(retail_dataset, "SELECT count(DISTINCT CAST(invoice_date AS DATE)) FROM fact_sales")[0][0]
    assert keys_ok and quarters_ok and weekend_ok


DESCRIPTION_CSV = """Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country
1,A,X,1,2011-01-01 10:00:00,1,1,UK
2,A,X,1,2011-01-02 10:00:00,1,1,UK
3,A,Y,1,2011-01-03 10:00:00,1,1,UK
4,A,Y,1,2011-01-04 10:00:00,1,1,UK
5,B,Q,1,2011-01-05 10:00:00,1,1,UK
6,B,P,1,2011-01-05 10:00:00,1,1,UK
7,C,Z,1,2011-01-06 10:00:00,1,1,UK
8,C,Z,1,2011-01-07 10:00:00,1,1,UK
9,C,Z,1,2011-01-08 10:00:00,1,1,UK
10,C,W,1,2011-01-09 10:00:00,1,1,UK
11,D,,1,2011-01-10 10:00:00,1,,
"""


def test_product_description_resolution_is_deterministic():
    dataset_id, _, _ = upload_and_ingest(client, DESCRIPTION_CSV, "descriptions.csv")
    products = dict(_sql(dataset_id, "SELECT stock_code, product_description FROM dim_product"))
    assert products == {
        "A": "Y",     # tie on count (2 vs 2) -> most recently used
        "B": "P",     # tie on count and recency -> lexicographically smallest
        "C": "Z",     # most frequent
        "D": None,    # no non-empty description: nothing invented
    }
    variants = dict(_sql(dataset_id, "SELECT stock_code, description_variants FROM dim_product"))
    assert variants == {"A": 2, "B": 2, "C": 2, "D": 0}
    # Line-level descriptions are kept exactly as supplied.
    assert _sql(dataset_id, "SELECT count(DISTINCT line_description) FROM fact_sales") == [(6,)]
    unknown = _sql(dataset_id, """
        SELECT g.country, g.country_name, c.customer_id FROM fact_sales f
        JOIN dim_geography g USING (geography_key) JOIN dim_customer c USING (customer_key)
        WHERE f.invoice_no = '11'""")
    assert unknown == [(None, "Unknown", None)]


def test_analytics_frame_comes_from_the_published_warehouse(retail_dataset):
    df, meta = DatasetResolver.resolve_dataset(retail_dataset)
    assert meta["dataset_id"] == retail_dataset and meta["source"] == "warehouse"
    assert len(df) == _sql(retail_dataset, "SELECT count(*) FROM fact_sales")[0][0]
    assert pd.api.types.is_datetime64_any_dtype(df["invoice_date"])
    assert df["stock_code"].map(type).eq(str).all()
    assert "0042A" in set(df["stock_code"])
    # Missing customers are real missing values, never placeholder identities.
    assert df["customer_id"].isna().any()
    assert not df["customer_id"].dropna().str.upper().str.startswith("GUEST").any()
    m = meta["column_mappings"]
    assert m["revenue_col"] == "total_revenue" and m["unit_price_col"] == "unit_price"
    assert round(df["total_revenue"].sum(), 2) == round(float(_sql(retail_dataset, "SELECT sum(total_revenue) FROM fact_sales")[0][0]), 2)


def test_reload_publishes_new_version_and_removes_old_file():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price\n"
           "1,A,1,2011-01-01 10:00:00,1.0\nC2,A,-1,2011-01-02 10:00:00,1.0\n3,B,2,2011-01-03 10:00:00,2.0\n")
    dataset_id, _, audit = upload_and_ingest(client, csv, "reload.csv")
    assert audit["manifest"]["counts"]["rows_loaded"] == 3
    staged = client.get(f"/api/datasets/{dataset_id}/inspection").json()
    ingest(client, dataset_id, inspection=staged["inspection"], apply_cleaning=True)
    wdir = ids.dataset_dir(dataset_id) / "warehouse"
    assert sorted(p.name for p in wdir.iterdir()) == ["v2.duckdb"]
    assert _sql(dataset_id, "SELECT count(*) FROM fact_sales") == [(2,)]
    overview = client.get("/api/analytics/eda/overview", params={"dataset_id": dataset_id}).json()["data"]
    assert overview["total_transactions"] == 2  # analytics cache was invalidated on publish


def test_warehouse_ownership_is_verified(retail_dataset, monkeypatch):
    other_id, _, _ = upload_and_ingest(client, DESCRIPTION_CSV, "owner_check.csv")
    svc = get_ingestion_service()
    real = svc.resolve_ready

    def misrouted(dataset_id):
        ready = real(dataset_id)
        if dataset_id == other_id:
            ready.path = real(retail_dataset).path
        return ready

    monkeypatch.setattr(svc, "resolve_ready", misrouted)
    with pytest.raises(DatasetNotReady):
        svc.open_warehouse(other_id)
