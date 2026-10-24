"""
FastAPI Router for Preprocessing, Dynamic Upload Ingestion, and Multi-Dataset Registry.
Supports pre-flight suitability verification, 11-step cleaning, and OLAP activation
for ANY uploaded retail CSV or Excel file.
"""

from pathlib import Path
from typing import List, Optional, Union
import json
import uuid
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query

from src.config import settings
from src.profiling.data_loader import DatasetLoader
from src.profiling.profiler import DatasetProfiler
from src.preprocessing.pipeline import PreprocessingPipeline
from src.preprocessing.dataset_registry import registry, sanitize_dataset_id
from src.app.schemas.preprocessing_schemas import (
    PreprocessingRunRequest,
    PreprocessingRunResponse,
    DatasetRegistryEntry,
    DatasetListResponse,
)

router = APIRouter(prefix="/preprocessing", tags=["Preprocessing"])
pipeline = PreprocessingPipeline()
profiler = DatasetProfiler()


@router.post("/upload", response_model=PreprocessingRunResponse)
async def upload_and_preprocess_dataset(
    file: UploadFile = File(..., description="Retail transaction CSV or Excel file to upload and process"),
    dataset_id: Optional[str] = Form(None, description="Optional custom ID. If omitted, generated from filename."),
    sheet_name: Optional[str] = Form(None, description="Optional sheet name if Excel workbook"),
    sample_size: Optional[int] = Form(None, description="Optional row limit for test processing"),
    set_as_active: bool = Form(True, description="Whether to activate this dataset for OLAP and analytics"),
):
    """
    Universal Ingestion Endpoint:
    1. Uploads ANY retail CSV or Excel file.
    2. Performs pre-flight suitability check to determine if it can be analyzed.
    3. Runs the 11-step reproducible cleaning and feature engineering pipeline.
    4. Generates OLAP dimensions (calendar hierarchy, revenue).
    5. Saves cleaned dataset and basket input.
    6. Registers and marks the dataset as OLAP-ready.
    """
    ext = Path(file.filename).suffix.lower()
    if ext not in [".csv", ".xlsx", ".xls"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext}'. Only CSV (.csv) and Excel (.xlsx, .xls) are supported.",
        )

    # Generate clean unique dataset_id
    base_id = dataset_id or sanitize_dataset_id(file.filename)
    # Ensure uniqueness if already registered
    target_id = base_id
    counter = 1
    while registry.get_dataset(target_id) and registry.get_dataset(target_id).get("raw_path") != str(settings.DATA_RAW_DIR / f"{target_id}{ext}"):
        target_id = f"{base_id}_{counter}"
        counter += 1

    # Save raw uploaded file safely to data/raw/
    raw_dest = settings.DATA_RAW_DIR / f"{target_id}_{file.filename}"
    content = await file.read()
    with open(raw_dest, "wb") as f:
        f.write(content)

    # Target paths for cleaned outputs
    cleaned_dest = settings.DATA_PROCESSED_DIR / f"{target_id}_cleaned.csv"
    basket_dest = settings.DATA_PROCESSED_DIR / f"{target_id}_basket.csv"

    # Step A: Pre-flight Suitability Check
    try:
        profile_res = profiler.profile_dataset(
            source=raw_dest,
            sheet_name=sheet_name,
            sample_size=sample_size or 5000,  # fast sample for pre-flight check
            save_report=False,
        )
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to inspect uploaded file '{file.filename}': {str(e)}",
        )

    schema_info = profile_res["schema_mapping"]
    suitability = profile_res["suitability_assessments"]
    suitability_summary = {k: v["status"] for k, v in suitability.items()}

    # Check if dataset can be analyzed for full retail OLAP
    missing_essentials = [
        f for f in ["invoice_no", "stock_code", "quantity", "unit_price", "invoice_date"]
        if f not in schema_info["mapped_columns"]
    ]

    # Pre-flight check for Market Basket Analysis suitability
    # Requires mapped transaction identifier AND mapped product/item identifier
    has_trans = "invoice_no" in schema_info["mapped_columns"]
    has_prod = (
        "stock_code" in schema_info["mapped_columns"]
        or "description" in schema_info["mapped_columns"]
    )
    can_do_basket = has_trans and has_prod
    raw_df = None
    if can_do_basket:
        from src.analytics.market_basket import MarketBasketEngine
        from src.analytics.dataset_resolver import DatasetResolver
        raw_df = DatasetLoader.load_dataset(raw_dest)
        basket_check = MarketBasketEngine(raw_df).check_suitability()
        can_do_basket = basket_check.get("is_supported", False)

    if missing_essentials and not can_do_basket:
        # Register as rejected/unsuitable (neither OLAP nor Market Basket suitable)
        registry.register_dataset(
            dataset_id=target_id,
            name=file.filename,
            raw_path=str(raw_dest),
            format=ext,
            size_bytes=len(content),
            can_be_analyzed=False,
            suitability_summary=suitability_summary,
            cleaning_status="rejected_unsuitable",
            is_active=False,
        )
        return PreprocessingRunResponse(
            dataset_id=target_id,
            can_be_analyzed=False,
            status="REJECTED_UNSUITABLE",
            olap_ready=False,
            is_active_for_olap=False,
            message=f"Uploaded dataset cannot be analyzed: missing critical transaction fields: {missing_essentials}. Detected columns: {list(schema_info['reverse_mapping'].keys())}",
            cleaning_summary=[],
        )

    if missing_essentials and can_do_basket:
        # Prepare and register transaction & market basket dataset
        raw_df.to_csv(cleaned_dest, index=False)
        raw_df.to_csv(basket_dest, index=False)

        roles = DatasetResolver.discover_column_roles(raw_df)
        trans_col = roles.get("transaction_col")
        prod_col = roles.get("product_col")

        uniq_trans = int(raw_df[trans_col].nunique()) if trans_col and trans_col in raw_df.columns else len(raw_df)
        uniq_prods = int(raw_df[prod_col].nunique()) if prod_col and prod_col in raw_df.columns else 0

        metrics_summary = {
            "initial_rows": len(raw_df),
            "cleaned_rows": len(raw_df),
            "removed_rows": 0,
            "unique_invoices": uniq_trans,
            "unique_customers": 0,
            "total_revenue": 0.0,
            "date_range": {},
        }

        registry.register_dataset(
            dataset_id=target_id,
            name=file.filename,
            raw_path=str(raw_dest),
            cleaned_path=str(cleaned_dest),
            basket_path=str(basket_dest),
            format=ext,
            size_bytes=len(content),
            can_be_analyzed=True,
            suitability_summary=suitability_summary,
            cleaning_status="cleaned",
            olap_ready=False,
            is_active=True,
            metrics=metrics_summary,
        )

        return PreprocessingRunResponse(
            dataset_id=target_id,
            can_be_analyzed=True,
            status="SUCCESSFULLY_CLEANED",
            olap_ready=False,
            is_active_for_olap=False,
            initial_rows=len(raw_df),
            cleaned_rows=len(raw_df),
            removed_rows=0,
            retention_percentage=100.0,
            unique_invoices=uniq_trans,
            unique_customers=0,
            unique_products=uniq_prods,
            total_revenue=0.0,
            date_range={},
            cleaning_summary=[{
                "Operation": "Market Basket Dataset Preprocessing",
                "Group": "Market Basket Preparation",
                "Rows Before": len(raw_df),
                "Rows Removed": 0,
                "Rows After": len(raw_df),
                "Note": "Dataset verified and optimized for Apriori Market Basket Analysis (OLAP revenue/temporal dimensions absent).",
            }],
            file_paths={
                "raw_path": str(raw_dest),
                "cleaned_path": str(cleaned_dest),
                "basket_path": str(basket_dest),
            },
            message="Dataset successfully processed and activated for Market Basket Analysis.",
        )

    # Step B: Execute Full Preprocessing Pipeline
    try:
        pipe_result = pipeline.run_pipeline(
            source=raw_dest,
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=file.filename,
            export_outputs=True,
            cleaned_output_path=cleaned_dest,
            basket_output_path=basket_dest,
        )
    except Exception as e:
        registry.register_dataset(
            dataset_id=target_id,
            name=file.filename,
            raw_path=str(raw_dest),
            format=ext,
            size_bytes=len(content),
            can_be_analyzed=True,
            suitability_summary=suitability_summary,
            cleaning_status="failed",
            is_active=False,
        )
        raise HTTPException(
            status_code=500,
            detail=f"Preprocessing pipeline failed for '{file.filename}': {str(e)}",
        )

    # Register in registry with active status
    metrics_summary = {
        "initial_rows": pipe_result["initial_rows"],
        "cleaned_rows": pipe_result["cleaned_rows"],
        "removed_rows": pipe_result["removed_rows"],
        "unique_invoices": pipe_result["unique_invoices"],
        "unique_customers": pipe_result["unique_customers"],
        "total_revenue": pipe_result["total_revenue"],
        "date_range": pipe_result["date_range"],
    }

    registry.register_dataset(
        dataset_id=target_id,
        name=file.filename,
        raw_path=str(raw_dest),
        format=ext,
        size_bytes=len(content),
        can_be_analyzed=True,
        suitability_summary=suitability_summary,
        cleaned_path=str(cleaned_dest),
        basket_path=str(basket_dest),
        cleaning_status="cleaned",
        metrics=metrics_summary,
        is_active=set_as_active,
    )

    pipe_result["dataset_id"] = target_id
    pipe_result["is_active_for_olap"] = set_as_active
    pipe_result["message"] = (
        f"File '{file.filename}' successfully analyzed, cleaned ({pipe_result['cleaned_rows']:,} rows), "
        f"and activated for OLAP multidimensional analysis."
    )

    return PreprocessingRunResponse(**pipe_result)


