"""
Dataset registry, isolation, lifecycle, crash recovery, rollback and API security.
"""

import json
import threading
import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.config import settings
from src.ingestion import ids, service as service_module
from src.ingestion.errors import VerificationFailed
from src.ingestion.pipeline import IngestionPipeline
from src.ingestion.service import get_ingestion_service, shutdown_ingestion_service
from tests.conftest import ingest, upload_and_ingest, upload_csv, wait_for_job

client = TestClient(app)


def _csv(country: str, n: int, price: float) -> str:
    rows = "".join(
        f"{1000 + i},SKU{i % 4},Item {i % 4},{1 + i % 3},2011-0{1 + i % 6}-1{i % 9} 10:00:00,{price},{500 + i % 7},{country}\n"
        for i in range(n)
    )
    return "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n" + rows


def test_generated_ids_are_independent_of_filename():
    a = upload_csv(client, _csv("France", 3, 1.0), "same_name.csv")["dataset"]
    b = upload_csv(client, _csv("France", 3, 1.0), "same_name.csv")["dataset"]
    assert a["dataset_id"] != b["dataset_id"]
    for d in (a, b):
        assert ids.DATASET_ID_PATTERN.fullmatch(d["dataset_id"])
        assert d["original_filename"] == "same_name.csv"
        assert d["status"] == "uploaded" and d["selectable"] is False


def test_two_sequential_uploads_stay_isolated():
    id_a, _, audit_a = upload_and_ingest(client, _csv("United Kingdom", 30, 2.0), "a.csv")
    # Different revenue on purpose (30 rows @ 2.0 -> 120.00; 12 rows @ 5.5 -> 132.00).
    id_b, _, audit_b = upload_and_ingest(client, _csv("France", 12, 5.5), "b.csv")
    assert id_a != id_b
    ov_a = client.get("/api/analytics/eda/overview", params={"dataset_id": id_a}).json()
    ov_b = client.get("/api/analytics/eda/overview", params={"dataset_id": id_b}).json()
    assert ov_a["dataset_id"] == id_a and ov_b["dataset_id"] == id_b
    assert ov_a["data"]["total_revenue"] == float(Decimal(audit_a["manifest"]["profiles"]["warehouse"]["total_revenue"]))
    assert ov_b["data"]["total_revenue"] == float(Decimal(audit_b["manifest"]["profiles"]["warehouse"]["total_revenue"]))
    assert ov_a["data"]["total_revenue"] != ov_b["data"]["total_revenue"]
    def cube_countries(dataset_id):
        res = client.post("/api/olap/query", json={"state": {"dataset_id": dataset_id}}).json()
        assert res["result"]["dataset"]["dataset_id"] == dataset_id
        return [m["label"] for m in res["result"]["axes"]["geo"]["members"] if m["kind"] == "member"]

    assert cube_countries(id_a) == ["United Kingdom"] and cube_countries(id_b) == ["France"]

    svc = get_ingestion_service()
    assert svc.resolve_ready(id_a).path != svc.resolve_ready(id_b).path

    # Deleting one dataset leaves the other untouched.
    assert client.delete(f"/api/datasets/{id_a}").status_code == 200
    assert client.get("/api/analytics/eda/overview", params={"dataset_id": id_a}).status_code == 404
    again = client.get("/api/analytics/eda/overview", params={"dataset_id": id_b}).json()
    assert again["data"]["total_revenue"] == ov_b["data"]["total_revenue"]


def test_requests_without_an_explicit_dataset_are_refused():
    for path in ("/api/analytics/eda/overview", "/api/analytics/rfm/segments", "/api/olap/meta", "/api/olap/kpis",
                 "/api/olap/customers"):
        res = client.get(path)
        assert res.status_code == 400, path
        assert res.json()["code"] == "dataset_not_selected"
    assert client.get("/api/analytics/eda/overview", params={"dataset_id": "active"}).status_code == 400
    res = client.post("/api/olap/query", json={"state": {}})
    assert res.status_code == 400
    res = client.post("/api/analytics/basket/mine", json={})
    assert res.status_code == 400


