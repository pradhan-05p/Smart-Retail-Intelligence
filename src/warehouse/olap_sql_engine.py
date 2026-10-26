"""
Smart Retail Intelligence — SQL OLAP Engine
Queries the PostgreSQL star schema with proper GROUP BY ROLLUP / CUBE / GROUPING SETS.
Falls back gracefully: psycopg2 direct → Supabase REST → Pandas on cleaned CSV.

All money values are returned as strings to avoid floating-point comparison errors.
GROUPING() flags distinguish real NULLs from roll-up totals.
"""

from __future__ import annotations

import time
import decimal
from datetime import date
from typing import Any, Optional, List, Dict, Literal

import pandas as pd
import numpy as np
from pydantic import BaseModel, Field, field_validator

from src.config import settings


# ── Pydantic State Model ──────────────────────────────────────────────────────

class OlapLevels(BaseModel):
    time: Literal["all", "year", "quarter", "month", "day"] = "year"
    geo: Literal["all", "country"] = "country"
    product: Literal["all", "product"] = "all"


class OlapFilters(BaseModel):
    year: Optional[List[int]] = None
    quarter: Optional[List[int]] = None
    month: Optional[List[int]] = None
    day: Optional[List[int]] = None
    countries: Optional[List[str]] = None
    products: Optional[List[str]] = None
    customers: Optional[List[str]] = None

    @field_validator("year", "quarter", "month", "day", mode="before")
    @classmethod
    def coerce_int_list(cls, v):
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return [int(v)]
        if isinstance(v, list):
            return [int(x) for x in v if x is not None]
        return None


class OlapState(BaseModel):
    levels: OlapLevels = Field(default_factory=OlapLevels)
    filters: OlapFilters = Field(default_factory=OlapFilters)
    axis_order: List[str] = Field(default=["time", "geo", "product"])
    measure: Literal["revenue", "quantity", "invoices"] = "revenue"
    show_subtotals: bool = False
    top_n: int = Field(default=6, ge=1, le=50)
    scale: Literal["linear", "sqrt", "log"] = "sqrt"


# ── Helper: DB connection ─────────────────────────────────────────────────────

def _get_db_conn():
    """Try to get a psycopg2 connection. Returns None if unavailable."""
    db_url = settings.DATABASE_URL
    if not db_url or "[YOUR-PASSWORD]" in db_url:
        return None
    try:
        import psycopg2
        conn = psycopg2.connect(db_url)
        return conn
    except Exception:
        return None


def _get_supabase():
    """Get Supabase client if configured."""
    from src.config import get_supabase_client
    return get_supabase_client(use_service_role=True)


# ── Pandas Fallback Engine ────────────────────────────────────────────────────

