"""
Shared pytest configuration.

Every writable location used by the application (datasets, registry, profiling and
preprocessing outputs, legacy data dirs) is redirected to a throw-away directory
*before* any ``src`` module is imported, so the suite never touches the real
``data/`` or ``outputs/`` folders and never needs cloud credentials. The bundled
benchmark CSV is only *read* (and only by tests that need it).
"""

import atexit
import io
import os
import random
import shutil
import stat
import tempfile
import time
from pathlib import Path

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="sri_tests_"))
os.environ.update({
    "DATA_RAW_DIR": str(_TEST_ROOT / "data" / "raw"),
    "DATA_PROCESSED_DIR": str(_TEST_ROOT / "data" / "processed"),
    "DATA_WAREHOUSE_DIR": str(_TEST_ROOT / "data" / "warehouse"),
    "OUTPUTS_DIR": str(_TEST_ROOT / "outputs"),
    "PROFILING_DIR": str(_TEST_ROOT / "outputs" / "profiling"),
    "PREPROCESSING_DIR": str(_TEST_ROOT / "outputs" / "preprocessing"),
    "DATASETS_DIR": str(_TEST_ROOT / "datasets"),
    "REGISTRY_DB_PATH": str(_TEST_ROOT / "registry.sqlite3"),
    "SUPABASE_URL": "",
    "SUPABASE_KEY": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
    "DATABASE_URL": "postgresql://user:[YOUR-PASSWORD]@localhost:5432/none",
    "ENABLE_CLOUD_EXPORT": "false",
    "MAX_DATASETS": "200",
})
def _force_remove(func, path, _exc_info):
    """Raw uploads are stored read-only; Windows refuses to delete them until the flag is cleared."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def _cleanup_test_root():
    try:  # close the registry connection and job threads before deleting their files
        from src.ingestion.service import shutdown_ingestion_service
        shutdown_ingestion_service()
    except Exception:
        pass
    shutil.rmtree(_TEST_ROOT, onerror=_force_remove)


atexit.register(_cleanup_test_root)

import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from src.app.main import app  # noqa: E402
from src.config import settings  # noqa: E402
from src.profiling.profiler import DatasetProfiler  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BENCHMARK_CSV = settings.SAMPLE_ONLINE_RETAIL_CSV


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: large-file or full-benchmark tests (run by default)")


# ── Generic fixtures ─────────────────────────────────────────────────────────

@pytest.fixture
def client():
    """FastAPI TestClient fixture."""
    return TestClient(app)


@pytest.fixture
def profiler():
    return DatasetProfiler()


@pytest.fixture
def sample_retail_df():
    """Controlled synthetic retail DataFrame with known defects."""
    data = {
        "Invoice": ["536365", "536365", "C536366", "536367", "536367", "536367"],
        "StockCode": ["85123A", "71053", "85123A", "84879", "22745", "POST"],
        "Description": [
            "WHITE HANGING HEART", "WHITE METAL LANTERN", "WHITE HANGING HEART",
            "ASSORTED COLOUR BIRD", "POPPY'S PLAYHOUSE BEDROOM", "POSTAGE"
        ],
        "Quantity": [6, -2, -1, 10, 0, 1],
        "InvoiceDate": [
            "2010-12-01 08:26:00", "2010-12-01 08:26:00", "2010-12-01 08:28:00",
            "2010-12-01 08:34:00", "2010-12-01 08:34:00", "invalid-date-string"
        ],
        "Price": [2.55, 3.39, 2.55, 1.69, -5.00, 18.00],
        "Customer ID": [17850.0, 17850.0, 17850.0, None, 13047.0, 13047.0],
        "Country": ["United Kingdom", "United Kingdom", "United Kingdom", "France", "France", "France"],
    }
    return pd.DataFrame(data)


@pytest.fixture
def sample_csv_buffer(sample_retail_df):
    buf = io.StringIO()
    sample_retail_df.to_csv(buf, index=False)
    buf.seek(0)
    return io.BytesIO(buf.getvalue().encode("utf-8"))


# ── Ingestion helpers ────────────────────────────────────────────────────────

def upload_csv(client: TestClient, content, filename: str = "test.csv", expect: int = 201):
    body = content.encode("utf-8") if isinstance(content, str) else content
    res = client.post(f"/api/datasets/uploads?filename={filename}", content=body,
                      headers={"Content-Type": "text/csv"})
    assert res.status_code == expect, res.text
    return res.json()


def wait_for_job(client: TestClient, job_id: str, timeout: float = 600.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def ingest(client: TestClient, dataset_id: str, mapping=None, *, apply_cleaning=False, exclude_service_codes=False,
           date_format=None, inspection=None, expect_status="succeeded", **extra):
    if mapping is None:
        mapping = inspection["mapping"]["suggested"]
    body = {"mapping": mapping, "apply_cleaning": apply_cleaning, "exclude_service_codes": exclude_service_codes,
            **extra}
    if date_format:
        body["date_format"] = date_format
    res = client.post(f"/api/datasets/{dataset_id}/ingest", json=body)
    assert res.status_code == 202, res.text
    job = wait_for_job(client, res.json()["job_id"])
    assert job["status"] == expect_status, job
    return job


def upload_and_ingest(client: TestClient, content, filename="test.csv", **kwargs):
    staged = upload_csv(client, content, filename)
    job = ingest(client, staged["dataset"]["dataset_id"], inspection=staged["inspection"], **kwargs)
    audit = client.get(f"/api/datasets/{staged['dataset']['dataset_id']}/audit")
    return staged["dataset"]["dataset_id"], job, (audit.json() if audit.status_code == 200 else None)


def make_retail_csv(seed: int = 42, invoices: int = 900) -> str:
    """Deterministic retail transactions: 60 customers, 8 countries, ~9 months, co-purchase patterns."""
    rng = random.Random(seed)
    products = [
        ("85123A", "WHITE HANGING HEART, T-LIGHT HOLDER", 2.55),
        ("71053", "WHITE METAL LANTERN", 3.39),
        ("0042A", "ZERO-PREFIXED SKU", 1.25),
        ("22423", "REGENCY CAKESTAND 3 TIER", 12.75),
        ("84879", "ASSORTED COLOUR BIRD ORNAMENT", 1.69),
        ("22720", "SET OF 3 CAKE TINS PANTRY DESIGN", 4.95),
        ("21212", "PACK OF 72 RETROSPOT CAKE CASES", 0.55),
        ("85099B", "JUMBO BAG RED RETROSPOT", 2.08),
        ("47566", "PARTY BUNTING", 4.95),
        ("20725", "LUNCH BAG RED RETROSPOT", 1.65),
        ("23084", "RABBIT NIGHT LIGHT", 2.08),
        ("22197", "POPCORN HOLDER", 0.85),
    ]
    countries = ["United Kingdom", "France", "Germany", "Spain", "Netherlands", "Belgium", "Norway", "EIRE"]
    lines = ["Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country"]
    base = pd.Timestamp("2010-01-04 08:00:00")
    for i in range(invoices):
        cust = 12000 + rng.randrange(60)
        country = countries[cust % len(countries)]
        day = rng.randrange(270)
        ts = base + pd.Timedelta(days=day, hours=rng.randrange(10), minutes=rng.randrange(60))
        if country == "Norway" and ts.dayofweek != 0:
            ts = ts - pd.Timedelta(days=ts.dayofweek)  # Norway only trades on Mondays -> sparse cube
        invoice = f"{500000 + i}"
        cancel = rng.random() < 0.03
        if cancel:
            invoice = "C" + invoice
        basket = [products[0], products[1]] if rng.random() < 0.45 else []
        basket += rng.sample(products[2:], rng.randrange(1, 3))
        customer = "" if rng.random() < 0.02 else str(cust)
        for code, desc, price in basket:
            qty = rng.randrange(1, 12) * (-1 if cancel else 1)
            lines.append(f'{invoice},{code},"{desc}",{qty},{ts:%Y-%m-%d %H:%M:%S},{price},{customer},{country}')
    return "\n".join(lines) + "\n"


@pytest.fixture(scope="session")
def retail_dataset():
    """A loaded synthetic dataset (cleaning off) shared by API-level analytics tests."""
    c = TestClient(app)
    dataset_id, job, _ = upload_and_ingest(c, make_retail_csv(), "synthetic_retail.csv")
    assert job["status"] == "succeeded"
    return dataset_id


def _olap_dataset(rows, filename, **csv_options):
    from tests.olap_fixtures import to_csv

    c = TestClient(app)
    dataset_id, job, _ = upload_and_ingest(c, to_csv(rows, **csv_options), filename)
    assert job["status"] == "succeeded", job
    return dataset_id, rows


@pytest.fixture(scope="session")
def olap_alpha():
    """(dataset_id, rows): the main OLAP fixture (see tests/olap_fixtures.py)."""
    from tests.olap_fixtures import alpha_rows
    return _olap_dataset(alpha_rows(), "olap_alpha.csv")


@pytest.fixture(scope="session")
def olap_beta():
    from tests.olap_fixtures import beta_rows
    return _olap_dataset(beta_rows(), "olap_beta.csv")


@pytest.fixture(scope="session")
def olap_nogeo():
    from tests.olap_fixtures import nogeo_rows
    return _olap_dataset(nogeo_rows(), "olap_nogeo.csv", geo=False, customer=False)


@pytest.fixture(scope="session")
def olap_wide():
    from tests.olap_fixtures import wide_rows
    return _olap_dataset(wide_rows(), "olap_wide.csv")


@pytest.fixture(scope="session")
def benchmark_dataset():
    """The bundled 779k-row Online Retail II CSV, loaded through the normal pipeline (cleaning off)."""
    if not BENCHMARK_CSV.is_file():
        pytest.skip("Bundled benchmark CSV (data/processed/online_retail_cleaned.csv) is not available.")
    c = TestClient(app)
    res = c.post("/api/datasets/samples/online_retail_ii")
    assert res.status_code == 201, res.text
    staged = res.json()
    job = ingest(c, staged["dataset"]["dataset_id"], inspection=staged["inspection"])
    assert job["status"] == "succeeded"
    return staged["dataset"]["dataset_id"]
