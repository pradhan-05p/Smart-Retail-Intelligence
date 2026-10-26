"""
Smart Retail Intelligence — OLAP Engine
Phase 9: SQL & In-Memory OLAP Engine supporting multidimensional aggregations:
Rollup, Drill-Down, Slice, Dice, Pivot, and 3D OLAP Cube Coordinate generation.
Ported and enhanced from 3dOlap/backend/main.py.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any, Literal

import numpy as np
import pandas as pd
from fastapi import HTTPException

from src.analytics.dataset_resolver import DatasetResolver


def derive_top_category(description: Any) -> str:
    """Categorize items based on retail description text tokens."""
    text = str(description).lower()
    if any(token in text for token in ["lamp", "light", "glass", "christmas", "decor", "ornament", "gift", "candle"]):
        return "Home Decor"
    if any(token in text for token in ["phone", "charger", "battery", "usb", "device", "computer", "printer", "camera"]):
        return "Electronics"
    if any(token in text for token in ["bag", "wallet", "jacket", "dress", "shirt", "hat", "scarf", "shoe", "tshirt"]):
        return "Fashion"
    if any(token in text for token in ["desk", "chair", "frame", "table", "storage", "bookcase", "cabinet"]):
        return "Furniture"
    if any(token in text for token in ["cup", "mug", "plate", "bowl", "kitchen", "tea", "jar", "spoon", "fork", "pot"]):
        return "Kitchen"
    return "General"


class OLAPEngine:
    """
    Multidimensional In-Memory and SQL OLAP Processing Engine.
    Computes cube configurations, 3D spatial coordinate blocks, and OLAP operations:
    Rollup (summarization), Drill-down (finer grain), Slice (fixing one dimension),
    Dice (sub-cube bounding), and Pivot (rotational reorientation).
    """

    @staticmethod
    def _coerce_datetime_series(series: pd.Series) -> pd.Series:
        """Safely coerce mixed date-like values to datetime and preserve original length."""
        if series is None or series.empty:
            return pd.Series(pd.NaT, index=series.index if hasattr(series, "index") else None)
        try:
            return pd.to_datetime(series, errors="coerce")
        except Exception:
            return pd.Series(pd.NaT, index=series.index if hasattr(series, "index") else None)

    def __init__(self, df: pd.DataFrame | None = None, dataset_id: str | None = None) -> None:
        if df is not None:
            self.df = self._prepare_dataframe(df.copy())
        else:
            resolved_df, _ = DatasetResolver.resolve_dataset(dataset_id)
            self.df = self._prepare_dataframe(resolved_df.copy())

    @staticmethod
    def _prepare_dataframe(frame: pd.DataFrame) -> pd.DataFrame:
        """Standardize column names, dates, revenue, and categorical dimensions."""
        frame.columns = [str(col).strip().lower().replace(" ", "_") for col in frame.columns]

        # Standardize date column
        date_candidates = ["invoice_date", "session_start_date", "event_date", "date"]
        date_col = next((c for c in date_candidates if c in frame.columns), None)
        if date_col:
            frame[date_col] = OLAPEngine._coerce_datetime_series(frame[date_col])
            if "invoice_date" not in frame.columns:
                frame["invoice_date"] = frame[date_col]
        elif "year" in frame.columns and "month" in frame.columns:
            day_col = frame["day"] if "day" in frame.columns else 1
            frame["invoice_date"] = pd.to_datetime(
                dict(year=frame["year"], month=frame["month"], day=day_col),
                errors="coerce",
            )

        # Ensure standard date-derived attributes exist even when challenging date values appear
        if "invoice_date" in frame.columns:
            frame["invoice_date"] = OLAPEngine._coerce_datetime_series(frame["invoice_date"])
            if "month_name" not in frame.columns:
                frame["month_name"] = frame["invoice_date"].dt.month_name()
            if "day_of_week" not in frame.columns:
                frame["day_of_week"] = frame["invoice_date"].dt.day_name()
            if "year_month" not in frame.columns:
                frame["year_month"] = frame["invoice_date"].dt.strftime("%Y-%m")
            if "quarter" not in frame.columns:
                frame["quarter"] = frame["invoice_date"].dt.quarter.astype(str)
            if "year" not in frame.columns:
                frame["year"] = frame["invoice_date"].dt.year.astype(str)

        # Standardize revenue
        if "total_revenue" in frame.columns:
            frame["total_revenue"] = pd.to_numeric(frame["total_revenue"], errors="coerce").fillna(0.0)
        elif "price" in frame.columns and "quantity" in frame.columns:
            frame["total_revenue"] = (
                pd.to_numeric(frame["price"], errors="coerce").fillna(0.0) *
                pd.to_numeric(frame["quantity"], errors="coerce").fillna(1.0)
            )
        elif "unit_price" in frame.columns and "quantity" in frame.columns:
            frame["total_revenue"] = (
                pd.to_numeric(frame["unit_price"], errors="coerce").fillna(0.0) *
                pd.to_numeric(frame["quantity"], errors="coerce").fillna(1.0)
            )
        elif "price" in frame.columns:
            frame["total_revenue"] = pd.to_numeric(frame["price"], errors="coerce").fillna(0.0)
        else:
            frame["total_revenue"] = 1.0

        # Derive temporal dimension attributes if missing
        if "invoice_date" in frame.columns and frame["invoice_date"].notna().any():
            if "month_name" not in frame.columns:
                frame["month_name"] = frame["invoice_date"].dt.month_name()
            if "day_of_week" not in frame.columns:
                frame["day_of_week"] = frame["invoice_date"].dt.day_name()
            if "year_month" not in frame.columns:
                frame["year_month"] = frame["invoice_date"].dt.strftime("%Y-%m")
            if "quarter" not in frame.columns:
                frame["quarter"] = frame["invoice_date"].dt.to_period("Q").astype(str)
            if "year" not in frame.columns:
                frame["year"] = frame["invoice_date"].dt.year.astype(str)

        # Standardize geography (country / region)
        if "country" in frame.columns and "region" not in frame.columns:
            frame["region"] = frame["country"]
        elif "region" in frame.columns and "country" not in frame.columns:
            frame["country"] = frame["region"]

        # Standardize category
        if "category" not in frame.columns and "top_category" in frame.columns:
            frame["category"] = frame["top_category"]
        elif "top_category" not in frame.columns and "category" in frame.columns:
            frame["top_category"] = frame["category"]
        elif "category" not in frame.columns and "description" in frame.columns:
            frame["category"] = frame["description"].map(derive_top_category)
            frame["top_category"] = frame["category"]

        # Invoice / Session identifier
        if "invoice_no" not in frame.columns and "session_id" in frame.columns:
            frame["invoice_no"] = frame["session_id"]
        elif "session_id" not in frame.columns and "invoice_no" in frame.columns:
            frame["session_id"] = frame["invoice_no"]

        return frame

    def get_cube_config(self) -> dict[str, Any]:
        """Expose supported cube dimensions, metrics, and axis defaults."""
        df = self.df
        if df.empty:
            return {
                "dimensions": [],
                "metrics": ["record_count"],
                "defaults": {"x": None, "y": None, "z": None, "metric": "record_count"},
                "axis_values": {},
            }

        numeric_fields = [
            col for col in df.columns
            if pd.api.types.is_numeric_dtype(df[col]) and col not in {
                "year", "month", "day", "hour", "quarter", "customer_id", "user_id"
            }
        ]

        preferred_dim_order = [
            "month_name",
            "country",
            "day_of_week",
            "category",
            "year_month",
            "region",
            "top_category",
            "stock_code",
            "description",
        ]

        candidate_dimensions: list[str] = []
        for col in preferred_dim_order + list(df.columns):
            if col in candidate_dimensions:
                continue
            if col not in df.columns:
                continue
            if pd.api.types.is_numeric_dtype(df[col]):
                continue
            if df[col].nunique(dropna=True) > 1:
                candidate_dimensions.append(col)

        if not candidate_dimensions:
            candidate_dimensions = [
                col for col in df.columns
                if not pd.api.types.is_numeric_dtype(df[col])
            ]

        metric = "total_revenue" if "total_revenue" in numeric_fields else (
            numeric_fields[0] if numeric_fields else "record_count"
        )
        metrics = numeric_fields if numeric_fields else ["record_count"]

        if not candidate_dimensions:
            return {
                "dimensions": [],
                "metrics": metrics,
                "defaults": {"x": None, "y": None, "z": None, "metric": metric},
                "axis_values": {},
            }

        available_dimensions = candidate_dimensions[:12]
        retail_dimensions = ("month_name", "country", "day_of_week")

        if all(dim in available_dimensions for dim in retail_dimensions):
            default_dimensions = list(retail_dimensions)
        else:
            default_dimensions = sorted(available_dimensions, key=lambda c: df[c].nunique(dropna=True))

        defaults = {
            "x": default_dimensions[0],
            "y": default_dimensions[1] if len(default_dimensions) > 1 else default_dimensions[0],
            "z": default_dimensions[2] if len(default_dimensions) > 2 else default_dimensions[-1],
            "metric": metric,
        }

        axis_values = {
            col: sorted(df[col].dropna().astype(str).unique().tolist())
            for col in available_dimensions
        }

        return {
            "dimensions": available_dimensions,
            "metrics": metrics,
            "defaults": defaults,
            "axis_values": axis_values,
        }

    def get_3d_olap_data(
        self,
        x_dim: str | None = None,
        y_dim: str | None = None,
        z_dim: str | None = None,
        metric: str = "total_revenue",
        x_values: str | None = None,
        y_values: str | None = None,
        z_values: str | None = None,
        block_limit: int = 5000,
        operation: str = "rollup",
        region: str = "All",
        category: str = "All",
        date_from: date | str | None = None,
        date_to: date | str | None = None,
    ) -> dict[str, Any]:
        """
        Build spatial 3D cube coordinates, intensity weights, and bounds
        for the selected 3 axis dimensions, target measure, and slice/dice filters.
        """
        df = self.df
        if df.empty:
            return {"error": "Dataset not loaded"}

        config = self.get_cube_config()
        dim_list = config["dimensions"]
        if not dim_list:
            return {"error": "No cube dimensions available"}

        x_dim = x_dim or config["defaults"]["x"]
        y_dim = y_dim or config["defaults"]["y"]
        z_dim = z_dim or config["defaults"]["z"]

        if len({x_dim, y_dim, z_dim}) != 3:
            raise HTTPException(
                status_code=422,
                detail="Choose three different dimensions for the cube axes.",
            )

        if x_dim not in df.columns:
            x_dim = config["defaults"]["x"] if config["defaults"].get("x") in df.columns else df.columns[0]
        if y_dim not in df.columns:
            y_dim = config["defaults"]["y"] if config["defaults"].get("y") in df.columns else df.columns[1]
        if z_dim not in df.columns:
            z_dim = config["defaults"]["z"] if config["defaults"].get("z") in df.columns else df.columns[-1]

        metric = metric if metric in config["metrics"] else config["defaults"]["metric"]

        def parse_selection(raw_value: str | None) -> set[str]:
            if not raw_value:
                return set()
            return {token.strip() for token in raw_value.split(",") if token and token.strip() and token.strip() != "All"}

        x_filter = parse_selection(x_values)
        y_filter = parse_selection(y_values)
        z_filter = parse_selection(z_values)

        cube_df = df.copy()

        # Apply Region Filter
        if region and region != "All":
            reg_col = next((c for c in ["region", "country"] if c in cube_df.columns), None)
            if reg_col:
                reg_key = str(region).strip().lower()
                cube_df = cube_df[cube_df[reg_col].astype(str).str.strip().str.lower().eq(reg_key)]

        # Apply Category Filter
        if category and category != "All":
            cat_col = next((c for c in ["category", "product_category", "description"] if c in cube_df.columns), None)
            if cat_col:
                cat_key = str(category).strip().lower()
                cube_df = cube_df[cube_df[cat_col].astype(str).str.strip().str.lower().eq(cat_key)]

        # Apply Date Range Filter
        date_col = next((c for c in ["invoice_date", "event_date", "session_start_date"] if c in cube_df.columns), None)
        if date_col and cube_df[date_col].notna().any():
            try:
                if isinstance(cube_df[date_col].dtype, pd.DatetimeTZDtype) or pd.api.types.is_datetime64_any_dtype(cube_df[date_col]):
                    dt_series = cube_df[date_col].dt.date
                else:
                    dt_series = pd.to_datetime(cube_df[date_col], errors="coerce").dt.date
                if date_from:
                    d_from = date_from if isinstance(date_from, date) else pd.to_datetime(date_from).date()
                    cube_df = cube_df.loc[dt_series >= d_from]
                    dt_series = dt_series.loc[cube_df.index]
                if date_to:
                    d_to = date_to if isinstance(date_to, date) else pd.to_datetime(date_to).date()
                    cube_df = cube_df.loc[dt_series <= d_to]
            except Exception:
                pass

        for dim, selected in [(x_dim, x_filter), (y_dim, y_filter), (z_dim, z_filter)]:
            if selected:
                cube_df = cube_df.loc[cube_df[dim].astype(str).isin(selected)]

        for dim in (x_dim, y_dim, z_dim):
            cube_df[dim] = cube_df[dim].fillna("Unknown").astype(str)

        if cube_df.empty:
            return {
                "dimensions": {"x": x_dim, "y": y_dim, "z": z_dim, "metric": metric},
                "axes": {"x_labels": [], "y_labels": [], "z_labels": []},
                "blocks": [],
                "total_blocks": 0,
                "active_blocks": 0,
                "truncated": False,
                "operation": operation or "rollup",
            }

        group_columns = [x_dim, y_dim, z_dim]
        grouped = cube_df.groupby(group_columns, dropna=False)

        if metric == "record_count" or metric not in cube_df.columns:
            cube_data = grouped.size().rename(metric).reset_index()
        else:
            cube_data = grouped[metric].sum().reset_index()

        def ordered_axis_labels(dimension: str) -> list[str]:
            labels = cube_df[dimension].unique().tolist()
            if dimension == "month_name":
                month_order = {name: idx for idx, name in enumerate(calendar.month_name) if name}
                month_order.update({name: idx for idx, name in enumerate(calendar.month_abbr) if name})
                return sorted(labels, key=lambda lbl: (month_order.get(lbl, len(month_order)), lbl))
            if dimension == "day_of_week":
                day_order = {name: idx for idx, name in enumerate(calendar.day_name)}
                day_order.update({name: idx for idx, name in enumerate(calendar.day_abbr)})
                return sorted(labels, key=lambda lbl: (day_order.get(lbl, len(day_order)), lbl))
            return sorted(labels)

        x_labels = ordered_axis_labels(x_dim)
        y_labels = ordered_axis_labels(y_dim)
        z_labels = ordered_axis_labels(z_dim)

        grid_size = len(x_labels) * len(y_labels) * len(z_labels)
        active_blocks = len(cube_data[cube_data[metric] > 0]) if not cube_data.empty else 0
        truncated = grid_size > block_limit

        if not truncated:
            complete_grid = pd.MultiIndex.from_product(
                [x_labels, y_labels, z_labels],
                names=group_columns,
            ).to_frame(index=False)
            cube_data = complete_grid.merge(cube_data, on=group_columns, how="left")
            cube_data[metric] = cube_data[metric].fillna(0)
        else:
            cube_data = cube_data.nlargest(block_limit, metric)

        total_blocks = grid_size
        x_coords = {lbl: idx for idx, lbl in enumerate(x_labels)}
        y_coords = {lbl: idx for idx, lbl in enumerate(y_labels)}
        z_coords = {lbl: idx for idx, lbl in enumerate(z_labels)}

        payload: list[dict[str, Any]] = []
        max_metric = float(cube_data[metric].abs().max()) if not cube_data.empty else 0.0
        log_max_metric = float(np.log1p(max_metric)) if max_metric > 0 else 0.0

        for _, row in cube_data.iterrows():
            x_label = str(row[x_dim])
            y_label = str(row[y_dim])
            z_label = str(row[z_dim])
            if x_label not in x_coords or y_label not in y_coords or z_label not in z_coords:
                continue
            x_c = x_coords[x_label]
            y_c = y_coords[y_label]
            z_c = z_coords[z_label]
            try:
                val = float(row[metric])
                if np.isnan(val) or np.isinf(val):
                    val = 0.0
            except Exception:
                val = 0.0

            if log_max_metric > 0 and val > 0:
                intensity = float(np.clip(np.log1p(abs(val)) / log_max_metric, 0.0, 1.0))
            else:
                intensity = 0.0

            payload.append({
                "x_label": x_label,
                "y_label": y_label,
                "z_label": z_label,
                "x_coord": x_c,
                "y_coord": y_c,
                "z_coord": z_c,
                "revenue": round(val, 2),
                "intensity": intensity,
                "is_empty": val == 0,
            })

        return {
            "dimensions": {"x": x_dim, "y": y_dim, "z": z_dim, "metric": metric},
            "axes": {"x_labels": x_labels, "y_labels": y_labels, "z_labels": z_labels},
            "blocks": payload,
            "total_blocks": total_blocks,
            "active_blocks": active_blocks,
            "truncated": truncated,
            "operation": operation or "rollup",
            "filters": {
                "region": region or "All",
                "category": category or "All",
                "date_from": str(date_from) if date_from else None,
                "date_to": str(date_to) if date_to else None,
            },
        }

    def get_olap_data(
        self,
        operation: Literal["rollup", "drilldown", "slice", "dice", "pivot"] = "rollup",
        region: str = "All",
        category: str = "All",
        date_from: date | None = None,
        date_to: date | None = None,
        slice_dimension: Literal["region", "category", "month"] = "category",
    ) -> dict[str, Any]:
        """
        Execute SQL/Pandas analytical OLAP aggregation operations:
        - Rollup: summarize across categorical hierarchies.
        - Drill-down: decompose to finer temporal/daily granularity.
        - Slice: filter to a single dimension slice (e.g. specific category or region).
        - Dice: extract sub-cube conditioned on range filters across multiple dimensions.
        - Pivot: reorient dimensions for cross-tabular perspective.
        """
        if date_from and isinstance(date_from, str):
            try:
                date_from = pd.to_datetime(date_from).date()
            except Exception:
                date_from = None
        if date_to and isinstance(date_to, str):
            try:
                date_to = pd.to_datetime(date_to).date()
            except Exception:
                date_to = None

        if date_from and date_to and date_from > date_to:
            raise HTTPException(
                status_code=422,
                detail="date_from must be on or before date_to.",
            )

        filtered = self.df.copy()

        # Handle region/country column
        reg_col = "region" if "region" in filtered.columns else ("country" if "country" in filtered.columns else None)
        if reg_col:
            filtered["region"] = filtered[reg_col].fillna("Unknown").astype(str).str.strip().replace(
                {"": "Unknown", "nan": "Unknown", "None": "Unknown"}
            )
        else:
            filtered["region"] = "General"

        # Handle category column
        cat_col = "category" if "category" in filtered.columns else ("top_category" if "top_category" in filtered.columns else None)
        if cat_col:
            filtered["category"] = filtered[cat_col].fillna("General").astype(str).str.strip().replace(
                {"": "General", "nan": "General", "None": "General"}
            )
        else:
            filtered["category"] = "General"

        # Apply Region Filter
        if region != "All":
            reg_key = str(region).strip().lower()
            filtered = filtered.loc[filtered["region"].astype(str).str.strip().str.lower().eq(reg_key)]

        # Apply Category Filter
        if category != "All":
            cat_key = str(category).strip().lower()
            filtered = filtered.loc[filtered["category"].astype(str).str.strip().str.lower().eq(cat_key)]

        # Apply Date Range Filter
        date_col = next((c for c in ["invoice_date", "event_date", "session_start_date"] if c in filtered.columns), None)
        if date_col and filtered[date_col].notna().any():
            if date_from:
                filtered = filtered.loc[filtered[date_col].dt.date >= date_from]
            if date_to:
                filtered = filtered.loc[filtered[date_col].dt.date <= date_to]

        # Determine dimensions based on operation
        if operation == "drilldown":
            if date_col and filtered[date_col].notna().any():
                filtered = filtered.assign(label=filtered[date_col].dt.strftime("%Y-%m-%d"))
            else:
                filtered = filtered.assign(label="Unknown Date")
            dimensions = ["label"]
        elif operation == "dice":
            dimensions = ["region", "category"]
        elif operation == "pivot":
            # Genuine analytical Pivot: cross-dimensional rotation (Category by Region)
            dimensions = ["category", "region"]
        elif operation == "slice":
            if slice_dimension == "region":
                filtered = filtered.assign(label=filtered["region"])
            elif slice_dimension == "month":
                if date_col and filtered[date_col].notna().any():
                    filtered = filtered.assign(label=filtered[date_col].dt.strftime("%Y-%m"))
                else:
                    filtered = filtered.assign(label="Unknown Month")
            else:
                filtered = filtered.assign(label=filtered["category"])
            dimensions = ["label"]
        else:  # rollup default
            filtered = filtered.assign(label=filtered["category"])
            dimensions = ["label"]

        if filtered.empty:
            results: list[dict[str, Any]] = []
        else:
            invoice_col = next((c for c in ["invoice_no", "session_id"] if c in filtered.columns), None)
            agg_kwargs = {"revenue": ("total_revenue", "sum")}
            if invoice_col:
                agg_kwargs["orders"] = (invoice_col, "nunique")
            else:
                agg_kwargs["orders"] = ("total_revenue", "count")

            grouped = (
                filtered.groupby(dimensions, dropna=False)
                .agg(**agg_kwargs)
                .reset_index()
                .sort_values(dimensions)
            )

            results = []
            for row in grouped.to_dict(orient="records"):
                item: dict[str, Any] = {
                    "revenue": round(float(row["revenue"]), 2),
                    "orders": int(row["orders"]),
                }
                if operation == "dice":
                    item.update({"region": str(row["region"]), "category": str(row["category"])})
                    item["label"] = f"{item['region']} · {item['category']}"
                elif operation == "pivot":
                    item.update({"category": str(row["category"]), "region": str(row["region"])})
                    item["label"] = f"{item['category']} ⇄ {item['region']}"
                else:
                    item["label"] = str(row["label"])
                results.append(item)

            if operation == "drilldown":
                results = results[-30:]

        pivot_matrix = None
        if operation == "pivot" and not filtered.empty:
            try:
                pt = filtered.pivot_table(
                    index="category",
                    columns="region",
                    values="total_revenue",
                    aggfunc="sum",
                    fill_value=0.0,
                ).round(2)
                pivot_matrix = {
                    "rows": [str(r) for r in pt.index.tolist()],
                    "columns": [str(c) for c in pt.columns.tolist()],
                    "matrix": pt.values.tolist(),
                }
            except Exception:
                pivot_matrix = None

        return {
            "operation": operation,
            "region_filter": region,
            "category_filter": category,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "records_count": len(results),
            "data": results,
            "pivot_matrix": pivot_matrix,
        }

    def get_filter_options(self) -> dict[str, Any]:
        """Return available unique regions, categories, and date bounds."""
        df = self.df
        reg_col = "region" if "region" in df.columns else ("country" if "country" in df.columns else None)
        cat_col = "category" if "category" in df.columns else ("top_category" if "top_category" in df.columns else None)

        regions = sorted(df[reg_col].dropna().astype(str).unique().tolist()) if reg_col else ["All"]
        categories = sorted(df[cat_col].dropna().astype(str).unique().tolist()) if cat_col else ["All"]

        date_col = next((c for c in ["invoice_date", "event_date", "session_start_date"] if c in df.columns), None)
        date_from = ""
        date_to = ""
        if date_col and df[date_col].notna().any():
            date_from = df[date_col].dropna().min().strftime("%Y-%m-%d")
            date_to = df[date_col].dropna().max().strftime("%Y-%m-%d")

        return {
            "regions": regions,
            "categories": categories,
            "date_from": date_from,
            "date_to": date_to,
        }

    def get_kpis(self) -> dict[str, Any]:
        """OLAP operational summary KPI metrics."""
        df = self.df
        total_revenue = round(float(df["total_revenue"].sum()), 2)
        invoice_col = next((c for c in ["invoice_no", "session_id"] if c in df.columns), None)
        cust_col = next((c for c in ["customer_id", "user_id"] if c in df.columns), None)

        total_orders = int(df[invoice_col].nunique()) if invoice_col else len(df)
        total_customers = int(df[cust_col].nunique()) if cust_col else 0
        aov = round(total_revenue / total_orders, 2) if total_orders else 0.0

        return {
            "total_revenue": total_revenue,
            "total_orders": total_orders,
            "total_transactions": total_orders,
            "total_customers": total_customers,
            "average_order_value": aov,
            "status": "Operational",
        }
