"""
Pytest Fixtures for Smart Retail Intelligence tests.
"""

import io
import pytest
import pandas as pd
from fastapi.testclient import TestClient

from src.app.main import app
from src.profiling.profiler import DatasetProfiler


@pytest.fixture
def client():
    """FastAPI TestClient fixture."""
    return TestClient(app)


@pytest.fixture
def profiler():
    """DatasetProfiler instance fixture."""
    return DatasetProfiler()


@pytest.fixture
def sample_retail_df():
    """Generates a controlled synthetic retail DataFrame with known defects for testing."""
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
    """Returns an in-memory CSV buffer of the sample dataframe."""
    buf = io.StringIO()
    sample_retail_df.to_csv(buf, index=False)
    buf.seek(0)
    return io.BytesIO(buf.getvalue().encode("utf-8"))


@pytest.fixture(autouse=True, scope="session")
def cleanup_test_artifacts():
    """Cleans up any temporary test upload artifacts after test suite completes."""
    yield
    from src.config import settings
    for folder in [settings.DATA_RAW_DIR, settings.DATA_PROCESSED_DIR, settings.PROFILING_DIR]:
        if not folder.exists():
            continue
        for f in folder.glob("*"):
            if any(prefix in f.name for prefix in [
                "custom_store_transactions", "employees", "emp_", "test_profile",
                "uploaded_retail", "pos_sales", "store_sales", "test_case_",
                "sensor_", "web_traffic_", "tiny_", "students", "mixed_", "corrupt"
            ]):
                try:
                    f.unlink()
                except Exception:
                    pass

    # Prune any temporary test dataset entries from the registry
    from src.preprocessing.dataset_registry import registry
    for k in list(registry.registry.keys()):
        if k != "online_retail_ii":
            registry.registry.pop(k, None)
    if "online_retail_ii" in registry.registry:
        registry.registry["online_retail_ii"]["is_active_for_olap"] = True
    registry._save()
