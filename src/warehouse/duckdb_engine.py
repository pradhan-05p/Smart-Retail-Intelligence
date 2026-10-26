"""
DuckDB OLAP query engine over the per-dataset star schema.

Warehouses are built and published by ``src/ingestion`` (one isolated DuckDB file per
dataset version). This module only *reads* them: every query resolves the selected
dataset through the registry, opens its published file read-only and verifies that
the file belongs to that dataset. There is no default dataset and no automatic
benchmark build.

All filter values and members are bound as SQL parameters; dimension expressions,
levels and measures come from fixed allowlists.

NOTE (Stage 3 scope): cube semantics — filter-aware grand totals, full-table CUBE
subtotals, drill-down parent paths, server-side pivot and NULL-vs-subtotal labelling
(audit findings C3-C7) — are intentionally unchanged here and are addressed by the
cube rebuild.
"""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb
from pydantic import BaseModel, Field

# ─── Pydantic State & Request Models ──────────────────────────────────────────


class OlapLevels(BaseModel):
    time: str = "year"        # "all" | "year" | "quarter" | "month" | "day"
    geo: str = "country"      # "all" | "country"
    product: str = "product"  # "all" | "product"


class OlapFilters(BaseModel):
    time: List[str] = Field(default_factory=list, max_length=500)
    geo: List[str] = Field(default_factory=list, max_length=500)
    product: List[str] = Field(default_factory=list, max_length=500)
    customers: List[str] = Field(default_factory=list, max_length=500)
    exclude_service_codes: bool = False


class OlapFocus(BaseModel):
    kind: str = "none"        # "none" | "slice" | "dice" | "drilldown" | "member" | "total"
    axis: Optional[str] = None
    value: Optional[str] = None
    members: List[str] = Field(default_factory=list)
    axes: Dict[str, Any] = Field(default_factory=dict)


class OlapState(BaseModel):
    dataset_id: Optional[str] = None   # required for queries; no default dataset
    levels: OlapLevels = Field(default_factory=OlapLevels)
    filters: OlapFilters = Field(default_factory=OlapFilters)
    focus: OlapFocus = Field(default_factory=OlapFocus)
    axisOrder: List[str] = Field(default_factory=lambda: ["time", "geo", "product"])
    measure: str = "revenue"   # "revenue" | "quantity" | "invoices"
    showTotals: bool = False   # CUBE mode with grouping sets
    topN: int = Field(6, ge=1, le=50)  # Visible members per axis
    scale: str = "linear"      # "linear" | "sqrt" | "log"


SERVICE_CODES = ("POST", "D", "M", "BANK CHARGES", "AMAZON FEE", "AMAZONFEE", "MANUAL", "CRUK", "PADS",
                 "DOT", "S", "ADJUST", "ADJUST2", "B", "C2", "TEST001", "TEST002")


# ─── Warehouse access ────────────────────────────────────────────────────────

class DuckDBWarehouse:
    """Read-only access to the published warehouse of a dataset."""

    @classmethod
    def get_db_path(cls, dataset_id: Optional[str]) -> Path:
        from src.ingestion.service import get_ingestion_service

        return get_ingestion_service().resolve_ready(dataset_id).path

    @classmethod
    def get_connection(cls, dataset_id: Optional[str], read_only: bool = True) -> duckdb.DuckDBPyConnection:
        if not read_only:
            raise PermissionError("Published warehouses are read-only.")
        from src.ingestion.service import get_ingestion_service

        return get_ingestion_service().open_warehouse(dataset_id)

    @classmethod
    def close_all(cls) -> None:
        """Connections are opened per request and closed immediately; nothing to close."""


_JOINS = """
    FROM fact_sales f
    JOIN dim_date d ON f.date_key = d.date_key
    JOIN dim_geography g ON f.geography_key = g.geography_key
    JOIN dim_product p ON f.product_key = p.product_key
    LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
"""


def _placeholders(values: List[Any]) -> str:
    return ", ".join("?" for _ in values) if values else "NULL"


# ─── OLAP Query Execution Engine ─────────────────────────────────────────────

