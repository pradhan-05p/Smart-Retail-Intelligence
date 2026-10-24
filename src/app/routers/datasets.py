"""
FastAPI Router for Dataset Discovery and Profiling Endpoints.
"""

from pathlib import Path
from typing import List, Optional, Union
import json
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
import pandas as pd

import io
from src.config import settings
from src.profiling.data_loader import DatasetLoader, format_bytes
from src.profiling.profiler import DatasetProfiler
from src.profiling.column_role_detector import ColumnRoleDetector
from src.profiling.suitability_evaluator import SuitabilityEvaluator
from src.preprocessing.universal_cleaner import UniversalCleaner, CleaningConfig
from src.preprocessing.dataset_registry import registry, sanitize_dataset_id
from src.app.schemas.dataset_schemas import (
    AvailableDatasetsResponse,
    DiscoveredDataset,
    DatasetProfileRequest,
    DatasetProfileResponse,
    UniversalUploadResponse,
)

router = APIRouter(prefix="/datasets", tags=["Datasets"])
profiler = DatasetProfiler()
cleaner = UniversalCleaner()


def scan_datasets() -> List[DiscoveredDataset]:
    """Scans raw and processed data directories for available dataset files."""
    discovered = []
    search_dirs = [
        (settings.DATA_RAW_DIR, "raw"),
        (settings.DATA_PROCESSED_DIR, "processed"),
    ]

    for directory, category in search_dirs:
        if not directory.exists():
            continue
        for file_path in sorted(directory.glob("*")):
            if file_path.is_file() and file_path.suffix.lower() in [".csv", ".xlsx", ".xls"]:
                try:
                    meta = DatasetLoader.inspect_file(file_path)
                    discovered.append(
                        DiscoveredDataset(
                            name=file_path.name,
                            relative_path=str(file_path.resolve().relative_to(settings.PROJECT_ROOT.resolve())),
                            absolute_path=str(file_path.resolve()),
                            category=category,
                            format=meta["extension"],
                            size_bytes=meta["size_bytes"],
                            size_formatted=meta["size_formatted"],
                            is_excel=meta["is_excel"],
                            sheet_names=meta["sheet_names"],
                        )
                    )
                except Exception:
                    continue

    return discovered


@router.get("/available", response_model=AvailableDatasetsResponse)
def get_available_datasets():
    """
    Scans the repository and returns all discovered retail dataset files
    (CSV, Excel) in raw and processed directories.
    """
    datasets = scan_datasets()
    return AvailableDatasetsResponse(
        total_datasets=len(datasets),
        datasets=datasets,
    )


@router.post("/profile", response_model=DatasetProfileResponse)
def profile_dataset(request: DatasetProfileRequest):
    """
    Profiles a specified dataset file or the primary repository dataset.
    Detects column mapping to canonical retail schema, calculates quality metrics,
    and evaluates suitability for 8 DMDW analytical tasks.
    """
    target_path: Optional[Path] = None

    if request.file_path:
        # Check relative to project root first, then absolute
        p = Path(request.file_path)
        if not p.is_absolute():
            p = settings.PROJECT_ROOT / p
        if not p.exists():
            raise HTTPException(
                status_code=404,
                detail=f"Requested dataset file not found: {request.file_path}",
            )
        target_path = p
    else:
        # Default to first available file: prefer raw Excel, then processed CSV
        available = scan_datasets()
        if not available:
            raise HTTPException(
                status_code=404,
                detail="No retail dataset files found in repository data/raw or data/processed.",
            )
        # Prefer raw Excel if present, else first available
        raw_excels = [d for d in available if d.category == "raw" and d.is_excel]
        if raw_excels:
            target_path = Path(raw_excels[0].absolute_path)
        else:
            target_path = Path(available[0].absolute_path)

    try:
        report = profiler.profile_dataset(
            source=target_path,
            sheet_name=request.sheet_name,
            sample_size=request.sample_size,
            save_report=request.save_report,
        )
        return report
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Profiling failed on {target_path.name}: {str(e)}",
        )


@router.post("/profile/upload", response_model=DatasetProfileResponse)
async def profile_uploaded_dataset(
    file: UploadFile = File(..., description="Retail transaction CSV or Excel file to profile"),
    sheet_name: Optional[str] = Form(None, description="Optional sheet name for Excel uploads"),
    sample_size: Optional[int] = Form(None, description="Optional max rows to load for fast preview"),
    save_report: bool = Form(True, description="Whether to save the generated report"),
):
    """
    Accepts an uploaded CSV or Excel dataset and performs full profiling and suitability assessment.
    """
    extension = Path(file.filename).suffix.lower()
    if extension not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{extension}'. Please upload a CSV (.csv) or Excel (.xlsx, .xls) file.",
        )

    try:
        content = await file.read()
        import io
        stream = io.BytesIO(content)

        report = profiler.profile_dataset(
            source=stream,
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=file.filename,
            save_report=save_report,
        )
        return report
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Profiling failed for uploaded file '{file.filename}': {str(e)}",
        )


