"""
Identifier generation/validation and safe path resolution.

Dataset IDs are random and independent of the uploaded filename. They are the
only values ever used to build storage paths, and they are validated against a
strict pattern before use, which rules out path traversal by construction.
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from pathlib import Path

from src.config import settings
from src.ingestion.errors import InvalidDatasetId, JobNotFound

DATASET_ID_PATTERN = re.compile(r"^ds_[0-9a-f]{12}$")
JOB_ID_PATTERN = re.compile(r"^job_[0-9a-f]{16}$")

MAX_DISPLAY_NAME_LENGTH = 120
MAX_FILENAME_LENGTH = 200


def new_dataset_id() -> str:
    return "ds_" + secrets.token_hex(6)


def new_job_id() -> str:
    return "job_" + secrets.token_hex(8)


def validate_dataset_id(value: object) -> str:
    if not isinstance(value, str) or not DATASET_ID_PATTERN.fullmatch(value):
        raise InvalidDatasetId(
            "Invalid dataset ID. Dataset IDs look like 'ds_' followed by 12 hexadecimal characters.",
        )
    return value


def validate_job_id(value: object) -> str:
    if not isinstance(value, str) or not JOB_ID_PATTERN.fullmatch(value):
        raise JobNotFound("Job not found.")
    return value


def datasets_root() -> Path:
    root = settings.DATASETS_DIR.resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def incoming_dir() -> Path:
    path = datasets_root() / ".incoming"
    path.mkdir(parents=True, exist_ok=True)
    return path


def dataset_dir(dataset_id: str) -> Path:
    """Absolute directory for a dataset, guaranteed to be a direct child of DATASETS_DIR."""
    validate_dataset_id(dataset_id)
    root = datasets_root()
    path = (root / dataset_id).resolve()
    if path.parent != root:
        raise InvalidDatasetId("Invalid dataset ID.")
    return path


def contained_path(dataset_id: str, relative: str) -> Path:
    """Resolve a registry-stored relative path and refuse anything outside the dataset dir."""
    base = dataset_dir(dataset_id)
    path = (base / relative).resolve()
    try:
        path.relative_to(base)
    except ValueError as exc:
        raise InvalidDatasetId("Stored path escapes the dataset directory.") from exc
    return path


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_filename(name: object) -> str:
    """Display-only original filename: strip directories and control characters."""
    text = str(name or "").replace("\\", "/").split("/")[-1]
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL_CHARS.sub("", text).strip()
    if len(text) > MAX_FILENAME_LENGTH:
        stem, dot, ext = text.rpartition(".")
        if dot and len(ext) <= 10:
            text = stem[: MAX_FILENAME_LENGTH - len(ext) - 1] + "." + ext
        else:
            text = text[:MAX_FILENAME_LENGTH]
    return text or "upload.csv"


def sanitize_display_name(name: object, fallback: str) -> str:
    text = _CONTROL_CHARS.sub("", str(name or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return (text[:MAX_DISPLAY_NAME_LENGTH] or fallback[:MAX_DISPLAY_NAME_LENGTH])