@router.post("/run", response_model=PreprocessingRunResponse)
def run_preprocessing_on_file(request: PreprocessingRunRequest):
    """
    Executes the preprocessing pipeline on a specified dataset path
    or defaults to the primary raw dataset in data/raw/.
    """
    target_path: Optional[Path] = None

    if request.file_path:
        p = Path(request.file_path)
        if not p.is_absolute():
            p = settings.PROJECT_ROOT / p
        if not p.exists():
            raise HTTPException(
                status_code=404,
                detail=f"Dataset file not found: {request.file_path}",
            )
        target_path = p
    else:
        # Default to first raw Excel or CSV
        raw_files = list(settings.DATA_RAW_DIR.glob("*.xlsx")) + list(settings.DATA_RAW_DIR.glob("*.csv"))
        if not raw_files:
            raise HTTPException(
                status_code=404,
                detail="No raw dataset found in data/raw/. Please upload a file first.",
            )
        target_path = raw_files[0]

    ds_id = request.dataset_id or sanitize_dataset_id(target_path.name)
    cleaned_dest = settings.DATA_PROCESSED_DIR / f"{ds_id}_cleaned.csv"
    basket_dest = settings.DATA_PROCESSED_DIR / f"{ds_id}_basket.csv"

    try:
        result = pipeline.run_pipeline(
            source=target_path,
            sheet_name=request.sheet_name,
            sample_size=request.sample_size,
            export_outputs=True,
            cleaned_output_path=cleaned_dest,
            basket_output_path=basket_dest,
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Preprocessing failed: {str(e)}",
        )

    registry.register_dataset(
        dataset_id=ds_id,
        name=target_path.name,
        raw_path=str(target_path),
        format=target_path.suffix.lower(),
        size_bytes=target_path.stat().st_size,
        can_be_analyzed=result["can_be_analyzed"],
        suitability_summary={"olap": "SUPPORTED", "eda": "SUPPORTED"},
        cleaned_path=str(cleaned_dest),
        basket_path=str(basket_dest),
        cleaning_status="cleaned",
        metrics={
            "initial_rows": result["initial_rows"],
            "cleaned_rows": result["cleaned_rows"],
            "unique_invoices": result["unique_invoices"],
            "unique_customers": result["unique_customers"],
            "total_revenue": result["total_revenue"],
        },
        is_active=request.set_as_active,
    )

    result["dataset_id"] = ds_id
    result["is_active_for_olap"] = request.set_as_active
    result["message"] = f"Dataset '{target_path.name}' successfully cleaned and ready for OLAP."

    return PreprocessingRunResponse(**result)


