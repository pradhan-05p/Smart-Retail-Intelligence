"""
Validation, cleaning and audit semantics on a small file with known defects.

Expected outcomes are derived by hand from the fixture below, so the assertions are
independent of the implementation.
"""

import io
from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.ingestion.service import get_ingestion_service
from src.preprocessing.pipeline import PreprocessingPipeline
from tests.conftest import ingest, upload_and_ingest, upload_csv

client = TestClient(app)

DEFECTS_CSV = """Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country,TotalRevenue,Year,Month
536365,85123A,"WHITE HANGING HEART, T-LIGHT",6,2010-12-01 08:26:00,2.55,17850.0,United Kingdom,15.30,2010,12
536365,071053,WHITE METAL LANTERN,6,2010-12-01 08:26:00,3.39,17850.0,United Kingdom,20.34,2010,12
536365,071053,WHITE METAL LANTERN,6,2010-12-01 08:26:00,3.39,17850.0,United Kingdom,20.34,2010,12
C536379,D,Discount,-1,2010-12-01 09:41:00,27.50,14527,United Kingdom,-27.50,2010,12
536380,22423,REGENCY CAKESTAND,2,2010-12-01 09:45:00,12.75,,France,25.50,2010,12
536381,22423,REGENCY CAKESTAND,1,31/12/2010,12.75,12583,France,12.75,2010,12
536382,22423,REGENCY CAKESTAND,abc,2010-12-02 10:00:00,12.75,12583,France,0,2010,12
536383,,MISSING CODE,1,2010-12-02 10:05:00,1.00,12583,France,1.00,2010,12
536384,84879,BIRD ORNAMENT,0,2010-12-02 11:00:00,1.69,12583,Germany,0,2010,12
536385,84879,BIRD ORNAMENT,4,2010-12-02 11:00:00,0,12583,Germany,0,2010,12
536386,84879,BIRD ORNAMENT,4,2010-12-03 12:00:00,1.69,12583,Germany,9.99,2011,12
536387,POST,POSTAGE,1,2010-12-03 12:30:00,18.00,12583,Germany,18.00,2010,12
,22423,NO INVOICE,1,2010-12-03 12:40:00,12.75,12583,France,12.75,2010,12
536388,22423,REGENCY CAKESTAND,1,2010-12-03 13:00:00,12.75,12583,France,,2010,12
"""


