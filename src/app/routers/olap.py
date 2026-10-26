"""
OLAP API Router (DuckDB star schema of the selected dataset).

Every endpoint requires an explicit ``dataset_id`` (in ``state.dataset_id`` for the
query endpoints). Uploading and dataset management live in ``/api/datasets``; the
former ``/api/olap/upload-csv``, ``/api/data/upload-csv`` and ``/api/olap/datasets*``
endpoints were removed in favour of the single ingestion pipeline.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.ingestion.errors import DatasetNotSelected, IngestionError
from src.warehouse.duckdb_engine import (
    DuckDBOlapEngine,
    OlapState,
    op_cube_toggle,
    op_dice,
    op_drilldown,
    op_pivot,
    op_rollup,
    op_slice,
)

logger = logging.getLogger("sri.olap")

router = APIRouter(tags=["Phase 9: SQL & In-Memory OLAP Engine"])

_DATASET_QUERY = "ID of a loaded dataset (required)."


class OlapQueryRequest(BaseModel):
    """Full OLAP query request. The frontend sends the current state object."""
    state: OlapState = Field(default_factory=OlapState)
    operation: Optional[str] = Field(
        None, description="If set, apply this operation before querying: rollup, drilldown, slice, dice, pivot, cube"
    )
    op_params: Optional[dict] = Field(None, description="Parameters for the operation (axis, member, filters, swap)")


class OlapOperationRequest(BaseModel):
    """Apply an operation to a state and return the new state + query results."""
    state: OlapState
    operation: str
    params: dict = Field(default_factory=dict)


def _require_dataset(dataset_id: Optional[str]) -> str:
    if not dataset_id or dataset_id in ("active", "default"):
        raise DatasetNotSelected("No dataset selected. Pass the dataset_id of a loaded dataset.")
    return dataset_id


def _run_query(state: OlapState, what: str) -> Dict[str, Any]:
    _require_dataset(state.dataset_id)
    try:
        result = DuckDBOlapEngine.query(state)
    except IngestionError:
        raise
    except Exception:
        logger.exception("OLAP %s failed for dataset %s", what, state.dataset_id)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=f"OLAP {what} failed. Details were written to the server log.")
    result["state"] = state.model_dump()
    return result


@router.post("/olap/query", summary="Execute OLAP Query")
def olap_query(req: OlapQueryRequest) -> Dict[str, Any]:
    state = req.state
    if req.operation:
        state = _apply_operation(state, req.operation, req.op_params or {})
    return _run_query(state, "query")


@router.post("/olap/operate", summary="Apply OLAP Operation")
def olap_operate(req: OlapOperationRequest) -> Dict[str, Any]:
    new_state = _apply_operation(req.state, req.operation, req.params)
    return _run_query(new_state, f"operation '{req.operation}'")


def _apply_operation(state: OlapState, operation: str, params: dict) -> OlapState:
    op = operation.lower().strip()
    if op == "rollup":
        return op_rollup(state, params.get("axis", "time"))
    if op == "drilldown":
        return op_drilldown(state, params.get("axis", "time"), params.get("member"))
    if op == "slice":
        return op_slice(state, params.get("axis", "time"), str(params.get("value", "")))
    if op == "dice":
        filters = params.get("filters", {})
        return op_dice(state, filters if isinstance(filters, dict) else {})
    if op == "pivot":
        return op_pivot(state, params.get("swap"))
    if op in ("cube", "grouping_sets", "toggle_subtotals"):
        return op_cube_toggle(state)
    return state


@router.get("/olap/filters", summary="Get OLAP Filter Options")
@router.get("/filters", include_in_schema=False)
def get_filter_options(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)) -> Dict[str, Any]:
    filters = DuckDBOlapEngine.get_filter_options(_require_dataset(dataset_id))
    filters["regions"] = filters.get("countries", [])
    filters["categories"] = ["All"]
    return filters


@router.get("/olap/kpis", summary="Get OLAP KPIs")
@router.get("/kpis", include_in_schema=False)
def get_kpis(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)) -> Dict[str, Any]:
    return DuckDBOlapEngine.get_kpis(_require_dataset(dataset_id))


# ── Legacy pandas-engine endpoints (not used by the UI; retired in the cube rebuild) ──

@router.get("/olap/cube-config", summary="Get 3D OLAP Cube Dimensions & Metrics (legacy)")
@router.get("/cube-config", include_in_schema=False)
def get_cube_config(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)) -> Dict[str, Any]:
    from src.warehouse.olap_engine import OLAPEngine

    target = _require_dataset(dataset_id)
    cfg = OLAPEngine(dataset_id=target).get_cube_config()
    cfg["filter_options"] = DuckDBOlapEngine.get_filter_options(target)
    cfg["kpis"] = DuckDBOlapEngine.get_kpis(target)
    return cfg


@router.get("/olap/3d-cube", summary="Get 3D OLAP Cube Data (legacy)")
@router.get("/3d-cube", include_in_schema=False)
def get_3d_olap_data_legacy(
    x_dim: Optional[str] = Query(None),
    y_dim: Optional[str] = Query(None),
    z_dim: Optional[str] = Query(None),
    metric: str = Query("total_revenue"),
    x_values: Optional[str] = Query(None),
    y_values: Optional[str] = Query(None),
    z_values: Optional[str] = Query(None),
    block_limit: int = Query(5000, ge=1, le=20000),
    operation: str = Query("rollup"),
    region: str = Query("All"),
    category: str = Query("All"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
) -> Dict[str, Any]:
    from src.warehouse.olap_engine import OLAPEngine

    engine = OLAPEngine(dataset_id=_require_dataset(dataset_id))
    return engine.get_3d_olap_data(
        x_dim=x_dim, y_dim=y_dim, z_dim=z_dim, metric=metric, x_values=x_values, y_values=y_values,
        z_values=z_values, block_limit=block_limit, operation=operation, region=region, category=category,
        date_from=date_from, date_to=date_to,
    )


@router.get("/olap/analytics", summary="Execute Analytical OLAP Aggregation (legacy)")
@router.get("/analytics", include_in_schema=False)
def get_olap_analytics_legacy(
    operation: str = Query("rollup"),
    region: str = Query("All"),
    category: str = Query("All"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    slice_dimension: str = Query("category"),
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
) -> Dict[str, Any]:
    from src.warehouse.olap_engine import OLAPEngine

    engine = OLAPEngine(dataset_id=_require_dataset(dataset_id))
    return engine.get_olap_data(
        operation=operation, region=region, category=category, date_from=date_from, date_to=date_to,
        slice_dimension=slice_dimension,
    )