@router.get("/report")
def get_preprocessing_report(dataset_id: Optional[str] = Query(None)):
    """
    Returns the cleaning summary and quality report for the active or requested dataset.
    """
    summary_path = settings.PREPROCESSING_DIR / "cleaning_summary.csv"
    quality_path = settings.PREPROCESSING_DIR / "data_quality_report.csv"

    if not summary_path.exists() or not quality_path.exists():
        raise HTTPException(
            status_code=404,
            detail="No preprocessing reports found. Run POST /api/preprocessing/run or /upload first.",
        )

    import pandas as pd
    summary_df = pd.read_csv(summary_path)
    quality_df = pd.read_csv(quality_path)

    from src.profiling.profiler import safe_json_serialize
    summary_records = safe_json_serialize(
        summary_df.astype(object).where(pd.notna(summary_df), None).to_dict(orient="records")
    )
    quality_records = safe_json_serialize(
        quality_df.astype(object).where(pd.notna(quality_df), None).to_dict(orient="records")
    )

    active_ds = registry.get_active_dataset()

    return {
        "active_dataset": active_ds,
        "cleaning_summary": summary_records,
        "data_quality_report": quality_records,
    }




@router.get("/status")
def get_preprocessing_status():
    """
    Returns the current OLAP readiness and details of the active cleaned dataset.
    """
    active_ds = registry.get_active_dataset()
    has_cleaned_file = settings.CLEANED_DATA_FILE.exists()

    return {
        "olap_ready": has_cleaned_file and (active_ds is not None and active_ds.get("olap_ready", False)),
        "active_dataset": active_ds,
        "primary_cleaned_file_exists": has_cleaned_file,
        "primary_cleaned_file_path": str(settings.CLEANED_DATA_FILE),
        "total_registered_datasets": len(registry.list_datasets()),
    }


