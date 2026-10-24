"""
Dynamic Dataset Resolver and Semantic Role Mapping for Analytics.
Resolves datasets from the registry, raw/cleaned paths, or in-memory DataFrames,
and discovers canonical analytical dimensions across arbitrary schemas.
"""

from pathlib import Path
from typing import Dict, Optional, Tuple, Any, List
import pandas as pd
import numpy as np

from src.config import settings
from src.preprocessing.dataset_registry import registry
from src.profiling.data_loader import DatasetLoader
from src.profiling.column_role_detector import (
    ColumnRoleDetector,
    ROLE_CUSTOMER_ID,
    ROLE_TRANSACTION_ID,
    ROLE_PRODUCT_ID,
    ROLE_TIMESTAMP,
    ROLE_MONETARY,
    ROLE_QUANTITY,
    ROLE_GEOGRAPHIC,
    ROLE_CATEGORICAL_DIM,
)


class DatasetResolver:
    """Dynamically resolves datasets and maps semantic dimensions for analytics."""

    @classmethod
    def resolve_dataset(
        cls,
        dataset_id: Optional[str] = None,
        file_path: Optional[str] = None,
        df: Optional[pd.DataFrame] = None,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Loads the dataset and discovers analytical column mappings.
        
        Args:
            dataset_id: Optional ID registered in DatasetRegistry.
            file_path: Optional explicit file path.
            df: Optional in-memory DataFrame.
            
        Returns:
            Tuple of (DataFrame, metadata_dict)
        """
        metadata: Dict[str, Any] = {
            "dataset_id": dataset_id or "unregistered",
            "name": "Custom Dataset",
            "source_path": None,
            "is_from_registry": False,
        }

        resolved_df: Optional[pd.DataFrame] = None

        if df is not None:
            resolved_df = df.copy()
            metadata["name"] = "In-Memory DataFrame"
        elif file_path is not None:
            path = Path(file_path)
            if not path.exists():
                raise FileNotFoundError(f"Requested dataset file not found: {file_path}")
            resolved_df = DatasetLoader.load_dataset(path)
            metadata["source_path"] = str(path)
            metadata["name"] = path.name
        else:
            # Query from registry
            target_id = dataset_id if (dataset_id and dataset_id != "active") else None
            record = None
            if target_id:
                record = registry.get_dataset(target_id)
                if not record:
                    raise KeyError(f"Dataset ID '{target_id}' is not registered in the system.")
            else:
                record = registry.get_active_dataset()

            if record:
                metadata["dataset_id"] = record.get("dataset_id")
                metadata["name"] = record.get("name")
                metadata["is_from_registry"] = True

                # Prefer cleaned_path if available
                def _resolve_existing_path(p_str):
                    if not p_str:
                        return None
                    p = Path(p_str)
                    if not p.is_absolute():
                        p = settings.PROJECT_ROOT / p
                    return p if p.exists() else None

                cleaned = record.get("cleaned_path")
                raw = record.get("raw_path")
                chosen_path = _resolve_existing_path(cleaned) or _resolve_existing_path(raw)

                if chosen_path:
                    metadata["source_path"] = str(chosen_path)
                    resolved_df = DatasetLoader.load_dataset(chosen_path)
                elif target_id:
                    raise FileNotFoundError(f"Data file for requested dataset '{target_id}' could not be located on disk.")
                elif settings.CLEANED_DATA_FILE.exists():
                    resolved_df = DatasetLoader.load_dataset(settings.CLEANED_DATA_FILE)
                    metadata["dataset_id"] = "online_retail_ii"
                    metadata["name"] = "Online Retail II (Benchmark)"
                    metadata["source_path"] = str(settings.CLEANED_DATA_FILE)
                else:
                    raise FileNotFoundError(f"Data file for dataset '{record.get('dataset_id')}' could not be located.")
            else:
                # Ultimate fallback to benchmark cleaned dataset if present
                if settings.CLEANED_DATA_FILE.exists():
                    resolved_df = DatasetLoader.load_dataset(settings.CLEANED_DATA_FILE)
                    metadata["dataset_id"] = "online_retail_ii"
                    metadata["name"] = "Online Retail II (Benchmark)"
                    metadata["source_path"] = str(settings.CLEANED_DATA_FILE)
                else:
                    raise RuntimeError("No active or registered datasets found, and benchmark file is absent.")

        # Discover semantic column mappings
        mappings = cls.discover_column_roles(resolved_df)
        metadata["column_mappings"] = mappings
        metadata["row_count"] = len(resolved_df)
        metadata["column_count"] = len(resolved_df.columns)

        # Standardize / compute required revenue column if missing
        resolved_df, revenue_col = cls._ensure_revenue_metric(resolved_df, mappings)
        metadata["column_mappings"]["revenue_col"] = revenue_col

        # Parse date column to datetime if found
        date_col = mappings.get("date_col")
        if date_col and date_col in resolved_df.columns:
            if not pd.api.types.is_datetime64_any_dtype(resolved_df[date_col]):
                resolved_df[date_col] = pd.to_datetime(resolved_df[date_col], errors="coerce")

        return resolved_df, metadata

    @classmethod
    def discover_column_roles(cls, df: pd.DataFrame) -> Dict[str, Optional[str]]:
        """
        Discovers the best column names in DataFrame matching key analytical roles.
        """
        roles_dict = ColumnRoleDetector.infer_column_roles(df)

        mappings: Dict[str, Optional[str]] = {
            "transaction_col": None,
            "customer_col": None,
            "product_col": None,
            "date_col": None,
            "revenue_col": None,
            "quantity_col": None,
            "unit_price_col": None,
            "geo_col": None,
            "category_col": None,
            "status_col": None,
        }

        # Priority keyword search and semantic role matching
        cols = list(df.columns)
        norm_map = {c: c.lower().replace("_", "").replace(" ", "") for c in cols}

        # 1. Date / Timestamp
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if r == ROLE_TIMESTAMP or any(k in n for k in ["invoicedate", "transdate", "orderdate", "date", "timestamp"]):
                mappings["date_col"] = c
                break

        # 2. Revenue / Monetary Measure
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if any(k in n for k in ["totalrevenue", "totalsales", "revenue", "sales", "revenueinr", "salesamount"]):
                mappings["revenue_col"] = c
                break
        if not mappings["revenue_col"]:
            for c in cols:
                r = roles_dict.get(c, {}).get("suggested_role")
                if r == ROLE_MONETARY:
                    mappings["revenue_col"] = c
                    break

        # 3. Quantity / Volume
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if any(k in n for k in ["quantity", "unitssold", "volume", "qty"]):
                mappings["quantity_col"] = c
                break
        if not mappings["quantity_col"]:
            for c in cols:
                if roles_dict.get(c, {}).get("suggested_role") == ROLE_QUANTITY:
                    mappings["quantity_col"] = c
                    break

        # 4. Unit Price
        for c in cols:
            n = norm_map[c]
            if any(k in n for k in ["unitprice", "price", "rate", "costperunit"]):
                mappings["unit_price_col"] = c
                break

        # 5. Customer Identifier
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if r == ROLE_CUSTOMER_ID or any(k in n for k in ["customerid", "custid", "userid", "clientid", "memberid"]):
                mappings["customer_col"] = c
                break

        # 6. Transaction / Invoice Identifier
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if (r == ROLE_TRANSACTION_ID or any(k in n for k in ["invoice", "transaction", "trans", "order", "receipt", "basket", "bill", "tid", "cart", "ticket"])) and not any(d in n for d in ["date", "time", "day", "month", "year", "total", "amount", "price", "status"]):
                mappings["transaction_col"] = c
                break

        # 7. Product SKU / Code (Stable Identifier - 4,631 SKUs)
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if r == ROLE_PRODUCT_ID or any(k in n for k in ["stockcode", "productid", "itemid", "sku", "productcode", "partnumber"]):
                mappings["product_col"] = c
                break

        # Description / Title (Product Name - 5,241 Descriptions)
        for c in cols:
            n = norm_map[c]
            if any(k in n for k in ["description", "productname", "itemname", "productdesc", "title", "goods", "merchandise"]):
                mappings["description_col"] = c
                break

        # Fallbacks: if product_col is missing, use description; if description is missing, use product_col
        if not mappings["product_col"] and mappings.get("description_col"):
            mappings["product_col"] = mappings["description_col"]
        elif not mappings.get("description_col") and mappings.get("product_col"):
            mappings["description_col"] = mappings["product_col"]

        # Fallback for 2-column datasets (e.g. TID, Item)
        if (not mappings["transaction_col"] or not mappings["product_col"]) and len(cols) == 2:
            c1, c2 = cols[0], cols[1]
            if not mappings["transaction_col"] and not mappings["product_col"]:
                mappings["transaction_col"] = c1
                mappings["product_col"] = c2
            elif not mappings["transaction_col"]:
                mappings["transaction_col"] = c1 if mappings["product_col"] == c2 else c2
            elif not mappings["product_col"]:
                mappings["product_col"] = c2 if mappings["transaction_col"] == c1 else c1

        # 8. Geographic Dimension
        for c in cols:
            r = roles_dict.get(c, {}).get("suggested_role")
            n = norm_map[c]
            if r == ROLE_GEOGRAPHIC or any(k in n for k in ["country", "region", "city", "state", "territory"]):
                mappings["geo_col"] = c
                break

        # 9. Category Dimension
        for c in cols:
            n = norm_map[c]
            if any(k in n for k in ["category", "subcategory", "dept", "department", "productgroup"]):
                mappings["category_col"] = c
                break

        # 10. Status / Cancellation flag
        for c in cols:
            n = norm_map[c]
            if any(k in n for k in ["iscancellation", "cancelled", "status", "orderstatus"]):
                mappings["status_col"] = c
                break

        return mappings

    @classmethod
    def _ensure_revenue_metric(
        cls, df: pd.DataFrame, mappings: Dict[str, Optional[str]]
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        """Ensures a revenue column exists, calculating it if quantity and unit price are available."""
        revenue_col = mappings.get("revenue_col")
        if revenue_col and revenue_col in df.columns:
            return df, revenue_col

        qty_col = mappings.get("quantity_col")
        price_col = mappings.get("unit_price_col")

        if qty_col and price_col and qty_col in df.columns and price_col in df.columns:
            new_col = "total_revenue"
            df[new_col] = pd.to_numeric(df[qty_col], errors="coerce").fillna(0) * pd.to_numeric(
                df[price_col], errors="coerce"
            ).fillna(0)
            return df, new_col

        return df, None