def test_unknown_and_malicious_dataset_ids():
    assert client.get("/api/datasets/ds_000000000000").status_code == 404
    before = client.get("/api/datasets").json()["total"]
    for bad in ("..%2F..%2Fetc", "ds_ZZZ", "ds_0123456789ab'; DROP TABLE datasets; --"):
        res = client.get(f"/api/analytics/eda/overview?dataset_id={bad}")
        assert res.status_code == 400, bad
        assert res.json()["code"] == "invalid_dataset_id"
    assert client.delete("/api/datasets/ds_ZZZ").status_code == 400
    assert client.get("/api/datasets").json()["total"] == before
    res = client.post("/api/analytics/eda/run", json={"dataset_id": "x", "file_path": "C:/Windows/win.ini"})
    assert res.status_code == 422  # file_path is no longer an accepted field


def test_delete_removes_every_resource():
    dataset_id, _, _ = upload_and_ingest(client, _csv("Spain", 8, 3.0), "to_delete.csv")
    folder = ids.dataset_dir(dataset_id)
    assert (folder / "source" / "original.csv").is_file()
    assert any((folder / "warehouse").glob("v*.duckdb"))
    res = client.delete(f"/api/datasets/{dataset_id}")
    assert res.status_code == 200 and res.json()["files_removed"] is True
    assert not folder.exists()
    for path in (f"/api/datasets/{dataset_id}", f"/api/datasets/{dataset_id}/audit", f"/api/datasets/{dataset_id}/issues"):
        assert client.get(path).status_code == 404, path
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 404
    assert dataset_id not in [d["dataset_id"] for d in client.get("/api/datasets").json()["datasets"]]


def test_registry_survives_service_restart(retail_dataset):
    before = {d["dataset_id"]: d for d in client.get("/api/datasets").json()["datasets"]}
    shutdown_ingestion_service()
    after = {d["dataset_id"]: d for d in client.get("/api/datasets").json()["datasets"]}
    assert set(after) == set(before)
    assert after[retail_dataset]["selectable"] is True
    assert after[retail_dataset]["summary"] == before[retail_dataset]["summary"]
    res = client.get("/api/analytics/eda/overview", params={"dataset_id": retail_dataset})
    assert res.status_code == 200