class DuckDBOlapEngine:
    """Executes multidimensional OLAP operations with ANSI SQL on DuckDB."""

    @classmethod
    def get_filter_options(cls, dataset_id: Optional[str]) -> Dict[str, Any]:
        """Distinct filter values and time grains computed from the dataset."""
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)
        try:
            years = [int(r[0]) for r in con.execute("SELECT DISTINCT year FROM dim_date ORDER BY year").fetchall()]
            quarters = [int(r[0]) for r in con.execute("SELECT DISTINCT quarter FROM dim_date ORDER BY quarter").fetchall()]
            months = [int(r[0]) for r in con.execute("SELECT DISTINCT month FROM dim_date ORDER BY month").fetchall()]
            countries = [str(r[0]) for r in con.execute(
                "SELECT country_name FROM dim_geography ORDER BY is_unknown, country_name").fetchall()]
            top_products = con.execute("""
                SELECT p.stock_code, coalesce(p.product_description, ''), sum(f.total_revenue) AS rev
                FROM fact_sales f
                JOIN dim_product p ON f.product_key = p.product_key
                GROUP BY p.stock_code, p.product_description
                ORDER BY rev DESC, p.stock_code
                LIMIT 50
            """).fetchall()
            date_bounds = con.execute("SELECT min(full_date), max(full_date) FROM dim_date").fetchone()
            return {
                "dataset_id": dataset_id,
                "years": years,
                "quarters": quarters,
                "months": months,
                "countries": countries,
                "top_products": [
                    {"stock_code": r[0], "description": r[1], "revenue": f"{r[2]:.2f}"}
                    for r in top_products
                ],
                "date_from": str(date_bounds[0]) if date_bounds[0] else "",
                "date_to": str(date_bounds[1]) if date_bounds[1] else "",
            }
        finally:
            con.close()

    @classmethod
    def get_kpis(cls, dataset_id: Optional[str]) -> Dict[str, Any]:
        """Grand totals directly from fact_sales."""
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)
        try:
            row = con.execute("""
                SELECT count(*), count(DISTINCT invoice_no), sum(quantity), sum(total_revenue)
                FROM fact_sales
            """).fetchone()
            tot_rev = row[3] or Decimal("0.00")
            return {
                "dataset_id": dataset_id,
                "row_count": row[0],
                "invoices": row[1],
                "total_invoices": row[1],
                "quantity": int(row[2] or 0),
                "total_quantity": int(row[2] or 0),
                "total_revenue": float(tot_rev),
                "grand_total_revenue": f"{tot_rev:.2f}",
            }
        finally:
            con.close()

    @classmethod
    def query(cls, state: OlapState) -> Dict[str, Any]:
        """Main multidimensional query executor (GROUP BY / CUBE)."""
        t0 = time.time()
        dataset_id = state.dataset_id
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)

        try:
            # 1. Dimension expressions (allowlisted)
            time_level = state.levels.time.lower()
            time_exprs = {
                "all": "'All Time'",
                "year": "CAST(d.year AS VARCHAR)",
                "quarter": "CONCAT(CAST(d.year AS VARCHAR), '-Q', CAST(d.quarter AS VARCHAR))",
                "month": "CONCAT(CAST(d.year AS VARCHAR), '-', LPAD(CAST(d.month AS VARCHAR), 2, '0'))",
                "day": "strftime(d.full_date, '%Y-%m-%d')",
            }
            time_expr = time_exprs.get(time_level, time_exprs["year"])

            geo_level = state.levels.geo.lower()
            geo_expr = "'All Countries'" if geo_level == "all" else "g.country_name"

            prod_level = state.levels.product.lower()
            prod_expr = "'All Products'" if prod_level == "all" else "p.stock_code"

            measure = state.measure.lower()
            if measure == "quantity":
                meas_sql = "SUM(f.quantity)"
            elif measure == "invoices":
                meas_sql = "COUNT(DISTINCT f.invoice_no)"
            else:
                meas_sql = "SUM(f.total_revenue)"

            # 2. Filters (values bound as parameters)
            where_conditions: List[str] = []
            where_params: List[Any] = []
            if state.filters.time:
                where_conditions.append(f"{time_expr} IN ({_placeholders(state.filters.time)})")
                where_params.extend(state.filters.time)
            if state.filters.geo:
                where_conditions.append(f"g.country_name IN ({_placeholders(state.filters.geo)})")
                where_params.extend(state.filters.geo)
            if state.filters.product:
                where_conditions.append(f"p.stock_code IN ({_placeholders(state.filters.product)})")
                where_params.extend(state.filters.product)
            if state.filters.customers:
                where_conditions.append(f"c.customer_id IN ({_placeholders(state.filters.customers)})")
                where_params.extend(state.filters.customers)
            service_params = list(SERVICE_CODES)
            if state.filters.exclude_service_codes:
                where_conditions.append(f"upper(trim(p.stock_code)) NOT IN ({_placeholders(service_params)})")
                where_params.extend(service_params)
            where_sql = ("WHERE " + " AND ".join(where_conditions)) if where_conditions else ""
            top_n = int(state.topN)

            # 3. Top-N members per axis
            time_rows = con.execute(f"""
                SELECT {time_expr} AS member, {meas_sql} AS sort_metric
                {_JOINS}
                {where_sql}
                GROUP BY 1
                ORDER BY member ASC
                LIMIT {top_n}
            """, where_params).fetchall()
            time_members = [str(r[0]) for r in time_rows]

            geo_rows = con.execute(f"""
                SELECT {geo_expr} AS member, {meas_sql} AS sort_metric
                {_JOINS}
                {where_sql}
                GROUP BY 1
                ORDER BY sort_metric DESC, member ASC
                LIMIT {top_n}
            """, where_params).fetchall()
            geo_members = [str(r[0]) for r in geo_rows]

            prod_rows = con.execute(f"""
                SELECT {prod_expr} AS member, min(coalesce(p.product_description, '')) AS descr,
                       {meas_sql} AS sort_metric
                {_JOINS}
                {where_sql}
                GROUP BY 1
                ORDER BY sort_metric DESC, member ASC
                LIMIT {top_n}
            """, where_params).fetchall()
            prod_members = [str(r[0]) for r in prod_rows]
            prod_desc_map = {str(r[0]): str(r[1]) for r in prod_rows}

            # Bound the cube query to the visible members
            cube_where = [
                f"{time_expr} IN ({_placeholders(time_members)})",
                f"{geo_expr} IN ({_placeholders(geo_members)})",
                f"{prod_expr} IN ({_placeholders(prod_members)})",
            ]
            cube_params: List[Any] = list(time_members) + list(geo_members) + list(prod_members)
            if state.filters.customers:
                cube_where.append(f"c.customer_id IN ({_placeholders(state.filters.customers)})")
                cube_params.extend(state.filters.customers)
            if state.filters.exclude_service_codes:
                cube_where.append(f"upper(trim(p.stock_code)) NOT IN ({_placeholders(service_params)})")
                cube_params.extend(service_params)
            final_where_sql = "WHERE " + " AND ".join(cube_where)

            # 4. Aggregation
            if state.showTotals:
                sql_query = f"""
                    SELECT {time_expr} AS dim_time, {geo_expr} AS dim_geo, {prod_expr} AS dim_prod,
                           GROUPING({time_expr}) AS g_time, GROUPING({geo_expr}) AS g_geo, GROUPING({prod_expr}) AS g_prod,
                           SUM(f.total_revenue) AS revenue, SUM(f.quantity) AS quantity,
                           COUNT(DISTINCT f.invoice_no) AS invoices
                    {_JOINS}
                    {final_where_sql}
                    GROUP BY CUBE ({time_expr}, {geo_expr}, {prod_expr})
                    ORDER BY g_time, g_geo, g_prod, revenue DESC
                """
            else:
                sql_query = f"""
                    SELECT {time_expr} AS dim_time, {geo_expr} AS dim_geo, {prod_expr} AS dim_prod,
                           0 AS g_time, 0 AS g_geo, 0 AS g_prod,
                           SUM(f.total_revenue) AS revenue, SUM(f.quantity) AS quantity,
                           COUNT(DISTINCT f.invoice_no) AS invoices
                    {_JOINS}
                    {final_where_sql}
                    GROUP BY {time_expr}, {geo_expr}, {prod_expr}
                    ORDER BY revenue DESC
                """
            results = con.execute(sql_query, cube_params).fetchall()

            data_map: Dict[Tuple[str, str, str, int, int, int], Tuple[Decimal, Any, int]] = {}
            for r in results:
                t_val = str(r[0]) if r[0] is not None else "__ALL__"
                g_val = str(r[1]) if r[1] is not None else "__ALL__"
                p_val = str(r[2]) if r[2] is not None else "__ALL__"
                rev = r[6] if r[6] is not None else Decimal("0.00")
                qty = int(r[7]) if r[7] is not None else 0
                inv = int(r[8]) if r[8] is not None else 0
                data_map[(t_val, g_val, p_val, int(r[3]), int(r[4]), int(r[5]))] = (rev, qty, inv)

            # 5. Cell grid
            cells = []
            for tm in time_members:
                for gm in geo_members:
                    for pm in prod_members:
                        key = (tm, gm, pm, 0, 0, 0)
                        if key in data_map:
                            rev, qty, inv = data_map[key]
                            is_empty = False
                        else:
                            rev, qty, inv = Decimal("0.00"), 0, 0
                            is_empty = True
                        cells.append({
                            "id": f"time:{tm}_geo:{gm}_prod:{pm}",
                            "coords": {"time": tm, "geo": gm, "product": pm},
                            "revenue": f"{rev:.2f}",
                            "quantity": qty,
                            "invoices": inv,
                            "grouping": {"time": 0, "geo": 0, "product": 0},
                            "is_empty": is_empty,
                        })
            if state.showTotals:
                for key, (rev, qty, inv) in data_map.items():
                    t_val, g_val, p_val, g_t, g_g, g_p = key
                    if g_t == 0 and g_g == 0 and g_p == 0:
                        continue
                    cells.append({
                        "id": f"total_t:{t_val}_g:{g_val}_p:{p_val}",
                        "coords": {"time": t_val, "geo": g_val, "product": p_val},
                        "revenue": f"{rev:.2f}",
                        "quantity": qty,
                        "invoices": inv,
                        "grouping": {"time": g_t, "geo": g_g, "product": g_p},
                        "is_empty": False,
                    })

            # 6. Grand totals & integrity check (unchanged semantics; see module note)
            base_totals = con.execute(
                "SELECT sum(total_revenue), count(*), count(DISTINCT invoice_no) FROM fact_sales").fetchone()
            base_gt = base_totals[0] or Decimal("0.00")
            row_count = base_totals[1]
            rollup_gt_row = con.execute("""
                SELECT sum(total_revenue)
                FROM fact_sales f JOIN dim_date d ON f.date_key = d.date_key
                GROUP BY ROLLUP (d.year)
                HAVING GROUPING(d.year) = 1
            """).fetchone()
            rollup_gt = rollup_gt_row[0] if rollup_gt_row else base_gt
            cube_gt_row = con.execute("SELECT sum(total_revenue) FROM fact_sales f GROUP BY GROUPING SETS (())").fetchone()
            cube_gt = cube_gt_row[0] if cube_gt_row else base_gt
            pence_base = int(round(Decimal(str(base_gt)) * 100))
            pence_rollup = int(round(Decimal(str(rollup_gt)) * 100))
            pence_cube = int(round(Decimal(str(cube_gt)) * 100))
            integrity_match = (pence_base == pence_rollup == pence_cube)

            elapsed_ms = round((time.time() - t0) * 1000, 2)
            axes_resp = {
                "time": [{"key": m, "label": m, "level": time_level, "parent_key": None, "children_count": 0}
                         for m in time_members],
                "geo": [{"key": m, "label": m, "level": geo_level, "parent_key": None, "children_count": 0}
                        for m in geo_members],
                "product": [
                    {
                        "key": m,
                        "label": f"{m} — {prod_desc_map.get(m, '')[:20]}" if prod_desc_map.get(m) else m,
                        "description": prod_desc_map.get(m, ""),
                        "level": prod_level,
                        "parent_key": None,
                        "children_count": 0,
                    }
                    for m in prod_members
                ],
            }
            return {
                "axes": axes_resp,
                "cells": cells,
                "totals": {
                    "grand_total": f"{base_gt:.2f}",
                    "row_count": row_count,
                    "cell_count": len(cells),
                    "integrity_check": {
                        "base_table_total": f"{base_gt:.2f}",
                        "rollup_total": f"{rollup_gt:.2f}",
                        "cube_total": f"{cube_gt:.2f}",
                        "pence_match": integrity_match,
                    },
                },
                "sql": " ".join(sql_query.split()),
                "meta": {
                    "op": state.focus.kind if state.focus.kind != "none" else "query",
                    "elapsed_ms": elapsed_ms,
                    "dataset_id": dataset_id,
                    "axisOrder": state.axisOrder,
                },
            }
        finally:
            con.close()