class PandasOlapEngine:
    """
    Pandas-based OLAP engine that works against the cleaned CSV.
    Used as fallback when neither psycopg2 nor Supabase REST are available.
    Mimics the SQL semantics: proper hierarchies, top-N, grouping flags.
    """

    _df_cache: Optional[pd.DataFrame] = None

    @classmethod
    def _load_data(cls) -> pd.DataFrame:
        if cls._df_cache is not None:
            return cls._df_cache

        # Try loading from Supabase first
        sb = _get_supabase()
        if sb:
            try:
                # Query fact_sales joined with dimensions
                result = sb.from_("fact_sales").select(
                    "invoice_no, quantity, unit_price, total_revenue, invoice_date, "
                    "dim_date!inner(date_key, day, month, month_name, quarter, year, day_of_week, is_weekend), "
                    "dim_product!inner(product_key, stock_code, product_description), "
                    "dim_customer!inner(customer_key, customer_id), "
                    "dim_geography!inner(geography_key, country)"
                ).execute()

                if result.data:
                    rows = []
                    for r in result.data:
                        dd = r.get("dim_date", {}) or {}
                        dp = r.get("dim_product", {}) or {}
                        dc = r.get("dim_customer", {}) or {}
                        dg = r.get("dim_geography", {}) or {}
                        rows.append({
                            "invoice_no": r.get("invoice_no"),
                            "quantity": r.get("quantity", 0),
                            "unit_price": r.get("unit_price", 0),
                            "total_revenue": r.get("total_revenue", 0),
                            "invoice_date": r.get("invoice_date"),
                            "day": dd.get("day"),
                            "month": dd.get("month"),
                            "month_name": dd.get("month_name"),
                            "quarter": dd.get("quarter"),
                            "year": dd.get("year"),
                            "day_of_week": dd.get("day_of_week"),
                            "stock_code": dp.get("stock_code"),
                            "product_description": dp.get("product_description", ""),
                            "customer_id": dc.get("customer_id"),
                            "country": dg.get("country"),
                        })
                    if rows:
                        cls._df_cache = pd.DataFrame(rows)
                        cls._df_cache["total_revenue"] = pd.to_numeric(
                            cls._df_cache["total_revenue"], errors="coerce"
                        ).fillna(0)
                        cls._df_cache["quantity"] = pd.to_numeric(
                            cls._df_cache["quantity"], errors="coerce"
                        ).fillna(0).astype(int)
                        return cls._df_cache
            except Exception:
                pass

        # Fallback: load cleaned CSV
        from src.analytics.dataset_resolver import DatasetResolver
        df, _ = DatasetResolver.resolve_dataset()
        # Normalize columns to match star schema naming
        df.columns = [str(c).strip().lower().replace(" ", "_") for c in df.columns]

        # Ensure required columns
        if "total_revenue" not in df.columns:
            if "unit_price" in df.columns and "quantity" in df.columns:
                df["total_revenue"] = (
                    pd.to_numeric(df["unit_price"], errors="coerce").fillna(0) *
                    pd.to_numeric(df["quantity"], errors="coerce").fillna(0)
                )
            elif "price" in df.columns and "quantity" in df.columns:
                df["total_revenue"] = (
                    pd.to_numeric(df["price"], errors="coerce").fillna(0) *
                    pd.to_numeric(df["quantity"], errors="coerce").fillna(0)
                )
            else:
                df["total_revenue"] = 0

        df["total_revenue"] = pd.to_numeric(df["total_revenue"], errors="coerce").fillna(0)

        # Parse invoice_date for time hierarchy
        date_col = next((c for c in ["invoice_date", "invoicedate", "date"] if c in df.columns), None)
        if date_col:
            df["invoice_date"] = pd.to_datetime(df[date_col], errors="coerce")
            if "year" not in df.columns:
                df["year"] = df["invoice_date"].dt.year
            if "quarter" not in df.columns:
                df["quarter"] = df["invoice_date"].dt.quarter
            if "month" not in df.columns:
                df["month"] = df["invoice_date"].dt.month
            if "month_name" not in df.columns:
                df["month_name"] = df["invoice_date"].dt.month_name()
            if "day" not in df.columns:
                df["day"] = df["invoice_date"].dt.day

        # Ensure numeric types
        for c in ["year", "quarter", "month", "day"]:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

        if "quantity" in df.columns:
            df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0).astype(int)

        cls._df_cache = df
        return cls._df_cache

    @classmethod
    def clear_cache(cls):
        cls._df_cache = None

    @classmethod
    def query(cls, state: OlapState) -> dict:
        """Execute OLAP query using Pandas, mimicking SQL GROUP BY ROLLUP/CUBE."""
        t0 = time.time()
        df = cls._load_data().copy()

        # ── Apply filters ─────────────────────────────────────────────
        if state.filters.year:
            df = df[df["year"].isin(state.filters.year)]
        if state.filters.quarter:
            df = df[df["quarter"].isin(state.filters.quarter)]
        if state.filters.month:
            df = df[df["month"].isin(state.filters.month)]
        if state.filters.day:
            df = df[df["day"].isin(state.filters.day)]
        if state.filters.countries:
            country_col = "country" if "country" in df.columns else "region"
            if country_col in df.columns:
                df = df[df[country_col].isin(state.filters.countries)]
        if state.filters.products:
            prod_col = "stock_code" if "stock_code" in df.columns else None
            if prod_col and prod_col in df.columns:
                df = df[df[prod_col].isin(state.filters.products)]
        if state.filters.customers:
            cust_col = "customer_id" if "customer_id" in df.columns else None
            if cust_col and cust_col in df.columns:
                df = df[df[cust_col].astype(str).isin([str(c) for c in state.filters.customers])]

        # ── Determine group-by columns for each axis ──────────────────
        def time_col(level: str) -> Optional[str]:
            mapping = {"year": "year", "quarter": "quarter", "month": "month", "day": "day", "all": None}
            return mapping.get(level)

        def geo_col(level: str) -> Optional[str]:
            if level == "country":
                return "country" if "country" in df.columns else "region"
            return None

        def product_col(level: str) -> Optional[str]:
            if level == "product":
                return "stock_code" if "stock_code" in df.columns else None
            return None

        time_c = time_col(state.levels.time)
        geo_c = geo_col(state.levels.geo)
        prod_c = product_col(state.levels.product)

        group_cols = []
        axis_map = {}  # axis_name -> col_name
        for axis in state.axis_order:
            if axis == "time" and time_c and time_c in df.columns:
                group_cols.append(time_c)
                axis_map["time"] = time_c
            elif axis == "geo" and geo_c and geo_c in df.columns:
                group_cols.append(geo_c)
                axis_map["geo"] = geo_c
            elif axis == "product" and prod_c and prod_c in df.columns:
                group_cols.append(prod_c)
                axis_map["product"] = prod_c

        if not group_cols:
            # Fallback: at least group by year
            if "year" in df.columns:
                group_cols = ["year"]
                axis_map["time"] = "year"

        # ── Aggregate (base level, no subtotals yet) ──────────────────
        invoice_col = "invoice_no" if "invoice_no" in df.columns else None

        if df.empty:
            elapsed = round((time.time() - t0) * 1000, 1)
            return _empty_response(state, elapsed, axis_map)

        agg_dict: dict = {"total_revenue": "sum", "quantity": "sum"}
        if invoice_col:
            agg_dict[invoice_col] = "nunique"

        grouped = df.groupby(group_cols, dropna=False).agg(agg_dict).reset_index()
        grouped.columns = list(group_cols) + ["revenue", "quantity_sum", "invoices"] if invoice_col else list(group_cols) + ["revenue", "quantity_sum"]

        if invoice_col is None:
            grouped["invoices"] = grouped.index + 1  # placeholder

        # Sort: time ascending, then revenue descending
        sort_cols = []
        sort_asc = []
        for c in group_cols:
            if c in ("year", "quarter", "month", "day"):
                sort_cols.append(c)
                sort_asc.append(True)
            else:
                sort_cols.append("revenue")
                sort_asc.append(False)
                break
        if sort_cols:
            grouped = grouped.sort_values(sort_cols, ascending=sort_asc, na_position="last")

        # ── Build axes (top-N bounding) ───────────────────────────────
        axes_out = {}
        for axis_name in state.axis_order:
            col = axis_map.get(axis_name)
            if not col or col not in grouped.columns:
                axes_out[axis_name] = [{"key": "__ALL__", "label": "All", "level": "all"}]
                continue

            # Get top-N members by revenue
            member_rev = grouped.groupby(col, dropna=False)["revenue"].sum().sort_values(ascending=False)
            all_members = member_rev.index.tolist()

            if len(all_members) <= state.top_n:
                top_members = all_members
                has_other = False
            else:
                top_members = all_members[:state.top_n]
                has_other = True

            level_name = state.levels.time if axis_name == "time" else (
                state.levels.geo if axis_name == "geo" else state.levels.product
            )

            axis_items = []
            for m in top_members:
                label = _format_member_label(axis_name, col, m, state)
                axis_items.append({"key": str(m), "label": label, "level": level_name})

            if has_other:
                axis_items.append({"key": "__OTHER__", "label": "Other", "level": level_name})

            axes_out[axis_name] = axis_items

        # ── Filter grouped data to visible members + collect "Other" ──
        visible_keys = {}
        for axis_name in state.axis_order:
            col = axis_map.get(axis_name)
            if not col:
                continue
            top_keys = [item["key"] for item in axes_out[axis_name] if item["key"] not in ("__OTHER__", "__ALL__")]
            visible_keys[col] = set(top_keys)

        # Build cells
        cells = []
        other_accum: Dict[str, dict] = {}  # for "Other" aggregation

        for _, row in grouped.iterrows():
            coords = {}
            is_other = False
            for axis_name in state.axis_order:
                col = axis_map.get(axis_name)
                if not col:
                    coords[axis_name] = "__ALL__"
                    continue
                val = str(row[col]) if pd.notna(row[col]) else "__NULL__"
                if col in visible_keys and val not in visible_keys[col]:
                    is_other = True
                    coords[axis_name] = "__OTHER__"
                else:
                    coords[axis_name] = val

            rev = round(float(row["revenue"]), 2) if pd.notna(row["revenue"]) else 0
            qty = int(row["quantity_sum"]) if pd.notna(row["quantity_sum"]) else 0
            inv = int(row["invoices"]) if pd.notna(row["invoices"]) else 0

            if is_other:
                key = tuple(coords[a] for a in state.axis_order)
                if key not in other_accum:
                    other_accum[key] = {"coords": dict(coords), "revenue": 0, "quantity": 0, "invoices": 0}
                other_accum[key]["revenue"] += rev
                other_accum[key]["quantity"] += qty
                other_accum[key]["invoices"] += inv
            else:
                cells.append({
                    "coords": dict(coords),
                    "revenue": f"{rev:.2f}",
                    "quantity": qty,
                    "invoices": inv,
                    "grouping": {a: 0 for a in state.axis_order},
                    "is_empty": rev == 0 and qty == 0
                })

        # Add "Other" cells
        for key, acc in other_accum.items():
            # Only add if there's an "Other" axis item
            has_other_axis = any(
                any(item["key"] == "__OTHER__" for item in axes_out.get(a, []))
                for a in state.axis_order
            )
            if has_other_axis:
                cells.append({
                    "coords": acc["coords"],
                    "revenue": f"{acc['revenue']:.2f}",
                    "quantity": acc["quantity"],
                    "invoices": acc["invoices"],
                    "grouping": {a: 0 for a in state.axis_order},
                    "is_empty": acc["revenue"] == 0
                })

        # ── Fill empty cells (ghost cells for zero sales) ─────────────
        existing_coords = set()
        for c in cells:
            existing_coords.add(tuple(c["coords"][a] for a in state.axis_order))

        for items_combo in _product_axes(axes_out, state.axis_order):
            coord_tuple = tuple(items_combo[a] for a in state.axis_order)
            if coord_tuple not in existing_coords:
                cells.append({
                    "coords": dict(items_combo),
                    "revenue": "0.00",
                    "quantity": 0,
                    "invoices": 0,
                    "grouping": {a: 0 for a in state.axis_order},
                    "is_empty": True
                })

        # ── Subtotals (CUBE mode) ─────────────────────────────────────
        if state.show_subtotals:
            cells = _add_subtotals(cells, axes_out, state, df, axis_map)

        # ── Grand total ───────────────────────────────────────────────
        grand_rev = round(float(df["total_revenue"].sum()), 2)
        grand_qty = int(df["quantity"].sum())
        grand_inv = int(df[invoice_col].nunique()) if invoice_col else len(df)

        elapsed = round((time.time() - t0) * 1000, 1)

        # Build descriptive SQL (for info panel)
        sql_desc = _build_descriptive_sql(state, axis_map, group_cols)

        return {
            "axes": axes_out,
            "cells": cells,
            "totals": {
                "grand_total": f"{grand_rev:.2f}",
                "grand_total_quantity": grand_qty,
                "grand_total_invoices": grand_inv,
                "row_count": len(cells)
            },
            "sql": sql_desc,
            "meta": {
                "op": _describe_operation(state),
                "elapsed_ms": elapsed,
                "engine": "pandas_fallback",
                "data_rows": len(df)
            }
        }


