"""
Centralized Configuration for Smart Retail Intelligence Engine.
Loads settings from environment variables or defaults using dotenv and Pydantic.
"""

from pathlib import Path
from typing import List, Optional
import os
from dotenv import load_dotenv
from pydantic import BaseModel

# Load .env if present
load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    PROJECT_NAME: str = os.getenv("PROJECT_NAME", "Smart Retail Intelligence Engine")
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    API_V1_STR: str = os.getenv("API_V1_STR", "/api")
    HOST: str = os.getenv("HOST", "127.0.0.1")
    PORT: int = int(os.getenv("PORT", "8000"))

    # Paths - always resolved to absolute paths against PROJECT_ROOT
    PROJECT_ROOT: Path = PROJECT_ROOT
    DATA_RAW_DIR: Path = (PROJECT_ROOT / Path(os.getenv("DATA_RAW_DIR", "data/raw"))).resolve() if not Path(os.getenv("DATA_RAW_DIR", "data/raw")).is_absolute() else Path(os.getenv("DATA_RAW_DIR", "data/raw"))
    DATA_PROCESSED_DIR: Path = (PROJECT_ROOT / Path(os.getenv("DATA_PROCESSED_DIR", "data/processed"))).resolve() if not Path(os.getenv("DATA_PROCESSED_DIR", "data/processed")).is_absolute() else Path(os.getenv("DATA_PROCESSED_DIR", "data/processed"))
    DATA_WAREHOUSE_DIR: Path = (PROJECT_ROOT / Path(os.getenv("DATA_WAREHOUSE_DIR", "data/warehouse"))).resolve() if not Path(os.getenv("DATA_WAREHOUSE_DIR", "data/warehouse")).is_absolute() else Path(os.getenv("DATA_WAREHOUSE_DIR", "data/warehouse"))
    OUTPUTS_DIR: Path = (PROJECT_ROOT / Path(os.getenv("OUTPUTS_DIR", "outputs"))).resolve() if not Path(os.getenv("OUTPUTS_DIR", "outputs")).is_absolute() else Path(os.getenv("OUTPUTS_DIR", "outputs"))
    PROFILING_DIR: Path = (PROJECT_ROOT / Path(os.getenv("PROFILING_DIR", "outputs/profiling"))).resolve() if not Path(os.getenv("PROFILING_DIR", "outputs/profiling")).is_absolute() else Path(os.getenv("PROFILING_DIR", "outputs/profiling"))
    PREPROCESSING_DIR: Path = (PROJECT_ROOT / Path(os.getenv("PREPROCESSING_DIR", "outputs/preprocessing"))).resolve() if not Path(os.getenv("PREPROCESSING_DIR", "outputs/preprocessing")).is_absolute() else Path(os.getenv("PREPROCESSING_DIR", "outputs/preprocessing"))

    # Processed artifact paths
    CLEANED_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_cleaned.csv"
    BASKET_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_basket_input.csv"

    # CORS
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

    # Database — Supabase API (Phase 6)
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/retail_dw"
    )
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    # Phase 6: ETL / Star-Schema Warehouse Settings
    ETL_BATCH_SIZE: int = int(os.getenv("ETL_BATCH_SIZE", "500"))
    WAREHOUSE_SCHEMA: str = os.getenv("WAREHOUSE_SCHEMA", "public")


settings = Settings()

# Ensure required directories exist
for directory in [
    settings.DATA_RAW_DIR,
    settings.DATA_PROCESSED_DIR,
    settings.OUTPUTS_DIR,
    settings.PROFILING_DIR,
    settings.PREPROCESSING_DIR,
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
