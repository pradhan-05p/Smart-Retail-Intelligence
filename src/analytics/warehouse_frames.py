"""
Warehouse-backed DataFrames for the pandas analytics engines.

The engines (EDA, RFM, repeat-purchase ML, market basket, legacy pandas OLAP) read
the published star schema of the *selected* dataset through ``v_sales_flat``.
There is no fallback dataset: an unknown, unloaded or unselected dataset raises a
typed error. Frames are cached per (dataset_id, version) in a small LRU so a
dashboard refresh does not re-read the warehouse for every panel; publishing a
new version or deleting the dataset invalidates its entries.

Only columns for mapped roles are included, so engines report a feature as
unavailable instead of computing it from invented values.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple

import duckdb
import pandas as pd

from src.config import settings

_cache: "OrderedDict[Tuple[str, int], Tuple[pd.DataFrame, Dict[str, Any]]]" = OrderedDict()
_cache_lock = threading.Lock()
_load_locks: Dict[Tuple[str, int], threading.Lock] = {}

# role -> (flat view column, engine mapping key)
_ROLE_COLUMNS = {
    "invoice_no": ("invoice_no", "transaction_col"),
    "stock_code": ("stock_code", "product_col"),
    "description": ("description", "description_col"),
    "quantity": ("quantity", "quantity_col"),
    "invoice_date": ("invoice_date", "date_col"),
    "unit_price": ("unit_price", "unit_price_col"),
    "customer_id": ("customer_id", "customer_col"),
    "country": ("country", "geo_col"),
    "category": ("category", "category_col"),
}


def invalidate(dataset_id: str) -> None:
    with _cache_lock:
        for key in [k for k in _cache if k[0] == dataset_id]:
            _cache.pop(key, None)


def clear() -> None:
    with _cache_lock:
        _cache.clear()


def load_flat_frame(dataset_id: Optional[str]) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Return (frame, metadata) for the published version of ``dataset_id``."""
    from src.ingestion.service import get_ingestion_service

    ready = get_ingestion_service().resolve_ready(dataset_id)
    key = (ready.dataset_id, ready.version)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
        lock = _load_locks.setdefault(key, threading.Lock())

    with lock:
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None:
                return hit
        frame, meta = _read(ready)
        if settings.ANALYTICS_CACHE_ENTRIES > 0:
            with _cache_lock:
                _cache[key] = (frame, meta)
                _cache.move_to_end(key)
                while len(_cache) > settings.ANALYTICS_CACHE_ENTRIES:
                    _cache.popitem(last=False)
        with _cache_lock:
            _load_locks.pop(key, None)
        return frame, meta


def _read(ready) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    mapping_roles = ready.mapped_roles
    columns = ["sales_key"]
    mappings: Dict[str, Optional[str]] = {
        "transaction_col": None, "customer_col": None, "product_col": None, "description_col": None,
        "date_col": None, "revenue_col": "total_revenue", "quantity_col": None, "unit_price_col": None,
        "geo_col": None, "category_col": None, "status_col": None,
        "product_name_col": None, "cancellation_col": "is_cancellation",
    }
    for role, (column, key) in _ROLE_COLUMNS.items():
        if role in mapping_roles:
            columns.append(column)
            mappings[key] = column
    if "stock_code" in mapping_roles:
        # canonical dim_product description, so one SKU is one product row in EDA
        columns.append("product_name")
        mappings["product_name_col"] = "product_name"
    columns += ["total_revenue", "is_cancellation"]
    if "description" not in mapping_roles:
        mappings["description_col"] = None

    con = duckdb.connect(str(ready.path), read_only=True)
    try:
        frame = con.execute(
            "SELECT " + ", ".join(columns) + " FROM v_sales_flat ORDER BY sales_key"
        ).df()
    finally:
        con.close()
    frame = frame.drop(columns=["sales_key"])
    for column in ("invoice_no", "stock_code", "customer_id", "country", "description", "category", "product_name"):
        if column in frame.columns:
            frame[column] = frame[column].astype("object")
    meta = {
        "dataset_id": ready.dataset_id,
        "name": ready.display_name,
        "version": ready.version,
        "source": "warehouse",
        "is_from_registry": True,
        "row_count": int(len(frame)),
        "column_count": int(len(frame.columns)),
        "column_mappings": mappings,
    }
    return frame, meta