@pytest.fixture(scope="module")
def defects():
    staged = upload_csv(client, DEFECTS_CSV, "defects.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=staged["inspection"], date_format="iso")
    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()
    return {"id": dataset_id, "staged": staged, "audit": audit}


def _sql(dataset_id, sql):
    con = get_ingestion_service().open_warehouse(dataset_id)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _counts(items):
    return {i["code"]: i["count"] for i in items}


def test_rejections_are_mutually_exclusive_and_reconcile(defects):
    m = defects["audit"]["manifest"]
    c = m["counts"]
    assert c["records_read"] == 14
    assert _counts(m["rejections"]) == {
        "missing_invoice_no": 1, "missing_stock_code": 1, "invalid_invoice_date": 1, "invalid_quantity": 1,
    }
    assert c["rows_rejected"] == 4 == sum(r["count"] for r in m["rejections"])
    assert c["rows_excluded"] == 0
    assert c["rows_loaded"] == 10
    assert c["reconciles"] is True
    assert c["records_read"] == c["rows_rejected"] + c["rows_excluded"] + c["rows_loaded"]
    # Overlapping per-check counts are reported separately and never summed into the total.
    assert m["rejection_checks"]["invalid_invoice_date"] == 1
    assert m["rejection_checks"]["invalid_quantity"] == 1


def test_quality_warnings_overlap(defects):
    w = _counts(defects["audit"]["manifest"]["warnings"])
    assert w["cancellation"] == 1
    assert w["non_positive_quantity"] == 2          # C536379 (-1) and 536384 (0)
    assert w["non_positive_unit_price"] == 1
    assert w["missing_customer_id"] == 1
    assert w["duplicate_line"] == 1
    assert w["service_code"] == 2                   # D and POST
    assert w["revenue_mismatch"] == 1               # 536386: 4 x 1.69 = 6.76 vs supplied 9.99
    assert w["calendar_mismatch"] == 1              # 536386: supplied year 2011


def test_identifiers_preserved_and_customer_ids_normalised(defects):
    rows = _sql(defects["id"], """
        SELECT f.invoice_no, p.stock_code, c.customer_id FROM fact_sales f
        JOIN dim_product p USING (product_key) JOIN dim_customer c USING (customer_key)
        ORDER BY f.source_record_no""")
    assert rows[0] == ("536365", "85123A", "17850")
    assert rows[1] == ("536365", "071053", "17850")       # leading zero kept
    assert ("C536379", "D", "14527") in rows
    assert all(cust != "17850.0" for _, _, cust in rows)
    step = next(t for t in defects["audit"]["manifest"]["transformations"] if t["code"] == "customer_id_float_suffix")
    assert step["values_changed"] == 3


def test_missing_customer_uses_unknown_member_without_inventing_identity(defects):
    unknown = _sql(defects["id"], "SELECT customer_key, customer_id, is_unknown FROM dim_customer WHERE is_unknown")
    assert unknown == [(0, None, True)]
    missing = _sql(defects["id"], """
        SELECT f.invoice_no FROM fact_sales f WHERE f.customer_key = 0""")
    assert missing == [("536380",)]
    labels = _sql(defects["id"], "SELECT customer_id FROM dim_customer WHERE customer_id ILIKE '%guest%'")
    assert labels == []


def test_revenue_derived_and_reconciled(defects):
    m = defects["audit"]["manifest"]
    rc = m["revenue_check"]
    assert rc["rows_compared"] == 9                 # 536388 has no supplied revenue
    assert rc["mismatches"] == 1
    row = _sql(defects["id"], "SELECT total_revenue, supplied_revenue FROM fact_sales WHERE invoice_no = '536388'")
    assert row == [(Decimal("12.750000"), None)]
    total = _sql(defects["id"], "SELECT sum(total_revenue) FROM fact_sales")[0][0]
    expected = (Decimal("6") * Decimal("2.55") + 2 * Decimal("6") * Decimal("3.39") - Decimal("27.50")
                + 2 * Decimal("12.75") + 0 + 0 + 4 * Decimal("1.69") + Decimal("18") + Decimal("12.75"))
    assert total == expected
    assert Decimal(m["profiles"]["warehouse"]["total_revenue"]) == expected


def test_calendar_checks_compare_supplied_attributes(defects):
    checks = {c["role"]: c for c in defects["audit"]["manifest"]["calendar_checks"]}
    assert checks["year"]["rows_compared"] == 10 and checks["year"]["mismatches"] == 1
    assert checks["year"]["examples"][0]["supplied"] == "2011"
    assert checks["month"]["mismatches"] == 0


def test_every_record_has_exactly_one_outcome(defects):
    rows = _sql(defects["id"], "SELECT count(*), count(DISTINCT record_no), min(record_no), max(record_no) FROM audit_row_outcome")
    assert rows == [(14, 14, 1, 14)]
    outcome = dict(_sql(defects["id"], "SELECT record_no, coalesce(reason, outcome) FROM audit_row_outcome"))
    assert outcome[6] == "invalid_invoice_date"
    assert outcome[7] == "invalid_quantity"
    assert outcome[8] == "missing_stock_code"
    assert outcome[13] == "missing_invoice_no"
    assert sum(1 for v in outcome.values() if v == "loaded") == 10


def test_issue_samples_show_raw_values(defects):
    res = client.get(f"/api/datasets/{defects['id']}/issues", params={"kind": "rejected", "code": "invalid_quantity"})
    assert res.status_code == 200
    body = res.json()
    assert body["columns"][:4] == ["Invoice", "StockCode", "Description", "Quantity"]
    assert body["samples"][0]["values"][3] == "abc"
    assert body["samples"][0]["line_no"] == 8


def test_before_after_figures_match_independent_computation(defects):
    m = defects["audit"]["manifest"]
    raw_df = pd.read_csv(io.StringIO(DEFECTS_CSV), dtype=str, keep_default_na=False)
    raw = m["profiles"]["raw"]
    assert raw["rows"] == len(raw_df)
    assert raw["exact_duplicate_records"] == int(raw_df.duplicated().sum())
    assert raw["unique_customers"] == raw_df.loc[raw_df["Customer ID"] != "", "Customer ID"].nunique()
    assert raw["null_counts_by_column"]["TotalRevenue"] == int((raw_df["TotalRevenue"] == "").sum())
    assert raw["column_count"] == raw_df.shape[1]

    wh = m["profiles"]["warehouse"]
    facts = _sql(defects["id"], """
        SELECT count(*), count(DISTINCT invoice_no), count(DISTINCT product_key), sum(quantity),
               count(*) FILTER (WHERE is_cancellation)
        FROM fact_sales""")[0]
    assert (wh["rows"], wh["unique_invoices"], wh["unique_products"]) == (facts[0], facts[1], facts[2])
    assert Decimal(wh["total_quantity"]) == facts[3]
    assert wh["cancellations"] == facts[4]
    cleaned = m["profiles"]["cleaned"]
    for key in ("rows", "unique_invoices", "unique_products", "unique_customers", "date_min", "date_max"):
        assert cleaned[key] == wh[key], key
    assert all(check["passed"] for check in m["verification"])


def test_cleaning_enabled_creates_new_version_with_sequential_attribution(defects):
    dataset_id = defects["id"]
    preview = {r["code"]: r["rows_removed"] for r in defects["audit"]["manifest"]["cleaning"]["preview_if_applied"]}
    ingest(client, dataset_id, inspection=defects["staged"]["inspection"], date_format="iso", apply_cleaning=True)
    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()
    assert audit["version"] == 2
    m = audit["manifest"]
    assert m["cleaning"]["applied"] is True
    removed = {r["code"]: r["rows_removed"] for r in m["cleaning"]["rules"] if r["enabled"]}
    assert removed == {
        "remove_missing_customer_id": 1, "remove_missing_description": 0, "remove_cancellations": 1,
        "remove_non_positive_quantity": 1, "remove_non_positive_unit_price": 1, "remove_duplicate_lines": 1,
    }
    # The preview recorded while cleaning was off predicted exactly these removals.
    assert {k: preview[k] for k in removed} == removed
    c = m["counts"]
    assert (c["records_read"], c["rows_rejected"], c["rows_excluded"], c["rows_loaded"]) == (14, 4, 5, 5)
    steps = [s for s in m["transformations"] if s["code"].startswith("cleaning:")]
    assert sum(s["rows_removed"] for s in steps) == 5
    assert steps[0]["rows_in"] == 10 and steps[-1]["rows_out"] == 5
    versions = client.get(f"/api/datasets/{dataset_id}").json()["versions"]
    assert [v["status"] for v in versions] == ["superseded", "ready"]


def test_missing_required_columns_cannot_be_loaded():
    csv = "Invoice,StockCode,InvoiceDate,Price\n1,A,2011-01-01 10:00:00,1.0\n"
    staged = upload_csv(client, csv, "no_quantity.csv")
    assert "quantity" in staged["inspection"]["mapping"]["unmapped_required"]
    dataset_id = staged["dataset"]["dataset_id"]
    res = client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": staged["inspection"]["mapping"]["suggested"]})
    assert res.status_code == 422
    assert res.json()["code"] == "missing_required_roles"
    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert detail["status"] == "uploaded" and detail["selectable"] is False and detail["versions"] == []


def test_mapping_rejects_unknown_columns_and_double_use():
    csv = "Invoice,StockCode,Quantity,InvoiceDate,Price\n1,A,1,2011-01-01 10:00:00,1.0\n"
    staged = upload_csv(client, csv, "mapping_errors.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    base = dict(staged["inspection"]["mapping"]["suggested"])
    bad_col = {**base, "country": "Nope"}
    assert client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": bad_col}).status_code == 422
    twice = {**base, "customer_id": "Invoice"}
    res = client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": twice})
    assert res.status_code == 422 and "mapped to both" in res.json()["detail"]
    unknown_role = {**base, "colour": "Price"}
    assert client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": unknown_role}).status_code == 422


def test_revenue_only_dataset_uses_supplied_revenue():
    csv = ("order_id,sku,qty,order_date,line_total\n"
           "1,A,2,2011-01-01 10:00:00,9.98\n2,B,1,2011-01-02 10:00:00,5.00\n")
    staged = upload_csv(client, csv, "revenue_only.csv")
    s = staged["inspection"]["mapping"]["suggested"]
    assert s["revenue"] == "line_total" and s["unit_price"] is None
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=staged["inspection"])
    assert _sql(dataset_id, "SELECT unit_price, total_revenue FROM fact_sales ORDER BY 1, 2") == [
        (None, Decimal("5.000000")), (None, Decimal("9.980000"))]
    caps = client.get(f"/api/datasets/{dataset_id}/audit").json()["manifest"]["capabilities"]
    assert caps["revenue_reconciliation"]["enabled"] is False
    assert caps["warehouse"]["enabled"] is True


def test_missing_customer_column_disables_customer_features():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price,Country\n"
           + "".join(f"{i},A{i % 3},1,2011-0{1 + i % 8}-01 10:00:00,2.5,France\n" for i in range(40)))
    dataset_id, _, audit = upload_and_ingest(client, csv, "no_customers.csv")
    caps = audit["manifest"]["capabilities"]
    assert caps["rfm"]["enabled"] is False and "Customer ID" in caps["rfm"]["reason"]
    assert _sql(dataset_id, "SELECT count(*), bool_and(is_unknown) FROM dim_customer") == [(1, True)]
    rfm = client.get("/api/analytics/rfm/segments", params={"dataset_id": dataset_id}).json()
    assert rfm["status"] == "unsupported"
    overview = client.get("/api/analytics/eda/overview", params={"dataset_id": dataset_id}).json()["data"]
    assert overview["has_customer_tracking"] is False


