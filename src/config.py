"""
Centralized Configuration for Smart Retail Intelligence Engine.
Loads settings from environment variables or defaults using dotenv and Pydantic.
"""

from pathlib import Path
from typing import List, Union
import json
import os
from dotenv import load_dotenv
from pydantic import BaseModel, Field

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

    # Paths
    PROJECT_ROOT: Path = PROJECT_ROOT
    DATA_RAW_DIR: Path = Path(os.getenv("DATA_RAW_DIR", str(PROJECT_ROOT / "data" / "raw")))
    DATA_PROCESSED_DIR: Path = Path(os.getenv("DATA_PROCESSED_DIR", str(PROJECT_ROOT / "data" / "processed")))
    OUTPUTS_DIR: Path = Path(os.getenv("OUTPUTS_DIR", str(PROJECT_ROOT / "outputs")))
    PROFILING_DIR: Path = Path(os.getenv("PROFILING_DIR", str(PROJECT_ROOT / "outputs" / "profiling")))
    PREPROCESSING_DIR: Path = Path(os.getenv("PREPROCESSING_DIR", str(PROJECT_ROOT / "outputs" / "preprocessing")))

    # Processed artifact paths
    CLEANED_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_cleaned.csv"
    BASKET_DATA_FILE: Path = PROJECT_ROOT / "data" / "processed" / "online_retail_basket_input.csv"

    # CORS
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8000",
    ]

    # Database
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/retail_dw"
    )
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")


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