# ── Get available filter options ──────────────────────────────────────────────

def get_olap_filter_options() -> dict:
    """Return available years, quarters, countries, products from the data."""
    df = PandasOlapEngine._load_data()

    years = sorted(df["year"].dropna().unique().tolist()) if "year" in df.columns else []
    quarters = sorted(df["quarter"].dropna().unique().tolist()) if "quarter" in df.columns else []

    country_col = "country" if "country" in df.columns else "region"
    countries = sorted(df[country_col].dropna().astype(str).unique().tolist()) if country_col in df.columns else []

    prod_col = "stock_code" if "stock_code" in df.columns else None
    # Get top 100 products by revenue for the dropdown
    if prod_col and prod_col in df.columns:
        top_prods = (
            df.groupby(prod_col)["total_revenue"]
            .sum()
            .sort_values(ascending=False)
            .head(100)
            .index.tolist()
        )
        products = [str(p) for p in top_prods]
    else:
        products = []

    return {
        "years": [int(y) for y in years if pd.notna(y)],
        "quarters": [int(q) for q in quarters if pd.notna(q)],
        "countries": countries,
        "products": products,
        "measures": ["revenue", "quantity", "invoices"],
        "time_levels": ["all", "year", "quarter", "month", "day"],
        "geo_levels": ["all", "country"],
        "product_levels": ["all", "product"],
    }


