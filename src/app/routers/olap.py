"""
Smart Retail Intelligence — OLAP API Router
Phase 9 & 10: SQL & In-Memory OLAP Multidimensional Operations and 3D Cube Visualizer API.
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from src.warehouse.olap_engine import OLAPEngine

router = APIRouter(tags=["Phase 9: SQL & In-Memory OLAP Engine"])


def parse_query_date(val: Any) -> date | None:
    if val is None or val == "" or str(val).strip() == "" or str(val).strip().lower() == "null":
        return None
    if isinstance(val, date):
        return val
    try:
        return pd.to_datetime(val).date()
    except Exception:
        return None


@router.get("/olap/cube-config", summary="Get 3D OLAP Cube Dimensions & Metrics")
@router.get("/cube-config", include_in_schema=False)
def get_cube_config(
    dataset_id: str | None = Query(None, description="Optional dataset ID from registry"),
) -> dict[str, Any]:
    """Return discovered dimensions, numeric measures, defaults, and axis options."""
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_cube_config()


@router.get("/olap/3d-cube", summary="Get 3D Spatial OLAP Cube Coordinates")
@router.get("/3d-cube", include_in_schema=False)
def get_3d_olap_data(
    x_dim: str | None = Query(None, description="Dimension mapped to X-axis"),
    y_dim: str | None = Query(None, description="Dimension mapped to Y-axis"),
    z_dim: str | None = Query(None, description="Dimension mapped to Z-axis"),
    metric: str = Query("total_revenue", description="Measure for block intensity"),
    x_values: str | None = Query(None, description="Comma-separated X-axis slice filter"),
    y_values: str | None = Query(None, description="Comma-separated Y-axis slice filter"),
    z_values: str | None = Query(None, description="Comma-separated Z-axis slice filter"),
    block_limit: int = Query(5000, ge=1, le=20000, description="Max cells rendered"),
    operation: str = Query("rollup", description="OLAP operation: rollup, drilldown, slice, dice, pivot"),
    region: str = Query("All", description="Region or country filter"),
    category: str = Query("All", description="Product category filter"),
    date_from: str | None = Query(None, description="Filter on or after date"),
    date_to: str | None = Query(None, description="Filter on or before date"),
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> dict[str, Any]:
    """Generate 3D spatial voxel coordinates (x, y, z), labels, and log-scaled intensity."""
    engine = OLAPEngine(dataset_id=dataset_id)
    parsed_date_from = parse_query_date(date_from)
    parsed_date_to = parse_query_date(date_to)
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
        date_from=parsed_date_from,
        date_to=parsed_date_to,
    )


@router.get("/olap/analytics", summary="Execute Analytical OLAP Aggregation")
@router.get("/analytics", include_in_schema=False)
def get_olap_analytics(
    operation: Literal["rollup", "drilldown", "slice", "dice", "pivot"] = Query(
        "rollup", description="OLAP operation: rollup, drilldown, slice, dice, or pivot."
    ),
    region: str = Query("All", description="Region or country code, or 'All'."),
    category: str = Query("All", description="Product category or 'All'."),
    date_from: str | None = Query(None, description="Filter transactions on/after this date."),
    date_to: str | None = Query(None, description="Filter transactions on/before this date."),
    slice_dimension: Literal["region", "category", "month"] = Query(
        "category", description="Dimension to group by for slice operation."
    ),
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> dict[str, Any]:
    """Execute Rollup, Drill-down, Slice, Dice, or Pivot on the dataset."""
    engine = OLAPEngine(dataset_id=dataset_id)
    parsed_date_from = parse_query_date(date_from)
    parsed_date_to = parse_query_date(date_to)
    return engine.get_olap_data(
        operation=operation,
        region=region,
        category=category,
        date_from=parsed_date_from,
        date_to=parsed_date_to,
        slice_dimension=slice_dimension,
    )


@router.get("/olap/filters", summary="Get OLAP Filter Options")
@router.get("/filters", include_in_schema=False)
def get_filter_options(
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> dict[str, Any]:
    """Return available categorical regions, product categories, and date bounds."""
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_filter_options()


@router.get("/olap/kpis", summary="Get OLAP Operational KPIs")
@router.get("/kpis", include_in_schema=False)
def get_olap_kpis(
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> dict[str, Any]:
    """Return total revenue, transactions, customers, and average order value."""
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_kpis()


@router.post("/olap/upload-csv", summary="Upload CSV for 3D OLAP Cube")
@router.post("/data/upload-csv", include_in_schema=False)
async def upload_cube_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload custom CSV dataset and return cube configuration."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Please upload a CSV file.")

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded CSV is empty.")

    try:
        uploaded_df = pd.read_csv(BytesIO(contents), on_bad_lines="skip")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Unable to parse uploaded CSV: {exc}") from exc

    if uploaded_df.empty:
        raise HTTPException(status_code=400, detail="Uploaded CSV contains no rows.")

    engine = OLAPEngine(df=uploaded_df)
    return engine.get_cube_config()