# ─── Pure State Transformation Operations ────────────────────────────────────

def op_rollup(state: OlapState, axis: str = "time") -> OlapState:
    """Climbs the hierarchy one level up for the chosen axis."""
    s = state.model_copy(deep=True)
    if axis == "time":
        hierarchy = ["day", "month", "quarter", "year", "all"]
        curr = s.levels.time.lower()
        if curr in hierarchy:
            idx = hierarchy.index(curr)
            if idx < len(hierarchy) - 1:
                s.levels.time = hierarchy[idx + 1]
        s.filters.time = []
    elif axis == "geo":
        s.levels.geo = "all"
        s.filters.geo = []
    elif axis == "product":
        s.levels.product = "all"
        s.filters.product = []
    s.focus = OlapFocus(kind="rollup", axis=axis)
    return s


def op_drilldown(state: OlapState, axis: str = "time", member: Optional[str] = None) -> OlapState:
    """Descends the hierarchy one level down for the chosen axis and member."""
    s = state.model_copy(deep=True)
    if axis == "time":
        hierarchy = ["all", "year", "quarter", "month", "day"]
        curr = s.levels.time.lower()
        if curr in hierarchy:
            idx = hierarchy.index(curr)
            if idx < len(hierarchy) - 1:
                s.levels.time = hierarchy[idx + 1]
                if member:
                    s.filters.time = [member]
    elif axis == "geo":
        s.levels.geo = "country"
        if member:
            s.filters.geo = [member]
    elif axis == "product":
        s.levels.product = "product"
        if member:
            s.filters.product = [member]
    s.focus = OlapFocus(kind="drilldown", axis=axis, value=member)
    return s