def test_crash_recovery_marks_interrupted_loads_failed():
    staged = upload_csv(client, _csv("Belgium", 4, 1.0), "interrupted.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    svc = get_ingestion_service()
    version = svc.registry.create_version(dataset_id, {"simulated": True}, "0" * 64)
    svc.registry.create_job("job_" + "a" * 16, dataset_id, version)
    svc.registry.update_job("job_" + "a" * 16, status="running", stage="parsing")
    building = ids.dataset_dir(dataset_id) / "warehouse" / f"v{version}.building.duckdb"
    building.parent.mkdir(parents=True, exist_ok=True)
    building.write_bytes(b"partial")
    scratch = ids.dataset_dir(dataset_id) / "tmp"
    scratch.mkdir(exist_ok=True)
    (scratch / f"v{version}.staging.duckdb").write_bytes(b"partial")
    orphan_part = ids.incoming_dir() / "deadbeefdeadbeef.part"
    orphan_part.write_bytes(b"half an upload")

    shutdown_ingestion_service()  # simulate a server restart
    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert not orphan_part.exists() and not scratch.exists()
    assert detail["status"] == "failed" and detail["selectable"] is False
    assert detail["versions"][0]["status"] == "failed"
    assert "Interrupted" in detail["versions"][0]["error"]
    job = client.get("/api/jobs/job_" + "a" * 16).json()
    assert job["status"] == "failed"
    assert not building.exists()
    # The raw upload is still intact and can be loaded normally afterwards.
    ingest(client, dataset_id, inspection=staged["inspection"])
    assert client.get(f"/api/datasets/{dataset_id}").json()["selectable"] is True


def test_failed_reload_keeps_previous_version_published(monkeypatch):
    dataset_id, _, audit = upload_and_ingest(client, _csv("Norway", 10, 4.0), "rollback.csv")
    staged = client.get(f"/api/datasets/{dataset_id}/inspection").json()
    original_total = audit["manifest"]["profiles"]["warehouse"]["total_revenue"]

    def broken_verify(self, analysis):
        raise VerificationFailed("simulated verification failure")

    monkeypatch.setattr(IngestionPipeline, "_stage_verify", broken_verify)
    job = ingest(client, dataset_id, inspection=staged["inspection"], apply_cleaning=True, expect_status="failed")
    assert "simulated verification failure" in job["error"]
    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert detail["current_version"] == 1 and detail["status"] == "ready"
    assert [v["status"] for v in detail["versions"]] == ["ready", "failed"]
    wdir = ids.dataset_dir(dataset_id) / "warehouse"
    assert sorted(p.name for p in wdir.iterdir()) == ["v1.duckdb"]
    assert not (ids.dataset_dir(dataset_id) / "tmp").exists()
    current = client.get(f"/api/datasets/{dataset_id}/audit").json()
    assert current["version"] == 1
    assert current["manifest"]["profiles"]["warehouse"]["total_revenue"] == original_total


def _blocking_validate(monkeypatch, started: threading.Event):
    original = IngestionPipeline._stage_validate

    def slow_validate(self):
        started.set()
        deadline = time.time() + 30
        while not self.cancel_event.is_set() and time.time() < deadline:
            time.sleep(0.02)
        self._check_cancel()
        return original(self)

    monkeypatch.setattr(IngestionPipeline, "_stage_validate", slow_validate)


def test_cancel_running_job_discards_partial_build(monkeypatch):
    staged = upload_csv(client, _csv("EIRE", 20, 2.0), "cancel_me.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    started = threading.Event()
    _blocking_validate(monkeypatch, started)
    res = client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": staged["inspection"]["mapping"]["suggested"]})
    job_id = res.json()["job_id"]
    assert started.wait(10)
    # A second load of the same dataset while one is running is refused.
    dup = client.post(f"/api/datasets/{dataset_id}/ingest", json={"mapping": staged["inspection"]["mapping"]["suggested"]})
    assert dup.status_code == 409
    cancelled = client.post(f"/api/jobs/{job_id}/cancel").json()
    final = wait_for_job(client, job_id, timeout=30)
    assert final["status"] == "cancelled", (cancelled, final)
    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert detail["status"] == "uploaded" and detail["selectable"] is False
    assert detail["versions"][0]["status"] == "cancelled"
    wdir = ids.dataset_dir(dataset_id) / "warehouse"
    assert not wdir.exists() or not any(wdir.iterdir())


def test_dataset_limit_is_enforced(monkeypatch):
    current = client.get("/api/datasets").json()["total"]
    monkeypatch.setattr(settings, "MAX_DATASETS", current)
    res = client.post("/api/datasets/uploads?filename=limit.csv", content=_csv("Spain", 2, 1.0).encode(),
                      headers={"Content-Type": "text/csv"})
    assert res.status_code == 409 and res.json()["code"] == "dataset_limit_reached"
    assert client.get("/api/datasets").json()["total"] == current


def test_olap_member_values_are_bound_parameters(retail_dataset):
    kpis_before = client.get("/api/olap/kpis", params={"dataset_id": retail_dataset}).json()
    for evil in ("France' OR '1'='1", "x'); DROP TABLE fact_sales; --"):
        slice_state = {"dataset_id": retail_dataset,
                       "selection": {"kind": "slice", "axis": "geo", "member": {"level": "country", "key": evil}}}
        res = client.post("/api/olap/query", json={"state": slice_state})
        assert res.status_code == 422 and res.json()["code"] == "unknown_member", res.text
        res = client.post("/api/olap/query", json={"state": {"dataset_id": retail_dataset, "customers": [evil]}})
        assert res.status_code == 422 and res.json()["code"] == "unknown_member"
        assert "SELECT" not in res.text and evil not in res.json().get("hint", "")
    assert client.get("/api/olap/kpis", params={"dataset_id": retail_dataset}).json() == kpis_before
    res = client.post("/api/olap/query", json={"state": {"dataset_id": retail_dataset, "top_n": {"time": 100000}}})
    assert res.status_code == 422 and res.json()["code"] == "validation_error"
    res = client.post("/api/olap/query", json={"state": {"dataset_id": retail_dataset, "filters": {"geo": ["x"]}}})
    assert res.status_code == 422  # unknown fields are rejected, not ignored


def test_error_responses_do_not_leak_internals():
    root = str(settings.DATASETS_DIR)
    responses = [
        client.get("/api/datasets/ds_000000000000"),
        client.post("/api/datasets/uploads?filename=bad.csv", content=b"PK\x03\x04", headers={"Content-Type": "text/csv"}),
        client.get("/api/analytics/eda/overview", params={"dataset_id": "nope"}),
        client.post("/api/olap/query", json={"state": {"dataset_id": "ds_000000000000"}}),
    ]
    for res in responses:
        text = res.text
        assert root not in text and "Traceback" not in text and "SELECT" not in text


def test_listing_and_detail_contain_no_server_paths(retail_dataset):
    payload = json.dumps(client.get("/api/datasets").json()) + json.dumps(client.get(f"/api/datasets/{retail_dataset}").json())
    assert str(settings.DATASETS_DIR) not in payload
    # Storage-layout fragments (user-supplied file names such as "x_original.csv" may legitimately appear).
    for fragment in ("source/original.csv", "source\\\\original.csv", ".duckdb", ".incoming"):
        assert fragment not in payload, fragment
    detail = client.get(f"/api/datasets/{retail_dataset}").json()
    assert detail["summary"]["rows_loaded"] > 0 and detail["summary"]["capabilities"]["olap"]["enabled"] is True


def test_samples_endpoint_lists_without_paths():
    samples = client.get("/api/datasets/samples").json()["samples"]
    assert samples and samples[0]["sample_id"] == "online_retail_ii"
    assert "path" not in samples[0]
    assert client.post("/api/datasets/samples/does_not_exist").status_code == 404


def test_unknown_job_ids():
    assert client.get("/api/jobs/job_0000000000000000").status_code == 404
    assert client.get("/api/jobs/../../etc").status_code in (404, 400)


def test_health_reports_ingestion_state(retail_dataset):
    body = client.get("/api/health").json()
    assert body["status"] == "healthy"
    assert body["ingestion"]["registry_available"] is True
    assert body["ingestion"]["datasets_ready"] >= 1
    assert body["cloud_export_enabled"] is False


def test_job_progress_is_reported(monkeypatch):
    staged = upload_csv(client, _csv("Germany", 25, 1.5), "progress.csv")
    res = client.post(f"/api/datasets/{staged['dataset']['dataset_id']}/ingest",
                      json={"mapping": staged["inspection"]["mapping"]["suggested"]})
    assert res.status_code == 202
    first = res.json()
    assert first["status"] in ("queued", "running", "succeeded") and first["stages"][0] == "queued"
    final = wait_for_job(client, first["job_id"])
    assert final["status"] == "succeeded" and final["progress"]["fraction"] == 1.0
    assert final["started_at"] and final["finished_at"]


def test_service_module_has_no_benchmark_fallback():
    with pytest.raises(Exception) as info:
        get_ingestion_service().resolve_ready(None)
    assert getattr(info.value, "code", "") == "dataset_not_selected"
    assert not hasattr(service_module, "CLEANED_DATA_FILE")