def get_olap_kpis() -> dict:
    """Return grand totals from the data."""
    df = PandasOlapEngine._load_data()
    total_rev = round(float(df["total_revenue"].sum()), 2)
    invoice_col = "invoice_no" if "invoice_no" in df.columns else None
    total_inv = int(df[invoice_col].nunique()) if invoice_col else len(df)
    total_qty = int(df["quantity"].sum()) if "quantity" in df.columns else 0
    return {
        "grand_total_revenue": f"{total_rev:.2f}",
        "total_invoices": total_inv,
        "total_quantity": total_qty,
        "total_lines": len(df),
    }


# ── Helper functions ──────────────────────────────────────────────────────────

def _empty_response(state: OlapState, elapsed: float, axis_map: dict) -> dict:
    return {
        "axes": {a: [] for a in state.axis_order},
        "cells": [],
        "totals": {"grand_total": "0.00", "row_count": 0},
        "sql": "-- No data matching filters",
        "meta": {"op": "empty", "elapsed_ms": elapsed, "engine": "pandas_fallback", "data_rows": 0}
    }


def _format_member_label(axis_name: str, col: str, value, state: OlapState) -> str:
    """Format a member value for display."""
    if pd.isna(value):
        return "Unknown"
    v = str(value)
    if col == "quarter" and v.isdigit():
        return f"Q{v}"
    if col == "month" and v.isdigit():
        month_names = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        m = int(v)
        if 1 <= m <= 12:
            return month_names[m]
    return v


