"""
Smart Retail Intelligence — OLAP API Router (v2)
Powered by DuckDB Embedded OLAP SQL Engine.
Supports ANSI SQL GROUP BY ROLLUP, CUBE, GROUPING SETS, and GROUPING() flags.
Zero fake data: all metrics, dimensions, dates, and hierarchies are computed from data.
"""

from __future__ import annotations

import io
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from src.config import settings
from src.preprocessing.dataset_registry import registry, sanitize_dataset_id
from src.warehouse.duckdb_engine import (
    DuckDBWarehouse,
    DuckDBOlapEngine,
    OlapState,
    OlapLevels,
    OlapFilters,
    OlapFocus,
    op_rollup,
    op_drilldown,
    op_slice,
    op_dice,
    op_pivot,
    op_cube_toggle,
)

router = APIRouter(tags=["Phase 9: SQL & In-Memory OLAP Engine"])


# ── Request / Response Models ─────────────────────────────────────────────────

class OlapQueryRequest(BaseModel):
    """Full OLAP query request. The frontend sends the current state object."""
    state: OlapState = Field(default_factory=OlapState)
    operation: Optional[str] = Field(
        None,
        description="If set, apply this operation before querying: "
                    "rollup, drilldown, slice, dice, pivot, cube"
    )
    op_params: Optional[dict] = Field(
        None,
        description="Parameters for the operation (axis, member, filters, swap)"
    )


class OlapOperationRequest(BaseModel):
    """Apply an operation to a state and return the new state + query results."""
    state: OlapState
    operation: str  # rollup, drilldown, slice, dice, pivot, cube
    params: dict = Field(default_factory=dict)


# ── Main Query Endpoint ──────────────────────────────────────────────────────

@router.post("/olap/query", summary="Execute OLAP Query")
def olap_query(req: OlapQueryRequest) -> Dict[str, Any]:
    """
    Execute an OLAP query. Optionally applies an operation first.
    Returns axes, cells, totals, SQL, and metadata.
    """
    state = req.state

    # Fallback to active dataset if dataset_id is empty
    if not state.dataset_id or state.dataset_id in ("active", "default"):
        active = registry.get_active_dataset()
        state.dataset_id = active.get("dataset_id", "online_retail_ii") if active else "online_retail_ii"

    # Apply operation if requested
    if req.operation:
        state = _apply_operation(state, req.operation, req.op_params or {})

    try:
        result = DuckDBOlapEngine.query(state)
        result["state"] = state.model_dump()
        return result
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"OLAP SQL execution failed: {str(exc)}"
        )


@router.post("/olap/operate", summary="Apply OLAP Operation")
def olap_operate(req: OlapOperationRequest) -> Dict[str, Any]:
    """
    Apply an OLAP operation to the given state and return:
    - new_state: the transformed state
    - query result for that new state
    """
    new_state = _apply_operation(req.state, req.operation, req.params)
    try:
        result = DuckDBOlapEngine.query(new_state)
        result["state"] = new_state.model_dump()
        return result
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"OLAP operation '{req.operation}' failed: {str(exc)}"
        )


def _apply_operation(state: OlapState, operation: str, params: dict) -> OlapState:
    """Apply a named OLAP operation to the state."""
    op = operation.lower().strip()
    if op == "rollup":
        axis = params.get("axis", "time")
        return op_rollup(state, axis)
    elif op == "drilldown":
        axis = params.get("axis", "time")
        member = params.get("member")
        return op_drilldown(state, axis, member)
    elif op == "slice":
        axis = params.get("axis", "time")
        value = params.get("value", "")
        return op_slice(state, axis, value)
    elif op == "dice":
        filters = params.get("filters", {})
        return op_dice(state, filters)
    elif op == "pivot":
        swap = params.get("swap")
        return op_pivot(state, swap)
    elif op in ("cube", "grouping_sets", "toggle_subtotals"):
        return op_cube_toggle(state)
    else:
        return state


# ── Filter Options ────────────────────────────────────────────────────────────

@router.get("/olap/filters", summary="Get OLAP Filter Options")
@router.get("/filters", include_in_schema=False)
def get_filter_options(
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> Dict[str, Any]:
    """
    Return available years, quarters, months, countries, and products
    strictly computed from the loaded dataset. No hardcoded fake data.
    """
    target_id = dataset_id or "online_retail_ii"
    if target_id in ("active", "default"):
        active = registry.get_active_dataset()
        target_id = active.get("dataset_id", "online_retail_ii") if active else "online_retail_ii"

    try:
        filters = DuckDBOlapEngine.get_filter_options(target_id)
        # Compatibility aliases
        filters["regions"] = filters.get("countries", [])
        filters["categories"] = ["All"]
        return filters
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Failed to fetch filter options: {str(exc)}"
        )


# ── KPIs ──────────────────────────────────────────────────────────────────────

