"""
OLAP v2 API acceptance tests against a dataset loaded through the ingestion pipeline.

The former PandasOlapEngine (src/warehouse/olap_sql_engine.py) read Supabase first and
was used only by these tests; it was removed so the DuckDB warehouse is the single
source of truth for OLAP queries.
"""

from fastapi.testclient import TestClient

from src.app.main import app

client = TestClient(app)


def test_v2_api_query_endpoint(retail_dataset):
    """POST /api/olap/query executes a state-driven query on the named dataset."""
    payload = {
        "state": {
            "dataset_id": retail_dataset,
            "levels": {"time": "year", "geo": "country", "product": "all"},
            "measure": "revenue",
            "showTotals": False,
            "topN": 5,
            "scale": "sqrt",
        }
    }
    resp = client.post("/api/olap/query", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    for key in ("axes", "cells", "totals", "sql", "meta"):
        assert key in data
    assert data["meta"]["dataset_id"] == retail_dataset
    assert float(data["totals"]["grand_total"]) > 0


def test_v2_api_operate_endpoint(retail_dataset):
    """POST /api/olap/operate applies an operation and returns updated state + data."""
    payload = {
        "state": {
            "dataset_id": retail_dataset,
            "levels": {"time": "year", "geo": "country", "product": "all"},
            "measure": "revenue",
            "topN": 6,
        },
        "operation": "rollup",
        "params": {"axis": "time"},
    }
    resp = client.post("/api/olap/operate", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["state"]["levels"]["time"] == "all"
    assert data["state"]["dataset_id"] == retail_dataset
    assert "cells" in data and "totals" in data


def test_v2_cube_mode_returns_subtotal_cells(retail_dataset):
    payload = {"state": {"dataset_id": retail_dataset, "showTotals": True, "topN": 3}}
    data = client.post("/api/olap/query", json=payload).json()
    assert any(c["grouping"] and any(v == 1 for v in c["grouping"].values()) for c in data["cells"])