@router.get("/profile/latest")
def get_latest_profile():
    """
    Retrieves the most recently saved profiling report JSON from outputs/profiling/.
    """
    latest_file = settings.PROFILING_DIR / "latest_profile.json"
    if not latest_file.exists():
        raise HTTPException(
            status_code=404,
            detail="No profiling reports have been generated yet. Run POST /api/datasets/profile first.",
        )

    try:
        with open(latest_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to read latest profile: {str(e)}",
        )


@router.post("/inspect")
async def inspect_uploaded_dataset(
    file: UploadFile = File(..., description="CSV or Excel file to inspect"),
    sheet_name: Optional[str] = Form(None),
    sample_size: Optional[int] = Form(None),
):
    """
    Validates upload, infers column roles, detects missing values, and returns data preview.
    """
    ext = Path(file.filename).suffix.lower()
    if ext not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext}'. Only CSV (.csv) and Excel (.xlsx, .xls) are supported.",
        )
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is completely empty (0 bytes).")

    try:
        df, meta = DatasetLoader.load_data(
            source=io.BytesIO(content),
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=file.filename,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to inspect uploaded file: {str(e)}")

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
        "filename": file.filename,
        "format": ext,
        "size_bytes": len(content),
        "size_formatted": format_bytes(len(content)),
        "row_count": len(df),
        "column_count": df.shape[1],
        "column_names": list(df.columns),
        "inferred_roles": roles,
        "missing_statistics": missing_stats,
        "sample_records": df.head(5).to_dict(orient="records"),
    }


