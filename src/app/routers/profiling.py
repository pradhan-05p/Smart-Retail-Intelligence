"""
Stateless dataset profiling endpoints (Phase 1).

These analyse an uploaded sample in memory and persist nothing in the registry.
They are kept for the profiling/suitability feature; the ingestion path is
``/api/datasets/uploads`` + ``/api/datasets/{id}/ingest``.

Server-side file paths are no longer accepted or returned (the former
``/api/datasets/available`` and path-based ``/api/datasets/profile`` endpoints
exposed and read arbitrary server paths and were removed).
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from src.config import settings
from src.app.schemas.dataset_schemas import DatasetProfileResponse
from src.profiling.column_role_detector import ColumnRoleDetector
from src.profiling.data_loader import DatasetLoader, format_bytes
from src.profiling.profiler import DatasetProfiler
from src.profiling.suitability_evaluator import SuitabilityEvaluator

router = APIRouter(prefix="/datasets", tags=["Dataset Profiling (stateless)"])
profiler = DatasetProfiler()

# In-memory analysis: keep uploads to these endpoints small.
PROFILE_UPLOAD_LIMIT = 64 * 1024 * 1024
# An .xlsx is a zip: cap the decompressed size so a small zip bomb cannot exhaust memory.
XLSX_MAX_UNCOMPRESSED = 256 * 1024 * 1024
ALLOWED = (".csv", ".xlsx", ".xls")
logger = logging.getLogger(__name__)


async def _read_upload(file: UploadFile) -> bytes:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext}'. Only CSV (.csv) and Excel (.xlsx, .xls) are supported.",
        )
    content = await file.read(PROFILE_UPLOAD_LIMIT + 1)
    if len(content) > PROFILE_UPLOAD_LIMIT:
        raise HTTPException(status_code=413, detail="File too large for in-memory profiling (limit 64 MB).")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
    if ext == ".xlsx":
        try:
            total = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(content)).infolist())
        except zipfile.BadZipFile:
            raise HTTPException(status_code=400, detail="The .xlsx file is not a valid workbook.")
        if total > XLSX_MAX_UNCOMPRESSED:
            raise HTTPException(status_code=413, detail="The workbook expands beyond the 256 MB profiling limit.")
    return content


@router.post("/profile/upload", response_model=DatasetProfileResponse)
async def profile_uploaded_dataset(
    file: UploadFile = File(..., description="Retail transaction CSV or Excel file to profile"),
    sheet_name: Optional[str] = Form(None),
    sample_size: Optional[int] = Form(None),
    save_report: bool = Form(True),
):
    content = await _read_upload(file)
    try:
        return await run_in_threadpool(
            profiler.profile_dataset,
            source=io.BytesIO(content),
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=Path(file.filename).name,
            save_report=save_report,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Profiling failed for the uploaded file: {type(exc).__name__}.")


@router.get("/profile/latest")
def get_latest_profile():
    latest_file = settings.PROFILING_DIR / "latest_profile.json"
    if not latest_file.exists():
        raise HTTPException(status_code=404, detail="No profiling reports have been generated yet.")
    with open(latest_file, "r", encoding="utf-8") as fh:
        return json.load(fh)


@router.post("/inspect")
async def inspect_uploaded_dataset(
    file: UploadFile = File(...),
    sheet_name: Optional[str] = Form(None),
    sample_size: Optional[int] = Form(None),
):
    content = await _read_upload(file)
    try:
        df, _meta = await run_in_threadpool(
            DatasetLoader.load_data,
            source=io.BytesIO(content), sheet_name=sheet_name, sample_size=sample_size, filename=file.filename,
        )
    except Exception as exc:
        logger.exception("Inspect failed")
        raise HTTPException(status_code=400, detail=f"Failed to inspect uploaded file: {type(exc).__name__}.")

    roles = ColumnRoleDetector.infer_column_roles(df)
    missing_stats = {
        col: {
            "missing_count": int(df[col].isna().sum()),
            "missing_pct": round(float((df[col].isna().sum() / len(df)) * 100), 2) if len(df) > 0 else 0.0,
            "unique_count": int(df[col].nunique(dropna=True)),
            "dtype": str(df[col].dtype),
        }
        for col in df.columns
    }
    return {
        "filename": Path(file.filename).name,
        "format": Path(file.filename).suffix.lower(),
        "size_bytes": len(content),
        "size_formatted": format_bytes(len(content)),
        "row_count": len(df),
        "column_count": df.shape[1],
        "column_names": list(df.columns),
        "inferred_roles": roles,
        "missing_statistics": missing_stats,
        "sample_records": df.head(5).astype(object).where(df.head(5).notna(), None).to_dict(orient="records"),
    }


@router.post("/feasibility")
async def assess_dataset_feasibility(
    file: UploadFile = File(...),
    sheet_name: Optional[str] = Form(None),
):
    content = await _read_upload(file)
    try:
        df, _meta = await run_in_threadpool(
            DatasetLoader.load_data, source=io.BytesIO(content), sheet_name=sheet_name, filename=file.filename)
    except Exception as exc:
        logger.exception("Feasibility parse failed")
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {type(exc).__name__}.")

    schema_info = profiler.schema_detector.detect_schema(list(df.columns))
    quality_metrics = profiler._calculate_retail_metrics(df, schema_info["mapped_columns"])
    feasibility = SuitabilityEvaluator.evaluate_capability_registry(
        df=df, mapped_cols=schema_info["mapped_columns"], quality_metrics=quality_metrics,
    )
    supported = [k for k, v in feasibility.items() if v["status"] == "Supported"]
    limited = [k for k, v in feasibility.items() if v["status"] == "Supported with limitations"]
    unsupported = [k for k, v in feasibility.items() if v["status"] == "Not supported"]
    needs_confirm = [k for k, v in feasibility.items() if v["status"] == "Needs user confirmation"]
    return {
        "filename": Path(file.filename).name,
        "row_count": len(df),
        "column_count": df.shape[1],
        "feasibility_summary": {
            "supported_count": len(supported),
            "supported_with_limitations_count": len(limited),
            "unsupported_count": len(unsupported),
            "needs_confirmation_count": len(needs_confirm),
            "supported_analyses": supported,
            "limited_analyses": limited,
            "unsupported_analyses": unsupported,
            "needs_confirmation_analyses": needs_confirm,
        },
        "feasibility_report": feasibility,
    }
