"""
OLAP API (DuckDB star schema of the selected dataset).

Every endpoint names its dataset explicitly (``dataset_id`` query parameter, or
``state.dataset_id`` in request bodies); nothing falls back to a default dataset.
The canonical cube state is validated strictly, operations are pure transitions
(``src/olap/operations.py``) and every number in a response comes from SQL over the
dataset. Responses follow ``src/app/schemas/olap_schemas.py`` (see docs/OLAP_API.md).
Errors use the common ``{detail, code, hint?}`` schema; failures never produce a
successful-looking response.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from src.app.schemas.olap_schemas import (CustomerSearchResponse, KpiResponse, MetaResponse, OperateRequest,
                                          OperateResponse, QueryRequest, QueryResponse)
from src.olap import engine
from src.olap import sql as Q
from src.olap.operations import apply_operation

router = APIRouter(tags=["Phase 9: SQL & In-Memory OLAP Engine"])

_DATASET_QUERY = "ID of a loaded dataset (required)."


def _json(content: Dict[str, Any]) -> JSONResponse:
    """The engine already produces JSON-native values (decimals are strings), so skip
    FastAPI's per-object jsonable_encoder pass, which dominates large cube responses."""
    return JSONResponse(content=content)


@router.get("/olap/meta", summary="Cube capabilities and the data-driven initial state of a dataset",
            response_model=None, responses={200: {"model": MetaResponse}})
def olap_meta(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)) -> JSONResponse:
    ctx = engine.resolve_context(dataset_id)
    with engine.Executor(ctx) as ex:
        caps = engine.capabilities(ctx, ex)
    return _json({
        "dataset": {"dataset_id": ctx.dataset_id, "version": ctx.version, "display_name": ctx.display_name},
        "capabilities": caps,
        "initial_state": engine.initial_state(ctx, caps).model_dump(mode="json"),
        "limits": engine.limits(),
    })


@router.post("/olap/query", summary="Evaluate a cube state",
             response_model=None, responses={200: {"model": QueryResponse}})
def olap_query(req: QueryRequest) -> JSONResponse:
    ctx = engine.resolve_context(req.state.dataset_id)
    with engine.Executor(ctx) as ex:
        caps = engine.capabilities(ctx, ex)
        view = engine.view_for(ctx, req.state, ex, caps)
    return _json({"state": req.state.model_dump(mode="json"), "result_key": view["query_key"], "result": view})


@router.post("/olap/operate", summary="Apply an OLAP operation to a state and evaluate the new state",
             response_model=None, responses={200: {"model": OperateResponse}})
def olap_operate(req: OperateRequest) -> JSONResponse:
    t0 = time.perf_counter()
    ctx = engine.resolve_context(req.state.dataset_id)
    with engine.Executor(ctx) as ex:
        caps = engine.capabilities(ctx, ex)
        before = engine.view_for(ctx, req.state, ex, caps)
        initial = engine.initial_state(ctx, caps) if req.operation.op == "reset" else None
        transition = apply_operation(req.state, req.operation, engine.view_index(before, caps), initial)
        after = engine.view_for(ctx, transition.state, ex, caps)
        mark = len(ex.log)
        reconciliation = engine.reconcile(ctx, transition, ex)
        op_sql = list(ex.log[mark:])
    key = after["query_key"]
    return _json({
        "state": transition.state.model_dump(mode="json"),
        "result_key": key,
        "result": None if req.known_result_key == key else after,
        "operation": {
            "op": transition.operation,
            "summary": transition.summary,
            "query_changed": key != before["query_key"],
            "before": before["totals"],
            "after": after["totals"],
            "reconciliation": reconciliation,
            "sql": op_sql,
        },
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    })


@router.get("/olap/customers", summary="Search customers for the cube's customer filter",
            response_model=None, responses={200: {"model": CustomerSearchResponse}})
def olap_customers(
    dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY),
    q: str = Query("", max_length=100, description="Case-insensitive substring of the customer ID."),
    limit: int = Query(20, ge=1, le=100),
) -> JSONResponse:
    ctx = engine.resolve_context(dataset_id)
    with engine.Executor(ctx) as ex:
        rows = ex.run(Q.customer_search_statement(q.strip(), limit))
    return _json({
        "dataset_id": ctx.dataset_id,
        "customers": [
            {"key": None if r["is_unknown"] else r["customer_id"],
             "label": "Unknown customer" if r["is_unknown"] else r["customer_id"],
             "revenue": engine.dec_str(r["revenue"]), "invoices": int(r["invoices"]), "lines": int(r["lines"])}
            for r in rows
        ],
    })


@router.get("/olap/kpis", summary="Grand totals of a dataset straight from fact_sales",
            response_model=None, responses={200: {"model": KpiResponse}})
def olap_kpis(dataset_id: Optional[str] = Query(None, description=_DATASET_QUERY)) -> JSONResponse:
    ctx = engine.resolve_context(dataset_id)
    with engine.Executor(ctx) as ex:
        row = ex.run(Q.Statement("kpis", "SELECT SUM(total_revenue) AS revenue, SUM(quantity) AS quantity, "
                                         "COUNT(DISTINCT invoice_no) AS invoices, COUNT(*) AS lines FROM fact_sales"))[0]
    m = engine.measures_of(row) if row["lines"] else dict(engine.ZERO_MEASURES)
    return _json({"dataset_id": ctx.dataset_id, "version": ctx.version, "lines": m["lines"], "invoices": m["invoices"],
                  "quantity": m["quantity"], "revenue": m["revenue"]})
