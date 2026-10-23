"""
Dataset Registry for Multi-Dataset Management.
Tracks all raw and processed datasets, their schemas, suitability, cleaning status,
and the currently active dataset for OLAP and analytics.
"""

from pathlib import Path
from typing import Dict, List, Optional, Any
import json
import datetime
import re

from src.config import settings

REGISTRY_FILE = settings.OUTPUTS_DIR / "dataset_registry.json"


def sanitize_dataset_id(name: str) -> str:
    """Creates a clean, URL-safe alphanumeric ID from a filename."""
    base = Path(name).stem.lower()
    clean = re.sub(r"[^a-z0-9_]+", "_", base).strip("_")
    return clean or "dataset"


class DatasetRegistry:
    """Manages metadata for all uploaded and processed retail datasets."""

    def __init__(self, registry_file: Path = REGISTRY_FILE):
        self.registry_file = registry_file
        self.registry: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        """Loads registry from JSON file or initializes with default benchmark."""
        data = {}
        if self.registry_file.exists():
            try:
                with open(self.registry_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}

        if not data and settings.CLEANED_DATA_FILE.exists():
            raw_path = settings.DATA_RAW_DIR / "online_retail_II.xlsx"
            data["online_retail_ii"] = {
                "dataset_id": "online_retail_ii",
                "name": "Online Retail II (Benchmark)",
                "created_at": datetime.datetime.now().isoformat(),
                "updated_at": datetime.datetime.now().isoformat(),
                "raw_path": str(raw_path),
                "cleaned_path": str(settings.CLEANED_DATA_FILE),
                "basket_path": str(settings.BASKET_DATA_FILE),
                "format": ".xlsx",
                "size_bytes": raw_path.stat().st_size if raw_path.exists() else 45622278,
                "can_be_analyzed": True,
                "suitability_summary": {"olap": "SUPPORTED", "eda": "SUPPORTED"},
                "cleaning_status": "cleaned",
                "olap_ready": True,
                "is_active_for_olap": True,
                "metrics": {
                    "cleaned_rows": 779425,
                    "unique_invoices": 36969,
                    "unique_customers": 5878,
                    "total_revenue": 17374804.27,
                },
            }
        return data


    def _save(self):
        """Persists registry to disk."""
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.registry_file, "w", encoding="utf-8") as f:
            json.dump(self.registry, f, indent=2)

    def register_dataset(
        self,
        dataset_id: str,
        name: str,
        raw_path: str,
        format: str,
        size_bytes: int,
        can_be_analyzed: bool,
        suitability_summary: Dict[str, str],
        cleaned_path: Optional[str] = None,
        basket_path: Optional[str] = None,
        cleaning_status: str = "pending",
        metrics: Optional[Dict[str, Any]] = None,
        is_active: bool = False,
    ) -> Dict[str, Any]:
        """Registers or updates a dataset entry."""
        now = datetime.datetime.now().isoformat()

        # If this dataset is set as active, deactivate others
        if is_active:
            for d in self.registry.values():
                d["is_active_for_olap"] = False

        record = {
            "dataset_id": dataset_id,
            "name": name,
            "created_at": now,
            "updated_at": now,
            "raw_path": raw_path,
            "cleaned_path": cleaned_path,
            "basket_path": basket_path,
            "format": format,
            "size_bytes": size_bytes,
            "can_be_analyzed": can_be_analyzed,
            "suitability_summary": suitability_summary,
            "cleaning_status": cleaning_status,
            "olap_ready": cleaning_status == "cleaned" and cleaned_path is not None,
            "is_active_for_olap": is_active,
            "metrics": metrics or {},
        }

        self.registry[dataset_id] = record
        self._save()
        return record

    def get_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves metadata for a specific dataset ID."""
        return self.registry.get(dataset_id)

    def list_datasets(self) -> List[Dict[str, Any]]:
        """Returns all registered datasets sorted by creation date."""
        return sorted(
            list(self.registry.values()),
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )

    def get_active_dataset(self) -> Optional[Dict[str, Any]]:
        """Returns the currently active dataset for OLAP/analytics with valid existing files."""
        # 1. Check explicitly active dataset if its file exists
        for record in self.registry.values():
            if record.get("is_active_for_olap"):
                c_path = record.get("cleaned_path")
                r_path = record.get("raw_path")
                if (c_path and Path(c_path).exists()) or (r_path and Path(r_path).exists()):
                    return record

        # 2. Prefer benchmark online_retail_ii if available
        benchmark = self.registry.get("online_retail_ii")
        if benchmark:
            c_path = benchmark.get("cleaned_path")
            r_path = benchmark.get("raw_path")
            if (c_path and Path(c_path).exists()) or (r_path and Path(r_path).exists()):
                return benchmark

        # 3. Fall back to any cleaned dataset that exists on disk
        for record in self.registry.values():
            if record.get("olap_ready"):
                c_path = record.get("cleaned_path")
                if c_path and Path(c_path).exists():
                    return record

        return None

    def set_active_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Sets a dataset as active for OLAP."""
        if dataset_id not in self.registry:
            return None
        for k, record in self.registry.items():
            record["is_active_for_olap"] = (k == dataset_id)
        self._save()
        return self.registry[dataset_id]


registry = DatasetRegistry()