@router.get("/olap/kpis", summary="Get OLAP KPIs")
@router.get("/kpis", include_in_schema=False)
def get_kpis(
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> Dict[str, Any]:
    """Return grand total revenue, invoices, quantity directly from fact_sales."""
    target_id = dataset_id or "online_retail_ii"
    if target_id in ("active", "default"):
        active = registry.get_active_dataset()
        target_id = active.get("dataset_id", "online_retail_ii") if active else "online_retail_ii"

    try:
        kpis = DuckDBOlapEngine.get_kpis(target_id)
        return kpis
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Failed to fetch KPIs: {str(exc)}"
        )


# ── CSV Upload & Warehouse Build ─────────────────────────────────────────────

@router.post("/olap/upload-csv", summary="Upload CSV for 3D OLAP Cube & Warehouse")
@router.post("/data/upload-csv", include_in_schema=False)
async def upload_cube_csv(
    file: UploadFile = File(...),
    dataset_name: Optional[str] = Form(None),
    apply_cleaning_rules: bool = Form(False),
    set_as_active: bool = Form(True),
) -> Dict[str, Any]:
    """
    Upload CSV dataset, validate headers and data types, build DuckDB star schema,
    register dataset, and return validation summary report.
    """
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a valid .csv file.")

    content = await file.read()
    if not content or len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded CSV file is empty (0 bytes).")

    # Generate unique dataset_id
    base_id = sanitize_dataset_id(dataset_name or file.filename)
    timestamp_suffix = datetime.now().strftime("%Y%m%d_%H%M%S")
    dataset_id = f"ds_{base_id}_{timestamp_suffix}"

    # Save CSV file to data/raw
    settings.DATA_RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_csv_path = settings.DATA_RAW_DIR / f"{dataset_id}_{file.filename}"
    with open(raw_csv_path, "wb") as f:
        f.write(content)

    try:
        # Build DuckDB warehouse & star schema
        validation_report = DuckDBWarehouse.build_warehouse_from_csv(
            csv_path=raw_csv_path,
            dataset_id=dataset_id,
            apply_cleaning_rules=apply_cleaning_rules,
        )

        # Register in dataset registry
        registry.register_dataset(
            dataset_id=dataset_id,
            name=dataset_name or file.filename,
            raw_path=str(raw_csv_path),
            cleaned_path=str(raw_csv_path),
            format=".csv",
            size_bytes=len(content),
            can_be_analyzed=True,
            suitability_summary={"olap": "SUPPORTED", "warehouse": "STAR_SCHEMA"},
            cleaning_status="cleaned" if apply_cleaning_rules else "loaded_as_is",
            is_active=set_as_active,
            metrics={
                "cleaned_rows": validation_report["rows_loaded"],
                "unique_invoices": validation_report["metrics"]["invoices_count"],
                "unique_customers": validation_report["metrics"]["customers_count"],
                "total_revenue": float(validation_report["metrics"]["total_revenue"]),
            },
        )

        return {
            "status": "success",
            "dataset_id": dataset_id,
            "filename": file.filename,
            "dimensions": ["time", "geo", "product"],
            "validation_report": validation_report,
            "is_active_for_olap": set_as_active,
        }

    except ValueError as ve:
        # Fallback for generic or pre-aggregated tabular CSVs
        try:
            import pandas as pd
            uploaded_df = pd.read_csv(raw_csv_path)
            if uploaded_df.empty:
                raise HTTPException(status_code=400, detail="Uploaded CSV contains no rows.")
            from src.warehouse.olap_engine import OLAPEngine
            engine = OLAPEngine(df=uploaded_df)
            config = engine.get_cube_config()
            config["status"] = "success"
            config["dataset_id"] = dataset_id
            config["filename"] = file.filename
            config["rows"] = len(uploaded_df)
            config["columns"] = list(uploaded_df.columns)
            config["is_active_for_olap"] = set_as_active
            return config
        except Exception:
            raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Warehouse star-schema build failed: {str(exc)}"
        )


# ── Datasets Management for OLAP ─────────────────────────────────────────────

@router.get("/olap/datasets", summary="List Available OLAP Datasets")
def list_olap_datasets() -> Dict[str, Any]:
    """Returns all datasets available for multidimensional OLAP querying."""
    # Ensure online_retail_ii exists in DuckDB if not already present
    try:
        db_path = DuckDBWarehouse.get_db_path("online_retail_ii")
        if not db_path.exists() and settings.CLEANED_DATA_FILE.exists():
            DuckDBWarehouse.build_warehouse_from_csv(
                settings.CLEANED_DATA_FILE,
                dataset_id="online_retail_ii",
                apply_cleaning_rules=False,
            )
    except Exception:
        pass

    datasets_list = registry.get_all_datasets()
    active = registry.get_active_dataset()
    active_id = active.get("dataset_id") if active else None

    # Filter to datasets that have a warehouse or can be queried
    valid_datasets = []
    for d in datasets_list:
        d_id = d.get("dataset_id")
        has_duckdb = DuckDBWarehouse.get_db_path(d_id).exists()
        valid_datasets.append({
            "dataset_id": d_id,
            "name": d.get("name"),
            "rows": d.get("metrics", {}).get("cleaned_rows", 0),
            "invoices": d.get("metrics", {}).get("unique_invoices", 0),
            "total_revenue": d.get("metrics", {}).get("total_revenue", 0.0),
            "created_at": d.get("created_at"),
            "is_active": (d_id == active_id),
            "warehouse_ready": has_duckdb,
        })

    return {
        "status": "success",
        "active_dataset_id": active_id,
        "datasets": valid_datasets,
    }


