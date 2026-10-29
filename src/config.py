"""
Centralized Configuration for Smart Retail Intelligence Engine.
Loads settings from environment variables (optionally via a local .env file).

All filesystem paths are resolved to absolute paths against PROJECT_ROOT unless an
absolute path is supplied. Every limit used by the ingestion system is configurable
through environment variables so deployments can tune them without code changes.
"""

from pathlib import Path
from typing import List
import os
from dotenv import load_dotenv
from pydantic import BaseModel

# Load .env if present (never overrides variables already set in the environment)
load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: str) -> Path:
    """Resolve a path setting from the environment relative to PROJECT_ROOT."""
    raw = Path(os.getenv(name, default))
    return raw if raw.is_absolute() else (PROJECT_ROOT / raw).resolve()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseModel):
    PROJECT_NAME: str = os.getenv("PROJECT_NAME", "Smart Retail Intelligence Engine")
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    API_V1_STR: str = os.getenv("API_V1_STR", "/api")
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = _env_int("PORT", 8000)

    # ── Paths (absolute) ────────────────────────────────────────────────────
    PROJECT_ROOT: Path = PROJECT_ROOT
    DATA_RAW_DIR: Path = _env_path("DATA_RAW_DIR", "data/raw")
    DATA_PROCESSED_DIR: Path = _env_path("DATA_PROCESSED_DIR", "data/processed")
    OUTPUTS_DIR: Path = _env_path("OUTPUTS_DIR", "outputs")
    PROFILING_DIR: Path = _env_path("PROFILING_DIR", "outputs/profiling")
    PREPROCESSING_DIR: Path = _env_path("PREPROCESSING_DIR", "outputs/preprocessing")

    # Uploaded datasets: one isolated directory per generated dataset ID
    # (raw upload + versioned DuckDB star-schema warehouses).
    DATASETS_DIR: Path = _env_path("DATASETS_DIR", "data/datasets")
    # Persistent dataset registry (SQLite, transactional).
    REGISTRY_DB_PATH: Path = _env_path("REGISTRY_DB_PATH", "data/registry.sqlite3")
    MIGRATIONS_DIR: Path = PROJECT_ROOT / "migrations"

    # Bundled sample CSV that a user may load *explicitly* (never a silent fallback).
    SAMPLE_ONLINE_RETAIL_CSV: Path = _env_path(
        "SAMPLE_ONLINE_RETAIL_CSV", "data/processed/online_retail_cleaned.csv"
    )

    # Legacy artifact paths (offline benchmark preparation via src/preprocessing/pipeline.py).
    CLEANED_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_cleaned.csv"
    BASKET_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_basket_input.csv"

    # ── Ingestion limits & tuning ───────────────────────────────────────────
    MAX_UPLOAD_BYTES: int = _env_int("MAX_UPLOAD_MB", 512) * 1024 * 1024
    MAX_DATASETS: int = _env_int("MAX_DATASETS", 25)
    MAX_REQUEST_BODY_BYTES: int = _env_int("MAX_REQUEST_BODY_KB", 1024) * 1024
    CSV_MAX_COLUMNS: int = _env_int("CSV_MAX_COLUMNS", 512)
    CSV_MAX_FIELD_BYTES: int = _env_int("CSV_MAX_FIELD_KB", 1024) * 1024
    INSPECT_SAMPLE_BYTES: int = _env_int("INSPECT_SAMPLE_KB", 2048) * 1024
    INSPECT_SAMPLE_ROWS: int = _env_int("INSPECT_SAMPLE_ROWS", 5000)
    INGEST_CHUNK_ROWS: int = _env_int("INGEST_CHUNK_ROWS", 50000)
    INGEST_WORKERS: int = max(1, _env_int("INGEST_WORKERS", 1))
    DUCKDB_MEMORY_LIMIT: str = os.getenv("DUCKDB_MEMORY_LIMIT", "2GB")
    DUCKDB_THREADS: int = max(1, _env_int("DUCKDB_THREADS", 4))
    REVENUE_TOLERANCE: float = _env_float("REVENUE_TOLERANCE", 0.01)
    ANALYTICS_CACHE_ENTRIES: int = max(0, _env_int("ANALYTICS_CACHE_ENTRIES", 2))

    # ── OLAP cube ───────────────────────────────────────────────────────────
    # Visible members per axis (the rest are aggregated into "Other") and the
    # largest base grid (members incl. Other, multiplied over the three axes).
    OLAP_MAX_TOP_N: int = min(60, max(1, _env_int("OLAP_MAX_TOP_N", 25)))
    OLAP_MAX_CELLS: int = max(1, _env_int("OLAP_MAX_CELLS", 20000))
    # Executed SQL is returned with every cube response for inspection. When false,
    # only a fingerprint, purpose, timing and row count of each statement is returned.
    OLAP_EXPOSE_SQL: bool = _env_bool("OLAP_EXPOSE_SQL", True)
    # Cached SQL results (rows across all cached statements; warehouses are immutable).
    OLAP_CACHE_ROWS: int = max(0, _env_int("OLAP_CACHE_ROWS", 400000))

    # CORS
    # Comma-separated (or JSON list) in the environment. Mutating requests from any
    # other browser Origin are rejected (see OriginCheckMiddleware).
    BACKEND_CORS_ORIGINS: List[str] = [
        o.strip().strip('"\'') for o in os.getenv(
            "BACKEND_CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000",
        ).strip().strip("[]").split(",") if o.strip().strip('"\'')
    ]

    # ── Optional cloud export (Supabase / PostgreSQL) ───────────────────────
    # DuckDB is the single source of truth. The Supabase path is an optional,
    # unverified export target; write operations are disabled unless opted in.
    ENABLE_CLOUD_EXPORT: bool = _env_bool("ENABLE_CLOUD_EXPORT", False)
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/retail_dw"
    )
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    # Phase 6: ETL / Star-Schema Warehouse Settings (cloud export)
    ETL_BATCH_SIZE: int = _env_int("ETL_BATCH_SIZE", 500)


settings = Settings()

# Ensure required directories exist
for directory in [
    settings.DATA_RAW_DIR,
    settings.DATA_PROCESSED_DIR,
    settings.OUTPUTS_DIR,
    settings.PROFILING_DIR,
    settings.PREPROCESSING_DIR,
    settings.DATASETS_DIR,
    settings.REGISTRY_DB_PATH.parent,
]:
    directory.mkdir(parents=True, exist_ok=True)


def get_supabase_client(use_service_role: bool = False):
    """
    Lazy Supabase client factory.
    Returns a supabase-py Client using anon key (default) or service role key.
    Returns None gracefully if SUPABASE_URL is not configured or package unavailable.
    """
    if not settings.SUPABASE_URL:
        return None
    try:
        from supabase import create_client
        key = settings.SUPABASE_SERVICE_ROLE_KEY if use_service_role else settings.SUPABASE_KEY
        if not key:
            return None
        return create_client(settings.SUPABASE_URL, key)
    except ImportError:
        return None