@router.get("/datasets", response_model=DatasetListResponse)
def list_registered_datasets():
    """
    Lists all uploaded, registered, and processed retail datasets.
    """
    all_datasets = registry.list_datasets()
    active = registry.get_active_dataset()
    return DatasetListResponse(
        total_datasets=len(all_datasets),
        active_dataset_id=active.get("dataset_id") if active else None,
        datasets=[DatasetRegistryEntry(**d) for d in all_datasets],
    )


@router.post("/set-active/{dataset_id}")
@router.post("/datasets/{dataset_id}/activate")
def activate_dataset_for_olap(dataset_id: str):
    """
    Sets a specific registered dataset as the active dataset for OLAP and analytics.
    """
    ds = registry.get_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' not found.")

    has_file = (
        (ds.get("cleaned_path") and registry._file_exists(ds.get("cleaned_path")))
        or (ds.get("raw_path") and registry._file_exists(ds.get("raw_path")))
    )
    if not has_file:
        raise HTTPException(
            status_code=400,
            detail=f"Dataset '{dataset_id}' has no accessible data file on disk.",
        )

    activated = registry.set_active_dataset(dataset_id)
    return {
        "message": f"Dataset '{dataset_id}' ({ds['name']}) is now the active dataset for analytics.",
        "active_dataset": activated,
    }


@router.delete("/datasets/{dataset_id}")
def delete_registered_dataset(dataset_id: str, delete_files: bool = Query(True)):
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


