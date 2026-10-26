"""
CSV reading, inspection and upload validation.

All fixtures are created inside the tests; nothing outside the temporary test root is written.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.config import settings
from src.ingestion.service import get_ingestion_service
from tests.conftest import ingest, upload_and_ingest, upload_csv

client = TestClient(app)


def _dataset_dirs():
    root = settings.DATASETS_DIR
    return sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("ds_"))


def _facts(dataset_id, sql):
    con = get_ingestion_service().open_warehouse(dataset_id)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# ── Header aliases & discovery ───────────────────────────────────────────────

def test_header_aliases_mixed_case_and_extra_columns():
    csv = (
        "  INVOICE ,stockcode,DESCRIPTION,Qty,invoice date,PRICE,customer id,COUNTRY,Notes\n"
        "1001,A1,Item one,2,2011-01-05 10:00:00,1.50,555,France,first\n"
        "1002,A2,Item two,3,2011-01-06 11:00:00,2.00,556,Spain,second\n"
    )
    staged = upload_csv(client, csv, "aliases.csv")
    suggested = staged["inspection"]["mapping"]["suggested"]
    assert suggested["invoice_no"] == "INVOICE"
    assert suggested["stock_code"] == "stockcode"
    assert suggested["description"] == "DESCRIPTION"
    assert suggested["quantity"] == "Qty"
    assert suggested["invoice_date"] == "invoice date"
    assert suggested["unit_price"] == "PRICE"
    assert suggested["customer_id"] == "customer id"
    assert suggested["country"] == "COUNTRY"
    assert staged["inspection"]["blocking_issues"] == []

    job = ingest(client, staged["dataset"]["dataset_id"], inspection=staged["inspection"])
    assert job["status"] == "succeeded"
    audit = client.get(f"/api/datasets/{staged['dataset']['dataset_id']}/audit").json()
    notes = next(c for c in audit["manifest"]["columns"] if c["name"] == "Notes")
    assert notes["role"] is None and notes["usage"] == "not loaded"
    assert audit["manifest"]["counts"]["rows_loaded"] == 2


def test_original_online_retail_headers_are_recognised():
    csv = ("Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
           "489434,85048,15CM CHRISTMAS GLASS BALL 20 LIGHTS,12,2009-12-01 07:45:00,6.95,13085.0,United Kingdom\n")
    staged = upload_csv(client, csv, "online_retail_ii_original.csv")
    mapping = staged["inspection"]["mapping"]
    assert mapping["unmapped_required"] == []
    assert all(d["status"] == "suggested" for r, d in mapping["details"].items() if mapping["suggested"].get(r))


def test_ambiguous_roles_are_not_auto_assigned():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,UnitPrice,Price\n"
           "1,A,1,2011-01-01 10:00:00,1.0,2.0\n2,B,1,2011-01-02 10:00:00,1.0,2.0\n")
    staged = upload_csv(client, csv, "two_prices.csv")
    mapping = staged["inspection"]["mapping"]
    assert mapping["suggested"]["unit_price"] is None
    assert mapping["details"]["unit_price"]["status"] == "ambiguous"
    assert set(mapping["details"]["unit_price"]["options"]) == {"UnitPrice", "Price"}
    assert any(a["role"] == "unit_price" for a in mapping["ambiguities"])
    assert staged["inspection"]["blocking_issues"]


def test_partial_header_matches_need_confirmation():
    csv = ("Invoice Reference,StockCode,Quantity,InvoiceDate,Price\n"
           "R1,A,1,2011-01-01 10:00:00,1.0\nR2,B,1,2011-01-02 10:00:00,1.0\n")
    mapping = upload_csv(client, csv, "partial.csv")["inspection"]["mapping"]
    detail = mapping["details"]["invoice_no"]
    assert detail["column"] == "Invoice Reference"
    assert detail["status"] == "needs_confirmation" and detail["confidence"] == 0.5
    assert mapping["requires_confirmation"] is True
    assert mapping["details"]["stock_code"]["status"] == "suggested"


# ── RFC 4180 parsing details ─────────────────────────────────────────────────

def test_quotes_commas_escaped_quotes_multiline_bom_and_mixed_line_endings():
    csv = (
        "\ufeffInvoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\r\n"
        '10001,85048,"CHRISTMAS BALL, 20 LIGHTS",10,2010-12-01 10:00:00,5.0,12345,United Kingdom\n'
        '10002,85049,"ANOTHER ""SPECIAL"" ITEM",5,2010-12-01 11:00:00,4.0,12345,United Kingdom\r'
        '10003,85050,"TWO\nLINES",1,2010-12-01 12:00:00,1.0,12345,United Kingdom\r\n'
        '10004,85051,   PADDED   ,2,2010-12-01 13:00:00,1.5,12345,United Kingdom\n'
    )
    staged = upload_csv(client, csv.encode("utf-8"), "quotes.csv")
    ins = staged["inspection"]
    assert ins["encoding"]["encoding"] == "utf-8" and ins["encoding"]["has_bom"] is True
    assert ins["header"]["columns"][0]["name"] == "Invoice"  # BOM stripped from the first header
    assert ins["line_endings"]["style"] == "mixed"
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=ins)
    rows = _facts(dataset_id, "SELECT source_record_no, source_line_no, line_description FROM fact_sales ORDER BY 1")
    assert rows == [
        (1, 2, "CHRISTMAS BALL, 20 LIGHTS"),
        (2, 3, 'ANOTHER "SPECIAL" ITEM'),
        (3, 4, "TWO\nLINES"),
        (4, 6, "PADDED"),
    ]
    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()["manifest"]
    trim = next(t for t in audit["transformations"] if t["code"] == "trim_whitespace")
    assert trim["values_changed"] == 1


def test_semicolon_delimiter_and_decimal_comma():
    csv = ("Invoice;StockCode;Description;Quantity;InvoiceDate;Price;Customer ID;Country\n"
           "1;A1;Kaffee, gemahlen;6;2011-03-01 09:00:00;2,55;100;Germany\n"
           "2;A2;Tee;1;2011-03-02 09:00:00;1.234,50;101;Germany\n")
    staged = upload_csv(client, csv, "european.csv")
    ins = staged["inspection"]
    assert ins["delimiter"]["value"] == ";"
    assert ins["decimal_separator"]["value"] == ","
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=ins)
    rows = _facts(dataset_id, "SELECT line_description, unit_price, total_revenue FROM fact_sales ORDER BY source_record_no")
    assert [(r[0], str(r[1]), str(r[2])) for r in rows] == [
        ("Kaffee, gemahlen", "2.550000", "15.300000"),
        ("Tee", "1234.500000", "1234.500000"),
    ]


@pytest.mark.parametrize("delimiter,label", [("\t", "tab"), ("|", "pipe")])
def test_tab_and_pipe_delimiters(delimiter, label):
    header = ["Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country"]
    rows = [["1", "0042A", "Mug, blue", "2", "2011-03-01 09:00:00", "1.50", "100", "France"],
            ["2", "B7", "Plate", "1", "2011-03-02 09:00:00", "3.25", "101", "France"]]
    csv = "\n".join(delimiter.join(r) for r in [header, *rows]) + "\n"
    staged = upload_csv(client, csv, f"{label}.csv")
    assert staged["inspection"]["delimiter"]["value"] == delimiter
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=staged["inspection"])
    assert _facts(dataset_id, "SELECT p.stock_code, f.line_description, f.total_revenue::VARCHAR FROM fact_sales f "
                              "JOIN dim_product p USING (product_key) ORDER BY source_record_no") == [
        ("0042A", "Mug, blue", "3.000000"), ("B7", "Plate", "3.250000")]


def test_utf16_with_bom_is_decoded():
    csv = ("Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
           "1,A1,Crème brûlée dish,2,2011-03-01 09:00:00,4.00,100,France\n")
    staged = upload_csv(client, csv.encode("utf-16"), "utf16.csv")  # Python's utf-16 codec writes a BOM
    assert staged["inspection"]["encoding"]["encoding"] == "utf-16"
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, inspection=staged["inspection"])
    assert _facts(dataset_id, "SELECT line_description, total_revenue::VARCHAR FROM fact_sales") == [
        ("Crème brûlée dish", "8.000000")]


# ── Unreadable uploads are rejected and leave nothing behind ─────────────────

@pytest.mark.parametrize("content,code", [
    (b"", "empty_file"),
    (b"   \r\n\n  \n", "empty_file"),
    (b"\xef\xbb\xbf", "empty_file"),
    (b"Invoice,StockCode,Quantity\n", "no_data_rows"),
    (b"PK\x03\x04" + b"\x00" * 64, "binary_file"),
    (b"a,b,c\n1;2;3\n4;5;6\n7;8;9\n", "header_mismatch"),
])
def test_unreadable_files_are_rejected_without_residue(content, code):
    before_dirs = _dataset_dirs()
    before = client.get("/api/datasets").json()["total"]
    res = client.post("/api/datasets/uploads?filename=bad.csv", content=content, headers={"Content-Type": "text/csv"})
    assert res.status_code == 422, res.text
    assert res.json()["code"] == code
    assert client.get("/api/datasets").json()["total"] == before
    assert _dataset_dirs() == before_dirs
    assert not list((settings.DATASETS_DIR / ".incoming").glob("*.part"))


def test_unsupported_extension_rejected():
    res = client.post("/api/datasets/uploads?filename=report.xlsx", content=b"a,b\n1,2\n",
                      headers={"Content-Type": "application/octet-stream"})
    assert res.status_code == 422
    assert res.json()["code"] == "unsupported_file_type"


def test_upload_size_limit(monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", 100)
    res = client.post("/api/datasets/uploads?filename=big.csv", content=b"a,b\n" + b"1,2\n" * 100,
                      headers={"Content-Type": "text/csv"})
    assert res.status_code == 413
    assert res.json()["code"] == "upload_too_large"
    assert not list((settings.DATASETS_DIR / ".incoming").glob("*.part"))


def test_json_request_body_limit(retail_dataset):
    huge = {"mapping": {"invoice_no": "x" * 2_000_000}}
    res = client.post(f"/api/datasets/{retail_dataset}/ingest", json=huge)
    assert res.status_code == 413


# ── Encoding handling ────────────────────────────────────────────────────────

def test_invalid_utf8_is_detected_and_reported():
    header = "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
    body = header.encode() + "1,A1,Caf".encode() + b"\xe9" + ",1,2011-01-01 10:00:00,2.0,7,France\n".encode() \
        + b"2,A2,Plain,1,2011-01-02 10:00:00,2.0,7,France\n"
    staged = upload_csv(client, body, "latin.csv")
    ins = staged["inspection"]
    assert ins["encoding"]["encoding"] == "cp1252"
    assert ins["encoding"]["confident"] is False
    assert any(w["code"] == "encoding_guess" for w in ins["warnings"])
    dataset_id = staged["dataset"]["dataset_id"]

    # Loading as UTF-8 anyway rejects the undecodable record explicitly ...
    ingest(client, dataset_id, inspection=ins, encoding="utf-8")
    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()["manifest"]
    assert [(r["code"], r["count"]) for r in audit["rejections"]] == [("invalid_encoding", 1)]

    # ... while the suggested Windows-1252 decoding loads it correctly as a new version.
    ingest(client, dataset_id, inspection=ins, encoding="cp1252")
    assert _facts(dataset_id, "SELECT line_description FROM fact_sales ORDER BY 1") == [("Café",), ("Plain",)]


def test_reinspect_with_explicit_dialect():
    csv = ("Invoice;StockCode;Quantity;InvoiceDate;Price\n"
           "1;A;1;2011-01-01 10:00:00;1,5\n2;B;2;2011-01-02 10:00:00;2,5\n")
    staged = upload_csv(client, csv, "dialect.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    assert staged["inspection"]["delimiter"]["value"] == ";"

    forced = client.post(f"/api/datasets/{dataset_id}/inspection",
                         json={"encoding": "cp1252", "delimiter": ";", "decimal_separator": ","})
    assert forced.status_code == 200, forced.text
    ins = forced.json()["inspection"]
    assert ins["encoding"]["encoding"] == "cp1252" and ins["encoding"]["confident"] is True
    assert ins["decimal_separator"]["value"] == "," and ins["decimal_separator"]["explicit"] is True
    # The stored inspection is replaced by the explicit one.
    assert client.get(f"/api/datasets/{dataset_id}/inspection").json()["inspection"]["encoding"]["encoding"] == "cp1252"

    bad = client.post(f"/api/datasets/{dataset_id}/inspection", json={"encoding": "utf-16"})
    assert bad.status_code == 422 and bad.json()["code"] == "unsupported_encoding"
    unknown = client.post(f"/api/datasets/{dataset_id}/inspection", json={"delimiter": "#"})
    assert unknown.status_code == 422  # not in the allowlist (request validation)


# ── Timestamp formats ────────────────────────────────────────────────────────

def test_ambiguous_dates_require_an_explicit_format():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price\n"
           "1,A,1,01/02/2011 10:00,1.0\n2,A,1,03/04/2011 10:00,1.0\n3,A,1,05/06/2011 10:00,1.0\n")
    staged = upload_csv(client, csv, "ambiguous_dates.csv")
    det = staged["inspection"]["date_format"]
    assert det["ambiguous"] is True and set(det["candidates"]) == {"dmy", "mdy"}
    dataset_id = staged["dataset"]["dataset_id"]
    res = client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": staged["inspection"]["mapping"]["suggested"]})
    assert res.status_code == 422 and res.json()["code"] == "date_format_required"

    ingest(client, dataset_id, inspection=staged["inspection"], date_format="dmy")
    first = _facts(dataset_id, "SELECT min(invoice_date) FROM fact_sales")[0][0]
    assert (first.year, first.month, first.day) == (2011, 2, 1)


def test_day_first_dates_are_detected_from_evidence():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price\n"
           "1,A,1,25/12/2011 10:00,1.0\n2,A,1,03/04/2011 10:00,1.0\n")
    staged = upload_csv(client, csv, "dmy.csv")
    assert staged["inspection"]["date_format"]["group"] == "dmy"
    assert staged["inspection"]["date_format"]["ambiguous"] is False


@pytest.mark.parametrize("group,values,expected", [
    ("iso", ["2011-03-04", "2011-03-04 10:15", "2011-03-04T10:15:30.250", "2011/03/04 10:15:30", "20110304"],
     ["2011-03-04 00:00:00", "2011-03-04 10:15:00", "2011-03-04 10:15:30.25", "2011-03-04 10:15:30",
      "2011-03-04 00:00:00"]),
    ("dmy", ["04/03/2011 10:15", "04-03-11 10:15:30", "04.03.2011", "04/03/2011 10:15 PM"],
     ["2011-03-04 10:15:00", "2011-03-04 10:15:30", "2011-03-04 00:00:00", "2011-03-04 22:15:00"]),
    ("mdy", ["03/04/2011 10:15:30 AM", "03-04-2011", "3/4/11 9:05"],
     ["2011-03-04 10:15:30", "2011-03-04 00:00:00", "2011-03-04 09:05:00"]),
])
def test_timestamp_format_groups(group, values, expected):
    csv = "Invoice,StockCode,Quantity,InvoiceDate,Price\n" + "".join(
        f"{i},A,1,{v},1.0\n" for i, v in enumerate(values, start=1))
    staged = upload_csv(client, csv, f"dates_{group}.csv")
    mapping = {**staged["inspection"]["mapping"]["suggested"], "invoice_date": "InvoiceDate"}
    dataset_id = staged["dataset"]["dataset_id"]
    ingest(client, dataset_id, mapping, date_format=group)
    rows = _facts(dataset_id, "SELECT invoice_date FROM fact_sales ORDER BY source_record_no")
    assert [str(r[0]).rstrip("0").rstrip(".") if "." in str(r[0]) else str(r[0]) for r in rows] == expected


def test_iso_timestamps_with_offsets_are_converted_to_utc():
    csv = ("Invoice,StockCode,Quantity,InvoiceDate,Price\n"
           "1,A,1,2026-01-08T02:34:40Z,1.0\n2,A,1,2026-01-08T02:34:40+05:30,1.0\n")
    dataset_id, job, _ = upload_and_ingest(client, csv, "tz.csv")
    rows = _facts(dataset_id, "SELECT strftime(invoice_date, '%Y-%m-%d %H:%M:%S') FROM fact_sales ORDER BY source_record_no")
    assert rows == [("2026-01-08 02:34:40",), ("2026-01-07 21:04:40",)]