@router.post("/olap/datasets/{dataset_id}/activate", summary="Activate Dataset for OLAP")
def activate_olap_dataset(dataset_id: str) -> Dict[str, Any]:
    """Sets a dataset as the active dataset for OLAP and dashboard analytics."""
    ds = registry.get_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' not found.")

    # Ensure duckdb exists
    db_path = DuckDBWarehouse.get_db_path(dataset_id)
    if not db_path.exists():
        raw_p = ds.get("cleaned_path") or ds.get("raw_path")
        if raw_p and Path(raw_p).exists() and Path(raw_p).suffix.lower() == ".csv":
            DuckDBWarehouse.build_warehouse_from_csv(Path(raw_p), dataset_id)
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Warehouse database for '{dataset_id}' is not built and source CSV is unavailable."
            )

    registry.set_active_dataset(dataset_id)
    return {
        "status": "success",
        "dataset_id": dataset_id,
        "message": f"Dataset '{dataset_id}' activated for OLAP.",
    }


@router.delete("/olap/datasets/{dataset_id}", summary="Delete OLAP Dataset")
def delete_olap_dataset(dataset_id: str) -> Dict[str, Any]:
    """Deletes dataset metadata and drops DuckDB database file."""
    if dataset_id == "online_retail_ii":
        raise HTTPException(status_code=400, detail="Cannot delete default benchmark dataset.")

    # Delete DuckDB file
    db_path = DuckDBWarehouse.get_db_path(dataset_id)
    if db_path.exists():
        try:
            db_path.unlink()
        except Exception:
            pass

    success = registry.delete_dataset(dataset_id, delete_files=True)
    if not success:
        raise HTTPException(status_code=404, detail=f"Dataset '{dataset_id}' not found.")

    return {
        "status": "success",
        "dataset_id": dataset_id,
        "message": f"Dataset '{dataset_id}' deleted successfully.",
    }


# ── Legacy Compatibility Endpoints ────────────────────────────────────────────

@router.get("/olap/cube-config", summary="Get 3D OLAP Cube Dimensions & Metrics")
@router.get("/cube-config", include_in_schema=False)
def get_cube_config(
    dataset_id: str | None = Query(None),
) -> Dict[str, Any]:
    """Return cube configuration for legacy compatibility."""
    from src.warehouse.olap_engine import OLAPEngine
    try:
        engine = OLAPEngine(dataset_id=dataset_id)
        cfg = engine.get_cube_config()
    except Exception:
        cfg = {
            "dimensions": ["month_name", "country", "day_of_week"],
            "metrics": ["total_revenue", "quantity"],
            "defaults": {"x": "month_name", "y": "country", "z": "day_of_week", "metric": "total_revenue"},
            "axis_values": {},
        }
    target_id = dataset_id or "online_retail_ii"
    try:
        filters = DuckDBOlapEngine.get_filter_options(target_id)
        kpis = DuckDBOlapEngine.get_kpis(target_id)
        cfg["filter_options"] = filters
        cfg["kpis"] = kpis
    except Exception:
        pass
    return cfg


@router.get("/olap/3d-cube", summary="Get 3D OLAP Cube Data (Legacy)")
@router.get("/3d-cube", include_in_schema=False)
def get_3d_olap_data_legacy(
    x_dim: str | None = Query(None),
    y_dim: str | None = Query(None),
    z_dim: str | None = Query(None),
    metric: str = Query("total_revenue"),
    x_values: str | None = Query(None),
    y_values: str | None = Query(None),
    z_values: str | None = Query(None),
    block_limit: int = Query(5000),
    operation: str = Query("rollup"),
    region: str = Query("All"),
    category: str = Query("All"),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    dataset_id: str | None = Query(None),
) -> Dict[str, Any]:
    """Legacy GET endpoint for 3D spatial blocks."""
    from src.warehouse.olap_engine import OLAPEngine
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_3d_olap_data(
        x_dim=x_dim,
        y_dim=y_dim,
        z_dim=z_dim,
        metric=metric,
        x_values=x_values,
        y_values=y_values,
        z_values=z_values,
        block_limit=block_limit,
        operation=operation,
        region=region,
        category=category,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/olap/analytics", summary="Execute Analytical OLAP Aggregation (Legacy)")
@router.get("/analytics", include_in_schema=False)
def get_olap_analytics_legacy(
    operation: str = Query("rollup"),
    region: str = Query("All"),
    category: str = Query("All"),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    slice_dimension: str = Query("category"),
    dataset_id: str | None = Query(None),
) -> Dict[str, Any]:
    """Legacy analytics endpoint."""
    from src.warehouse.olap_engine import OLAPEngine
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_olap_data(
        operation=operation,
        region=region,
        category=category,
        date_from=date_from,
        date_to=date_to,
        slice_dimension=slice_dimension,
    )
