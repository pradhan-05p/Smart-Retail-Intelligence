"""
Smart Retail Intelligence — Session Preprocessing Engine
Phase 9: Session-level retail interaction data preprocessing, validation,
categorical encoding, and outlier management.
Ported from 3dOlap/scripts/preprocess_utils.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd

from src.config import settings

DATA_DIR = Path(settings.DATA_PROCESSED_DIR).resolve()

CATEGORICAL_COLUMNS: tuple[str, ...] = (
    "channel",
    "device_type",
    "region",
    "traffic_source",
    "top_category",
)

NON_NEGATIVE_COLUMNS: tuple[str, ...] = (
    "session_length",
    "n_events",
    "n_view",
    "n_click",
    "n_wishlist",
    "n_add_to_cart",
    "n_purchase",
    "n_drop",
    "duration_sec",
    "total_time_spent",
    "avg_time_spent",
    "avg_price",
    "max_price",
    "n_unique_products",
    "n_unique_categories",
)

OUTLIER_COLUMNS: tuple[str, ...] = (
    "duration_sec",
    "total_time_spent",
    "avg_time_spent",
    "avg_price",
    "max_price",
)


def _data_path(filename: str, base_dir: Path | None = None) -> Path:
    target_dir = (base_dir or DATA_DIR).resolve()
    path = (target_dir / filename).resolve()
    if path.parent != target_dir:
        raise ValueError("Input and output filenames must be located directly in the data directory.")
    return path


def clean_and_encode_sessions(
    input_filename: str = "retail_sessions_clean.csv",
    output_filename: str = "retail_sessions_preprocessed.csv",
    mapping_filename: str = "retail_category_mappings.json",
    base_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Clean sessions, encode categorical columns, and persist the encoding map.
    Original categorical values are retained alongside encoded integer columns.
    Missing input data is reported rather than silently replaced with mock data.
    """
    input_path = _data_path(input_filename, base_dir)
    output_path = _data_path(output_filename, base_dir)
    mapping_path = _data_path(mapping_filename, base_dir)

    if not input_path.is_file():
        raise FileNotFoundError(f"Session input file not found: {input_path}")

    df = pd.read_csv(input_path)
    if df.empty:
        raise ValueError(f"Session input file contains no records: {input_path}")

    df.columns = [
        str(column).strip().lower().replace(" ", "_")
        for column in df.columns
    ]
    original_count = len(df)
    df = df.drop_duplicates().copy()
    duplicate_count = original_count - len(df)

    for column in ("session_id", "user_id"):
        if column not in df.columns:
            raise ValueError(f"Required session column is missing: {column}")
        df[column] = df[column].astype("string").str.strip()

    valid_identifiers = df["session_id"].notna() & df["session_id"].ne("")
    valid_identifiers &= df["user_id"].notna() & df["user_id"].ne("")
    invalid_identifier_count = int((~valid_identifiers).sum())
    df = df.loc[valid_identifiers].copy()

    date_column = next(
        (column for column in ("session_start", "session_start_date", "date") if column in df.columns),
        None,
    )
    invalid_date_count = 0
    if date_column:
        parsed_dates = pd.to_datetime(df[date_column], errors="coerce", utc=True)
        invalid_date_count = int(parsed_dates.isna().sum())
        df = df.loc[parsed_dates.notna()].copy()
        df[date_column] = parsed_dates.loc[parsed_dates.notna()]

    if df.empty:
        raise ValueError("No valid session records remain after identifier and date validation.")

    for column in NON_NEGATIVE_COLUMNS:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")
            df.loc[df[column] < 0, column] = np.nan

    numeric_columns = df.select_dtypes(include="number").columns
    for column in numeric_columns:
        median = df[column].median()
        if pd.notna(median):
            df[column] = df[column].fillna(median)

    for column in OUTLIER_COLUMNS:
        if column not in df.columns:
            continue
        q1 = df[column].quantile(0.25)
        q3 = df[column].quantile(0.75)
        iqr = q3 - q1
        if pd.notna(iqr) and iqr > 0:
            lower_bound = max(0.0, float(q1 - 1.5 * iqr))
            upper_bound = float(q3 + 1.5 * iqr)
            df[column] = df[column].clip(lower=lower_bound, upper=upper_bound)

    categorical_columns = df.select_dtypes(include=["object", "string"]).columns
    for column in categorical_columns:
        df[column] = df[column].fillna("Unknown").astype(str).str.strip()
        df.loc[df[column].eq(""), column] = "Unknown"

    mappings: dict[str, dict[str, int]] = {}
    for column in CATEGORICAL_COLUMNS:
        if column not in df.columns:
            continue
        categories = sorted(df[column].unique())
        mapping = {value: index for index, value in enumerate(categories)}
        mappings[column] = mapping
        df[f"{column}_encoded"] = df[column].map(mapping).astype("int64")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False)
    with mapping_path.open("w", encoding="utf-8") as mapping_file:
        json.dump(mappings, mapping_file, indent=2, ensure_ascii=False)

    return df