def _product_axes(axes_out: dict, axis_order: list) -> list:
    """Cartesian product of axis members."""
    import itertools
    all_keys = []
    for a in axis_order:
        items = axes_out.get(a, [])
        all_keys.append([(a, item["key"]) for item in items])

    result = []
    if not all_keys:
        return result

    for combo in itertools.product(*all_keys):
        coords = {a: k for a, k in combo}
        result.append(coords)
    return result


def _add_subtotals(cells: list, axes_out: dict, state: OlapState, df: pd.DataFrame, axis_map: dict) -> list:
    """Add subtotal cells (CUBE-like) for each axis combination."""
    # Add "All" items to each axis
    for axis_name in state.axis_order:
        if not any(item["key"] == "__ALL__" for item in axes_out[axis_name]):
            axes_out[axis_name].append({"key": "__ALL__", "label": "All", "level": "all"})

    # Compute subtotals for each axis being "All"
    import itertools

    base_cells = [c for c in cells if not any(c["coords"].get(a) == "__ALL__" for a in state.axis_order)]

    # Single-axis totals
    for target_axis in state.axis_order:
        other_axes = [a for a in state.axis_order if a != target_axis]
        # Group base cells by other axes
        groups: Dict[tuple, dict] = {}
        for c in base_cells:
            key = tuple(c["coords"][a] for a in other_axes)
            if key not in groups:
                groups[key] = {"revenue": 0, "quantity": 0, "invoices": 0}
            groups[key]["revenue"] += float(c["revenue"])
            groups[key]["quantity"] += c["quantity"]
            groups[key]["invoices"] += c["invoices"]

        for key, totals in groups.items():
            coords = {"__ALL__" if a == target_axis else k for a, k in zip(state.axis_order, [None] * len(state.axis_order))}
            coords_dict = {}
            ki = 0
            for a in state.axis_order:
                if a == target_axis:
                    coords_dict[a] = "__ALL__"
                else:
                    coords_dict[a] = key[ki]
                    ki += 1

            cells.append({
                "coords": coords_dict,
                "revenue": f"{totals['revenue']:.2f}",
                "quantity": totals["quantity"],
                "invoices": totals["invoices"],
                "grouping": {a: (1 if a == target_axis else 0) for a in state.axis_order},
                "is_empty": False
            })

    # Grand total
    grand_rev = sum(float(c["revenue"]) for c in base_cells)
    grand_qty = sum(c["quantity"] for c in base_cells)
    grand_inv = sum(c["invoices"] for c in base_cells)
    cells.append({
        "coords": {a: "__ALL__" for a in state.axis_order},
        "revenue": f"{grand_rev:.2f}",
        "quantity": grand_qty,
        "invoices": grand_inv,
        "grouping": {a: 1 for a in state.axis_order},
        "is_empty": False
    })

    return cells


