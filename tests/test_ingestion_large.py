"""
Large-file loading within bounded resources, and the bundled 779k-row benchmark
loaded through the normal pipeline with its reference values.
"""

import ctypes
import os
import random
import sys
import threading
import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from src.config import settings
from src.ingestion.service import get_ingestion_service
from tests.conftest import ingest, upload_csv

client = TestClient(app)
LARGE_ROWS = 800_000


if sys.platform == "win32":
    class _PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    _kernel32 = ctypes.WinDLL("kernel32")
    _psapi = ctypes.WinDLL("psapi")
    # Explicit prototypes: without them ctypes truncates the 64-bit pseudo-handle and the call fails.
    _kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    _kernel32.GetCurrentProcess.argtypes = []
    _psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    _psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]


def _working_set_bytes():
    """Current process working set (Windows) or max RSS (POSIX); None if unavailable."""
    if sys.platform == "win32":
        counters = _PMC()
        counters.cb = ctypes.sizeof(_PMC)
        if _psapi.GetProcessMemoryInfo(_kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize
        return None
    try:
        import resource
        scale = 1 if sys.platform == "darwin" else 1024  # bytes on macOS, KiB on Linux
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
    except Exception:
        return None


class MemorySampler(threading.Thread):
    """Samples the process working set every 100 ms; ``stop()`` returns growth over the baseline."""

    def __init__(self):
        super().__init__(daemon=True)
        self.baseline = _working_set_bytes()
        self.peak = self.baseline or 0
        self.samples = 0
        self._stop_event = threading.Event()

    @property
    def available(self) -> bool:
        return self.baseline is not None and self.samples > 0

    def run(self):
        while not self._stop_event.is_set():
            ws = _working_set_bytes()
            if ws:
                self.samples += 1
                self.peak = max(self.peak, ws)
            time.sleep(0.1)

    def stop(self):
        self._stop_event.set()
        self.join()
        return max(self.peak - (self.baseline or 0), 0)


def _write_large_csv(path, rows):
    rng = random.Random(7)
    countries = ["United Kingdom", "France", "Germany", "Spain", "Netherlands", "EIRE"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n")
        for i in range(rows):
            inv = 500000 + i // 4
            code = f"{rng.randrange(20000, 24000)}{'ABC'[i % 3] if i % 5 == 0 else ''}"
            day = 1 + (i // 4) % 28
            month = 1 + (i // 20000) % 12
            fh.write(f'{inv},{code},"PRODUCT {code}, VARIANT {i % 7}",{1 + i % 12},'
                     f"2011-{month:02d}-{day:02d} {8 + i % 10}:{i % 60:02d}:00,{(i % 50) / 4 + 0.25:.2f},"
                     f"{12000 + i % 4000},{countries[i % 6]}\n")


@pytest.mark.slow
def test_large_synthetic_file_loads_with_bounded_memory(tmp_path):
    path = tmp_path / "large.csv"
    _write_large_csv(path, LARGE_ROWS)
    size = path.stat().st_size
    with open(path, "rb") as fh:
        staged = upload_csv(client, fh.read(), "large.csv")
    dataset_id = staged["dataset"]["dataset_id"]
    estimate = staged["inspection"]["sample"]["estimated_total_rows"]
    assert 0.8 * LARGE_ROWS <= estimate <= 1.2 * LARGE_ROWS

    sampler = MemorySampler()
    sampler.start()
    started = time.time()
    ingest(client, dataset_id, inspection=staged["inspection"])
    elapsed = time.time() - started
    extra_memory = sampler.stop()

    audit = client.get(f"/api/datasets/{dataset_id}/audit").json()["manifest"]
    assert audit["counts"]["records_read"] == LARGE_ROWS
    assert audit["counts"]["rows_loaded"] == LARGE_ROWS
    assert all(c["passed"] for c in audit["verification"])
    print(f"\nlarge file: {LARGE_ROWS:,} rows, {size / 1e6:.1f} MB, load {elapsed:.1f}s, "
          f"stage timings {audit['timings']}, working set baseline {(sampler.baseline or 0) / 1e6:.0f} MB, "
          f"peak {sampler.peak / 1e6:.0f} MB (+{extra_memory / 1e6:.0f} MB, {sampler.samples} samples)")
    assert elapsed < 600
    if sys.platform == "win32":
        assert sampler.available, "working-set sampling failed; the memory bound would be untested"
    if sampler.available:
        # DuckDB is capped by DUCKDB_MEMORY_LIMIT and Python holds one chunk at a time.
        assert extra_memory < 3_000_000_000
    client.delete(f"/api/datasets/{dataset_id}")


@pytest.mark.slow
def test_benchmark_reference_values(benchmark_dataset):
    audit = client.get(f"/api/datasets/{benchmark_dataset}/audit").json()
    m = audit["manifest"]
    assert m["counts"]["records_read"] == 779_425
    assert m["counts"]["rows_loaded"] == 779_425
    assert m["rejections"] == []
    wh = m["profiles"]["warehouse"]
    assert (wh["unique_invoices"], wh["unique_products"], wh["unique_customers"], wh["unique_countries"]) == (
        36_969, 4_631, 5_878, 41)
    # Exact decimal revenue; equal to the penny to the offline pipeline's £17,374,804.27.
    assert Decimal(wh["total_revenue"]).quantize(Decimal("0.01")) == Decimal("17374804.27")
    assert all(c["mismatches"] == 0 for c in m["calendar_checks"])
    assert m["revenue_check"]["mismatches"] == 0
    assert all(c["passed"] for c in m["verification"])

    con = get_ingestion_service().open_warehouse(benchmark_dataset)
    try:
        years = {int(y): Decimal(r).quantize(Decimal("0.01")) for y, r in con.execute(
            "SELECT d.year, sum(f.total_revenue) FROM fact_sales f JOIN dim_date d USING (date_key) GROUP BY 1").fetchall()}
        sub_penny = con.execute("SELECT count(*) FROM fact_sales WHERE unit_price < 0.01").fetchone()[0]
    finally:
        con.close()
    assert years == {2009: Decimal("683504.01"), 2010: Decimal("8374496.09"), 2011: Decimal("8316804.16")}
    assert sub_penny > 0  # 0.001 prices are kept, not rounded away

    overview = client.get("/api/analytics/eda/overview", params={"dataset_id": benchmark_dataset}).json()["data"]
    assert overview["total_transactions"] == 36_969
    assert overview["average_order_value"] == 469.98
    print(f"\nbenchmark: {m['counts']['records_read']:,} rows, stage timings {m['timings']}")
