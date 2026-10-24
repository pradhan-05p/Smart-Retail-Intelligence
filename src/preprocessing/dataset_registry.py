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
        self.cleanup_invalid_datasets()

    def cleanup_invalid_datasets(self) -> bool:
        """Removes all datasets whose raw and cleaned files no longer exist on disk."""
        changed = False
        for k in list(self.registry.keys()):
            if k == "online_retail_ii":
                continue
            d = self.registry[k]
            has_cleaned = self._file_exists(d.get("cleaned_path"))
            has_raw = self._file_exists(d.get("raw_path"))
            if not has_cleaned and not has_raw:
                del self.registry[k]
                changed = True
        if changed:
            self._save()
        return changed

    def _load(self) -> Dict[str, Dict[str, Any]]:
        """Loads registry from JSON file or initializes with default benchmark."""
        data = {}
        if self.registry_file.exists():
            try:
                with open(self.registry_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}

        if not self.registry_file.exists() and settings.CLEANED_DATA_FILE.exists():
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

    def delete_dataset(self, dataset_id: str, delete_files: bool = True) -> bool:
        """
        Removes a dataset from the registry and optionally deletes its raw and processed files.
        If the deleted dataset was active, falls back to another available dataset.
        """
        self.registry = self._load()
        if dataset_id not in self.registry:
            return False

        entry = self.registry.pop(dataset_id)
        was_active = entry.get("is_active_for_olap", False)

        if delete_files:
            for key in ["cleaned_path", "basket_path", "raw_path"]:
                path_str = entry.get(key)
                if not path_str:
                    continue
                p = Path(path_str)
                if not p.is_absolute():
                    p = settings.PROJECT_ROOT / p

                benchmark_raw = (settings.DATA_RAW_DIR / "online_retail_II.xlsx").resolve()
                benchmark_cleaned = settings.CLEANED_DATA_FILE.resolve()

                try:
                    p_resolved = p.resolve()
                    if p.exists() and p_resolved != benchmark_raw and p_resolved != benchmark_cleaned:
                        p.unlink()
                except Exception:
                    pass

        if was_active:
            valid_remaining = [
                d for d in self.registry.values()
                if self._file_exists(d.get("cleaned_path")) or self._file_exists(d.get("raw_path"))
            ]
            if valid_remaining:
                fallback_id = "online_retail_ii" if "online_retail_ii" in self.registry else valid_remaining[0]["dataset_id"]
                for k, d in self.registry.items():
                    d["is_active_for_olap"] = (k == fallback_id)

        self._save()
        return True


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
        olap_ready: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Registers or updates a dataset entry."""
        now = datetime.datetime.now().isoformat()

        # If this dataset is set as active, deactivate others
        if is_active:
            for d in self.registry.values():
                d["is_active_for_olap"] = False

        computed_olap = olap_ready if olap_ready is not None else (cleaning_status == "cleaned" and cleaned_path is not None)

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
            "olap_ready": computed_olap,
            "is_active_for_olap": is_active,
            "metrics": metrics or {},
        }

        self.registry[dataset_id] = record
        self._save()
        return record

    @staticmethod
    def _file_exists(path_str: Optional[str]) -> bool:
        if not path_str:
            return False
        p = Path(path_str)
        if not p.is_absolute():
            p = settings.PROJECT_ROOT / p
        return p.exists()

    def get_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves metadata for a specific dataset ID."""
        self.registry = self._load()
        return self.registry.get(dataset_id)

    def list_datasets(self) -> List[Dict[str, Any]]:
        """Returns all registered datasets with existing files, sorted by creation date."""
        self.registry = self._load()
        self.cleanup_invalid_datasets()
        valid = []
        for d in self.registry.values():
            if self._file_exists(d.get("cleaned_path")) or self._file_exists(d.get("raw_path")):
                valid.append(d)
        return sorted(
            valid,
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )

    def get_active_dataset(self) -> Optional[Dict[str, Any]]:
        """Returns the currently active dataset for OLAP/analytics with valid existing files."""
        self.registry = self._load()
        # 1. Check explicitly active dataset if its file exists
        for record in self.registry.values():
            if record.get("is_active_for_olap"):
                if self._file_exists(record.get("cleaned_path")) or self._file_exists(record.get("raw_path")):
                    return record

        # 2. Prefer benchmark online_retail_ii if available
        benchmark = self.registry.get("online_retail_ii")
        if benchmark:
            if self._file_exists(benchmark.get("cleaned_path")) or self._file_exists(benchmark.get("raw_path")):
                return benchmark

        # 3. Fall back to any cleaned dataset that exists on disk
        for record in self.registry.values():
            if record.get("olap_ready") and self._file_exists(record.get("cleaned_path")):
                return record

        return None

    def set_active_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        """Sets a dataset as active for OLAP."""
        self.registry = self._load()
        if dataset_id not in self.registry:
            return None
        for k, record in self.registry.items():
            record["is_active_for_olap"] = (k == dataset_id)
        self._save()
        return self.registry[dataset_id]


registry = DatasetRegistry()