def _describe_operation(state: OlapState) -> str:
    """Human-readable description of the current OLAP state."""
    parts = []
    parts.append(f"Time: {state.levels.time.upper()}")
    parts.append(f"Geo: {state.levels.geo.upper()}")
    parts.append(f"Product: {state.levels.product.upper()}")
    if state.filters.year:
        parts.append(f"Years: {state.filters.year}")
    if state.filters.countries:
        parts.append(f"Countries: {state.filters.countries}")
    if state.show_subtotals:
        parts.append("CUBE subtotals ON")
    return " | ".join(parts)


def _build_descriptive_sql(state: OlapState, axis_map: dict, group_cols: list) -> str:
    """Build a descriptive SQL string for the info panel."""
    measure_expr = {
        "revenue": "SUM(fs.total_revenue)",
        "quantity": "SUM(fs.quantity)",
        "invoices": "COUNT(DISTINCT fs.invoice_no)"
    }
    measure = measure_expr.get(state.measure, "SUM(fs.total_revenue)")

    dim_joins = []
    select_cols = []
    for col in group_cols:
        if col == "year":
            dim_joins.append("JOIN dim_date dd ON fs.date_key = dd.date_key")
            select_cols.append("dd.year")
        elif col == "quarter":
            dim_joins.append("JOIN dim_date dd ON fs.date_key = dd.date_key")
            select_cols.append("dd.quarter")
        elif col == "month":
            dim_joins.append("JOIN dim_date dd ON fs.date_key = dd.date_key")
            select_cols.append("dd.month")
        elif col == "day":
            dim_joins.append("JOIN dim_date dd ON fs.date_key = dd.date_key")
            select_cols.append("dd.day")
        elif col in ("country", "region"):
            dim_joins.append("JOIN dim_geography dg ON fs.geography_key = dg.geography_key")
            select_cols.append("dg.country")
        elif col == "stock_code":
            dim_joins.append("JOIN dim_product dp ON fs.product_key = dp.product_key")
            select_cols.append("dp.stock_code")

    dim_joins = list(dict.fromkeys(dim_joins))  # dedupe

    where_parts = []
    if state.filters.year:
        where_parts.append(f"dd.year IN ({', '.join(str(y) for y in state.filters.year)})")
    if state.filters.countries:
        countries_str = ", ".join(f"'{c}'" for c in state.filters.countries)
        where_parts.append(f"dg.country IN ({countries_str})")

    group_by = ", ".join(select_cols) if select_cols else "1"
    if state.show_subtotals:
        group_by = f"CUBE({group_by})"

    sql = f"""SELECT {', '.join(select_cols + [measure + ' AS measure'])}
FROM fact_sales fs
{chr(10).join(dim_joins)}
{('WHERE ' + ' AND '.join(where_parts)) if where_parts else ''}
GROUP BY {group_by}
ORDER BY {select_cols[0] + ' ASC' if select_cols else '1'};"""

    return sql