def op_slice(state: OlapState, axis: str, value: str) -> OlapState:
    """Fixes ONE dimension to ONE value."""
    s = state.model_copy(deep=True)
    if axis == "time":
        s.filters.time = [value]
    elif axis == "geo":
        s.filters.geo = [value]
    elif axis == "product":
        s.filters.product = [value]
    s.focus = OlapFocus(kind="slice", axis=axis, value=value)
    return s


def op_dice(state: OlapState, filters: Dict[str, List[str]]) -> OlapState:
    """Restricts multiple dimensions to subsets of values."""
    s = state.model_copy(deep=True)
    if "time" in filters:
        s.filters.time = [str(v) for v in filters["time"]]
    if "geo" in filters:
        s.filters.geo = [str(v) for v in filters["geo"]]
    if "product" in filters:
        s.filters.product = [str(v) for v in filters["product"]]
    s.focus = OlapFocus(kind="dice", axes=filters)
    return s


def op_pivot(state: OlapState, swap: Optional[Tuple[str, str]] = None) -> OlapState:
    """Rotates axisOrder (swaps two axes or rotates all three)."""
    s = state.model_copy(deep=True)
    curr = list(s.axisOrder)
    if swap and len(swap) == 2:
        a, b = swap
        if a in curr and b in curr:
            i, j = curr.index(a), curr.index(b)
            curr[i], curr[j] = curr[j], curr[i]
    else:
        curr = curr[1:] + curr[:1]
    s.axisOrder = curr
    s.focus = OlapFocus(kind="pivot")
    return s


def op_cube_toggle(state: OlapState) -> OlapState:
    """Toggles CUBE mode with all subtotal and grand total grouping sets."""
    s = state.model_copy(deep=True)
    s.showTotals = not s.showTotals
    s.focus = OlapFocus(kind="cube" if s.showTotals else "none")
    return s
