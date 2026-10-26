"""
Smart Retail Intelligence — OLAP API Router (v2)
Phase 9 & 10: SQL OLAP Operations and 3D Cube Visualizer API.

POST /api/olap/query   — main OLAP query endpoint (state-driven)
GET  /api/olap/filters  — available filter values
GET  /api/olap/kpis     — grand totals
GET  /api/olap/cube-config — legacy compatibility
GET  /api/olap/3d-cube  — legacy compatibility (redirects to /query)
GET  /api/olap/analytics — legacy compatibility
"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any, Literal, Optional, List

import pandas as pd
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from src.warehouse.olap_sql_engine import (
    OlapState, OlapLevels, OlapFilters,
    PandasOlapEngine,
    get_olap_filter_options, get_olap_kpis,
    op_rollup, op_drilldown, op_slice, op_dice, op_pivot, op_cube_toggle,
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
def olap_query(req: OlapQueryRequest) -> dict[str, Any]:
    """
    Execute an OLAP query. Optionally applies an operation first.
    Returns axes, cells, totals, SQL, and metadata.
    """
    state = req.state

    # Apply operation if requested
    if req.operation:
        state = _apply_operation(state, req.operation, req.op_params or {})

    result = PandasOlapEngine.query(state)
    result["state"] = state.model_dump()
    return result


@router.post("/olap/operate", summary="Apply OLAP Operation")
def olap_operate(req: OlapOperationRequest) -> dict[str, Any]:
    """
    Apply an OLAP operation to the given state and return:
    - new_state: the transformed state
    - query result for that new state
    """
    new_state = _apply_operation(req.state, req.operation, req.params)
    result = PandasOlapEngine.query(new_state)
    result["state"] = new_state.model_dump()
    return result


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
) -> dict[str, Any]:
    """Return available years, quarters, countries, products, and level options."""
    filters = get_olap_filter_options()
    filters["regions"] = filters.get("countries", [])
    filters["categories"] = ["All", "Home Decor", "Electronics", "Fashion", "Furniture", "Kitchen", "General"]
    filters["date_from"] = "2009-12-01"
    filters["date_to"] = "2011-12-09"
    return filters


# ── KPIs ──────────────────────────────────────────────────────────────────────

@router.get("/olap/kpis", summary="Get OLAP KPIs")
@router.get("/kpis", include_in_schema=False)
def get_kpis(
    dataset_id: str | None = Query(None, description="Optional dataset ID"),
) -> dict[str, Any]:
    """Return grand total revenue, invoices, quantity."""
    kpis = get_olap_kpis()
    if "total_revenue" not in kpis:
        kpis["total_revenue"] = float(kpis.get("grand_total_revenue", 0.0))
    return kpis


# ── Legacy Compatibility Endpoints ────────────────────────────────────────────
# These wrap the old GET-based API to keep existing non-OLAP code working.

def _parse_query_date(val: Any) -> date | None:
    if val is None:
        return None
    text = str(val).strip()
    if not text or text.lower() in {"null", "none", "nan", "n/a", "na", "undefined", "invalid date"}:
        return None
    try:
        parsed = pd.to_datetime(text, errors="coerce")
    except Exception:
        return None
    if pd.isna(parsed):
        return None
    return parsed.date()


@router.get("/olap/cube-config", summary="Get 3D OLAP Cube Dimensions & Metrics")
@router.get("/cube-config", include_in_schema=False)
def get_cube_config(
    dataset_id: str | None = Query(None),
) -> dict[str, Any]:
    """Return cube configuration for legacy compatibility."""
    from src.warehouse.olap_engine import OLAPEngine
    engine = OLAPEngine(dataset_id=dataset_id)
    return engine.get_cube_config()


@router.get("/olap/3d-cube", summary="Get 3D OLAP Cube Data (Legacy)")
@router.get("/3d-cube", include_in_schema=False)
def get_3d_olap_data_legacy(
    x_dim: str | None = Query(None),
    y_dim: str | None = Query(None),
    z_dim: str | None = Query(None),
    metric: str = Query("total_revenue"),
    operation: str = Query("rollup"),
    region: str = Query("All"),
    category: str = Query("All"),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    block_limit: int = Query(5000, ge=1, le=20000),
    dataset_id: str | None = Query(None),
    x_values: str | None = Query(None),
    y_values: str | None = Query(None),
    z_values: str | None = Query(None),
) -> dict[str, Any]:
    """Legacy GET endpoint. Translates params into OlapState and queries."""
    state = OlapState()

    # Map legacy dimensions to new system
    dim_to_axis = {
        "year": ("time", "year"), "quarter": ("time", "quarter"),
        "month": ("time", "month"), "month_name": ("time", "month"),
        "day": ("time", "day"),
        "country": ("geo", "country"), "region": ("geo", "country"),
        "stock_code": ("product", "product"), "category": ("product", "product"),
        "day_of_week": ("time", "day"),
    }

    if x_dim and x_dim in dim_to_axis:
        axis, level = dim_to_axis[x_dim]
        if axis == "time":
            state.levels.time = level

    if region and region != "All":
        state.filters.countries = [region]
    if category and category != "All":
        state.filters.products = [category]

    measure_map = {"total_revenue": "revenue", "quantity": "quantity"}
    state.measure = measure_map.get(metric, "revenue")

    result = PandasOlapEngine.query(state)

    # Transform response to legacy format
    blocks = []
    axes = result.get("axes", {})

    # Build coordinate maps
    axis_order = state.axis_order
    coord_maps = {}
    for a in axis_order:
        items = axes.get(a, [])
        coord_maps[a] = {item["key"]: idx for idx, item in enumerate(items)}

    for cell in result.get("cells", []):
        coords = cell.get("coords", {})
        x_key = coords.get(axis_order[0], "")
        y_key = coords.get(axis_order[1], "")
        z_key = coords.get(axis_order[2], "") if len(axis_order) > 2 else ""

        x_coord = coord_maps.get(axis_order[0], {}).get(x_key, 0)
        y_coord = coord_maps.get(axis_order[1], {}).get(y_key, 0)
        z_coord = coord_maps.get(axis_order[2], {}).get(z_key, 0) if len(axis_order) > 2 else 0

        rev = float(cell.get("revenue", "0"))
        qty = cell.get("quantity", 0)
        is_empty = cell.get("is_empty", False)

        max_rev = max(float(c.get("revenue", "0")) for c in result.get("cells", [{"revenue": "1"}]))
        if max_rev > 0 and rev > 0:
            import math
            intensity = min(1.0, math.log1p(rev) / math.log1p(max_rev))
        else:
            intensity = 0.0

        x_label = next((item["label"] for item in axes.get(axis_order[0], []) if item["key"] == x_key), x_key)
        y_label = next((item["label"] for item in axes.get(axis_order[1], []) if item["key"] == y_key), y_key)
        z_label = next((item["label"] for item in axes.get(axis_order[2], []) if item["key"] == z_key), z_key) if len(axis_order) > 2 else ""

        blocks.append({
            "x_label": x_label, "y_label": y_label, "z_label": z_label,
            "x_coord": x_coord, "y_coord": y_coord, "z_coord": z_coord,
            "revenue": round(rev, 2), "quantity": qty,
            "intensity": intensity, "is_empty": is_empty,
        })

    return {
        "dimensions": {"x": axis_order[0], "y": axis_order[1] if len(axis_order) > 1 else None,
                       "z": axis_order[2] if len(axis_order) > 2 else None, "metric": metric},
        "axes": {
            "x_labels": [item["label"] for item in axes.get(axis_order[0], [])],
            "y_labels": [item["label"] for item in axes.get(axis_order[1], [])] if len(axis_order) > 1 else [],
            "z_labels": [item["label"] for item in axes.get(axis_order[2], [])] if len(axis_order) > 2 else [],
        },
        "blocks": blocks,
        "total_blocks": len(blocks),
        "active_blocks": sum(1 for b in blocks if not b["is_empty"]),
        "truncated": False,
        "operation": operation,
    }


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
) -> dict[str, Any]:
    """Legacy analytics endpoint."""
    state = OlapState()
    if region and region != "All":
        state.filters.countries = [region]

    result = PandasOlapEngine.query(state)

    # Transform to legacy format
    records = []
    for cell in result.get("cells", []):
        if cell.get("is_empty"):
            continue
        coords = cell.get("coords", {})
        label_parts = [str(coords.get(a, "")) for a in state.axis_order if coords.get(a) and coords.get(a) != "__ALL__"]
        label = " · ".join(label_parts) if label_parts else "All"
        records.append({
            "label": label,
            "revenue": round(float(cell.get("revenue", "0")), 2),
            "orders": cell.get("invoices", 0),
        })

    return {
        "operation": operation,
        "region_filter": region,
        "category_filter": category,
        "date_from": date_from,
        "date_to": date_to,
        "records_count": len(records),
        "data": records,
        "pivot_matrix": None,
    }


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

    from src.warehouse.olap_engine import OLAPEngine
    engine = OLAPEngine(uploaded_df)
    config = engine.get_cube_config()
    config["status"] = "uploaded"
    config["rows"] = len(uploaded_df)
    config["columns"] = list(uploaded_df.columns)
    return config