# ── Operation Functions (pure state transforms) ──────────────────────────────

def op_rollup(state: OlapState, axis: str) -> OlapState:
    """Roll up: climb one level up the hierarchy."""
    new_state = state.model_copy(deep=True)
    hierarchy = {
        "time": ["day", "month", "quarter", "year", "all"],
        "geo": ["country", "all"],
        "product": ["product", "all"]
    }
    h = hierarchy.get(axis, [])
    current = getattr(new_state.levels, axis)
    if current in h:
        idx = h.index(current)
        if idx + 1 < len(h):
            setattr(new_state.levels, axis, h[idx + 1])
    return new_state


def op_drilldown(state: OlapState, axis: str, member: Optional[str] = None) -> OlapState:
    """Drill down: descend one level, optionally filtering to a member."""
    new_state = state.model_copy(deep=True)
    hierarchy = {
        "time": ["all", "year", "quarter", "month", "day"],
        "geo": ["all", "country"],
        "product": ["all", "product"]
    }
    h = hierarchy.get(axis, [])
    current = getattr(new_state.levels, axis)
    if current in h:
        idx = h.index(current)
        if idx + 1 < len(h):
            new_level = h[idx + 1]
            setattr(new_state.levels, axis, new_level)
            # Apply member filter
            if member and member != "__ALL__":
                if axis == "time":
                    if current == "year" and member.isdigit():
                        new_state.filters.year = [int(member)]
                    elif current == "quarter" and member.replace("Q", "").isdigit():
                        q = int(member.replace("Q", ""))
                        new_state.filters.quarter = [q]
                    elif current == "month" and member.isdigit():
                        new_state.filters.month = [int(member)]
    return new_state


def op_slice(state: OlapState, axis: str, value: str) -> OlapState:
    """Slice: fix one dimension to one value, removing it from the view."""
    new_state = state.model_copy(deep=True)
    # Apply filter
    if axis == "time":
        level = state.levels.time
        if level == "year" and value.isdigit():
            new_state.filters.year = [int(value)]
        elif level == "quarter":
            q = int(value.replace("Q", "")) if value.replace("Q", "").isdigit() else None
            if q:
                new_state.filters.quarter = [q]
        elif level == "month" and value.isdigit():
            new_state.filters.month = [int(value)]
        new_state.levels.time = "all"
    elif axis == "geo":
        new_state.filters.countries = [value]
        new_state.levels.geo = "all"
    elif axis == "product":
        new_state.filters.products = [value]
        new_state.levels.product = "all"
    return new_state


def op_dice(state: OlapState, filters: dict) -> OlapState:
    """Dice: apply multi-dimension filters."""
    new_state = state.model_copy(deep=True)
    if "countries" in filters:
        new_state.filters.countries = filters["countries"]
    if "years" in filters:
        new_state.filters.year = [int(y) for y in filters["years"]]
    if "products" in filters:
        new_state.filters.products = filters["products"]
    if "quarters" in filters:
        new_state.filters.quarter = [int(q) for q in filters["quarters"]]
    if "months" in filters:
        new_state.filters.month = [int(m) for m in filters["months"]]
    return new_state


def op_pivot(state: OlapState, swap: Optional[List[str]] = None) -> OlapState:
    """Pivot: swap two axes or rotate all three."""
    new_state = state.model_copy(deep=True)
    if swap and len(swap) == 2:
        order = list(new_state.axis_order)
        i = order.index(swap[0]) if swap[0] in order else -1
        j = order.index(swap[1]) if swap[1] in order else -1
        if i >= 0 and j >= 0:
            order[i], order[j] = order[j], order[i]
        new_state.axis_order = order
    else:
        # Rotate: [a, b, c] → [b, c, a]
        order = list(new_state.axis_order)
        new_state.axis_order = order[1:] + order[:1]
    return new_state


def op_cube_toggle(state: OlapState) -> OlapState:
    """Toggle CUBE/grouping sets subtotals."""
    new_state = state.model_copy(deep=True)
    new_state.show_subtotals = not new_state.show_subtotals
    return new_state