def test_nothing_loadable_fails_without_publishing():
    csv = "Invoice,StockCode,Quantity,InvoiceDate,Price\n1,A,1,not-a-date,1.0\n2,B,1,also-bad,1.0\n"
    staged = upload_csv(client, csv, "all_bad_dates.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    suggested = staged["inspection"]["mapping"]["suggested"]
    # No value parses as a date, so the column is not even suggested; map it explicitly.
    assert suggested["invoice_date"] is None
    mapping = {**suggested, "invoice_date": "InvoiceDate"}
    job = ingest(client, dataset_id, mapping, date_format="iso", expect_status="failed")
    assert "No rows could be loaded" in job["error"]
    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert detail["status"] == "failed" and detail["selectable"] is False
    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()
    assert audit["published"] is False
    assert _counts(audit["manifest"]["rejections"]) == {"invalid_invoice_date": 2}
    res = client.get("/api/analytics/eda/overview", params={"dataset_id": dataset_id})
    assert res.status_code == 409 and res.json()["code"] == "dataset_not_ready"


def test_structural_and_range_rejections():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price\n"
           "1,A,1,2011-01-01 10:00:00,1.0\n"                       # loaded
           "2,A,1,2011-01-01 10:00:00,1.0,extra\n"                 # extra non-empty field -> field_count_mismatch
           "3,A,1,2011-01-01 10:00:00\n"                           # missing field -> field_count_mismatch
           "4,A,2,2011-01-02 10:00:00,1.5,,\n"                     # empty trailing fields are trimmed -> loaded
           "5,A,1,1850-01-01 10:00:00,1.0\n"                       # year before 1900 -> invalid_invoice_date
           "6,A,1,2150-01-01 10:00:00,1.0\n"                       # year after 2100 -> invalid_invoice_date
           "7,A,99999999999999,2011-01-03 10:00:00,999999\n")      # ~1e20 > DECIMAL(18,6) -> revenue_out_of_range
    staged = upload_csv(client, csv, "structural.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=staged["inspection"])
    m = client.get(f"/api/datasets/{dataset_id}/audit").json()["manifest"]
    assert _counts(m["rejections"]) == {"field_count_mismatch": 2, "invalid_invoice_date": 2, "revenue_out_of_range": 1}
    assert m["counts"]["records_read"] == 7 and m["counts"]["rows_loaded"] == 2 and m["counts"]["reconciles"] is True
    assert m["source"]["trailing_empty_fields_trimmed"] == 1
    assert _sql(dataset_id, "SELECT invoice_no, total_revenue FROM fact_sales ORDER BY 1") == [
        ("1", Decimal("1.000000")), ("4", Decimal("3.000000"))]
    samples = client.get(f"/api/datasets/{dataset_id}/issues",
                         params={"kind": "rejected", "code": "field_count_mismatch"}).json()["samples"]
    assert [s["line_no"] for s in samples] == [3, 4]


EQUIVALENCE_CSV = """Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country
536365,85123A,WHITE HANGING HEART,6,2010-12-01 08:26:00,2.55,17850.0,United Kingdom
536365,71053,WHITE METAL LANTERN,6,2010-12-01 08:26:00,3.39,17850.0,United Kingdom
536365,71053,WHITE METAL LANTERN,6,2010-12-01 08:26:00,3.39,17850.0,United Kingdom
C536379,D,Discount,-1,2010-12-01 09:41:00,27.50,14527.0,United Kingdom
536380,22423,REGENCY CAKESTAND,2,2010-12-01 09:45:00,12.75,,France
536381,22423,REGENCY CAKESTAND,1,not-a-date,12.75,12583.0,France
536384,84879,BIRD ORNAMENT,0,2010-12-02 11:00:00,1.69,12583.0,Germany
536385,84879,BIRD ORNAMENT,4,2010-12-02 11:00:00,0,12583.0,Germany
536386,84879,BIRD ORNAMENT,4,2010-12-03 12:00:00,1.69,12583.0,Germany
536387,22197,POPCORN HOLDER,12,2010-12-03 12:30:00,0.85,12583.0,Germany
"""


def test_cleaning_rules_match_reference_pandas_pipeline(tmp_path):
    src = tmp_path / "equivalence.csv"
    src.write_text(EQUIVALENCE_CSV, encoding="utf-8")
    reference = PreprocessingPipeline().run_pipeline(source=src, export_outputs=False)
    dataset_id, _, audit = upload_and_ingest(client, EQUIVALENCE_CSV, "equivalence.csv", apply_cleaning=True)
    wh = audit["manifest"]["profiles"]["warehouse"]
    assert wh["rows"] == reference["cleaned_rows"]
    assert round(float(wh["total_revenue"]), 2) == reference["total_revenue"]
    assert wh["unique_invoices"] == reference["unique_invoices"]
    assert wh["unique_customers"] == reference["unique_customers"]