@router.post("/feasibility")
async def assess_dataset_feasibility(
    file: UploadFile = File(..., description="CSV or Excel file to evaluate"),
    sheet_name: Optional[str] = Form(None),
):
    """
    Evaluates dataset against the 13-workload analytical capability registry
    and returns a structured feasibility report with 4 statuses and 5 detailed explanations.
    """
    ext = Path(file.filename).suffix.lower()
    if ext not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{ext}'. Upload .csv, .xlsx, or .xls.",
        )
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    try:
        df, meta = DatasetLoader.load_data(
            source=io.BytesIO(content),
            sheet_name=sheet_name,
            filename=file.filename,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to parse file: {str(e)}")

    schema_info = profiler.schema_detector.detect_schema(list(df.columns))
    quality_metrics = profiler._calculate_retail_metrics(df, schema_info["mapped_columns"])
    feasibility = SuitabilityEvaluator.evaluate_capability_registry(
        df=df,
        mapped_cols=schema_info["mapped_columns"],
        quality_metrics=quality_metrics,
    )

    supported = [k for k, v in feasibility.items() if v["status"] == "Supported"]
    limited = [k for k, v in feasibility.items() if v["status"] == "Supported with limitations"]
    unsupported = [k for k, v in feasibility.items() if v["status"] == "Not supported"]
    needs_confirm = [k for k, v in feasibility.items() if v["status"] == "Needs user confirmation"]

    return {
        "filename": file.filename,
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


@router.post("/plan-cleaning")
async def plan_dataset_cleaning(
    file: UploadFile = File(..., description="CSV or Excel file to plan cleaning for"),
    domain_override: Optional[str] = Form(None),
):
    """
    Generates a dataset-tailored cleaning plan without modifying or deleting data.
    """
    ext = Path(file.filename).suffix.lower()
    if ext not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(status_code=400, detail=f"Unsupported format '{ext}'.")
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    try:
        df, meta = DatasetLoader.load_data(source=io.BytesIO(content), filename=file.filename)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Inspection failed: {str(e)}")

    cfg = CleaningConfig(domain_override=domain_override)
    plan = cleaner.generate_cleaning_plan(df, config=cfg)
    return plan


@router.post("/universal-upload", response_model=UniversalUploadResponse)
async def universal_upload_and_clean(
    file: UploadFile = File(..., description="Any CSV or Excel dataset to ingest and clean"),
    dataset_id: Optional[str] = Form(None),
    set_as_active: bool = Form(True),
    domain_override: Optional[str] = Form(None),
    remove_exact_duplicates: bool = Form(True),
    impute_numeric_strategy: str = Form("keep"),
    impute_categorical_strategy: str = Form("fill_unknown"),
):
    """
    MANDATORY UNIVERSAL INGESTION ENDPOINT:
    Accepts any uploaded tabular dataset (retail, generic numerical, time series),
    preserves raw file in data/raw/, generates a tailored cleaning plan,
    cleans the data non-destructively, saves the cleaned version in data/processed/,
    evaluates analytical feasibility, and registers the dataset.
    """
    ext = Path(file.filename).suffix.lower()
    if ext not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(status_code=400, detail=f"Unsupported format '{ext}'.")

    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")

    # Clean unique ID
    base_id = dataset_id or sanitize_dataset_id(file.filename)
    target_id = base_id
    counter = 1
    while registry.get_dataset(target_id) and registry.get_dataset(target_id).get("raw_path") != str(settings.DATA_RAW_DIR / f"{target_id}_{file.filename}"):
        target_id = f"{base_id}_{counter}"
        counter += 1

    # Preserve raw data without modification
    raw_dest = settings.DATA_RAW_DIR / f"{target_id}_{file.filename}"
    settings.DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)
    with open(raw_dest, "wb") as f:
        f.write(content)

    # Load raw data
    try:
        df_raw, meta = DatasetLoader.load_data(source=raw_dest, filename=file.filename)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to load dataset: {str(e)}")

    # Build Cleaning Config
    cfg = CleaningConfig(
        domain_override=domain_override,
        remove_exact_duplicates=remove_exact_duplicates,
        impute_numeric_strategy=impute_numeric_strategy,
        impute_categorical_strategy=impute_categorical_strategy,
    )

    plan = cleaner.generate_cleaning_plan(df_raw, config=cfg)
    df_cleaned, clean_report = cleaner.clean_dataset(df_raw, config=cfg)

    # Save cleaned file
    cleaned_dest = settings.DATA_PROCESSED_DIR / f"{target_id}_cleaned.csv"
    settings.DATA_PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    df_cleaned.to_csv(cleaned_dest, index=False, encoding="utf-8")

    # Evaluate analytical feasibility
    schema_info = profiler.schema_detector.detect_schema(list(df_cleaned.columns))
    quality_metrics = profiler._calculate_retail_metrics(df_cleaned, schema_info["mapped_columns"])
    feasibility = SuitabilityEvaluator.evaluate_capability_registry(
        df=df_cleaned,
        mapped_cols=schema_info["mapped_columns"],
        quality_metrics=quality_metrics,
    )

    # Register in dataset catalog
    suitability_summary = {k: v["status"] for k, v in feasibility.items()}
    registry.register_dataset(
        dataset_id=target_id,
        name=file.filename,
        raw_path=str(raw_dest),
        cleaned_path=str(cleaned_dest),
        format=ext,
        size_bytes=len(content),
        can_be_analyzed=True,
        suitability_summary=suitability_summary,
        cleaning_status="cleaned",
        is_active=set_as_active,
        metrics={
            "initial_rows": clean_report["summary_metrics"]["initial_rows"],
            "cleaned_rows": clean_report["summary_metrics"]["cleaned_rows"],
            "rows_removed": clean_report["summary_metrics"]["rows_removed"],
            "dataset_domain": clean_report["summary_metrics"]["dataset_domain"],
        },
    )

    roles = ColumnRoleDetector.infer_column_roles(df_cleaned)
    preview = {
        "row_count": len(df_cleaned),
        "column_count": df_cleaned.shape[1],
        "column_names": list(df_cleaned.columns),
        "inferred_roles": roles,
        "sample_records": df_cleaned.head(5).to_dict(orient="records"),
    }

    return UniversalUploadResponse(
        success=True,
        dataset_id=target_id,
        filename=file.filename,
        format=ext,
        size_bytes=len(content),
        dataset_domain=clean_report["summary_metrics"]["dataset_domain"],
        summary_metrics=clean_report["summary_metrics"],
        data_preview=preview,
        feasibility_report=feasibility,
        cleaning_plan=plan,
        registered_in_catalog=True,
        is_active_for_olap=set_as_active,
    )


@router.delete("/{dataset_id}")
def delete_dataset_endpoint(dataset_id: str, delete_files: bool = Query(True)):
    """
    Removes a dataset from the registry and drops it from the dropdown.
    Optionally deletes its associated raw and processed data files.
    """
    ds = registry.get_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' not found.")

    success = registry.delete_dataset(dataset_id, delete_files=delete_files)
    if not success:
        raise HTTPException(status_code=500, detail=f"Failed to delete dataset '{dataset_id}'.")

    return {
        "status": "success",
        "dataset_id": dataset_id,
        "message": f"Dataset '{dataset_id}' was removed successfully.",
        "active_dataset": registry.get_active_dataset(),
    }

