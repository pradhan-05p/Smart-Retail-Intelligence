"""
Pydantic Schemas for Preprocessing and Pipeline Endpoints.
"""

from typing import Dict, List, Optional, Any, Union
from pydantic import BaseModel, Field


class PreprocessingRunRequest(BaseModel):
    file_path: Optional[str] = Field(
        default=None,
        description="Path to raw retail dataset. If omitted, uses default raw Excel/CSV dataset in data/raw/.",
    )
    dataset_id: Optional[str] = Field(
        default=None,
        description="Unique identifier for the dataset. If omitted, generated automatically from filename.",
    )
    sheet_name: Optional[Union[str, int]] = Field(
        default=None,
        description="Sheet name or index if Excel input.",
    )
    sample_size: Optional[int] = Field(
        default=None,
        description="Optional row limit for fast test execution.",
    )
    set_as_active: bool = Field(
        default=True,
        description="Whether to set this cleaned dataset as the active source for OLAP and analytics.",
    )


class PreprocessingRunResponse(BaseModel):
    dataset_id: str
    can_be_analyzed: bool
    status: str
    olap_ready: bool
    is_active_for_olap: bool = False
    initial_rows: int = 0
    cleaned_rows: int = 0
    removed_rows: int = 0
    retention_percentage: float = 0.0
    unique_invoices: int = 0
    unique_customers: int = 0
    unique_products: int = 0
    total_revenue: float = 0.0
    date_range: Dict[str, Any] = {}
    cleaning_summary: List[Dict[str, Any]] = []
    rollup_summary: List[Dict[str, Any]] = []
    outlier_analysis: Dict[str, Any] = {}
    basket_statistics: Dict[str, Any] = {}
    validation_checks: List[Dict[str, Any]] = []
    file_paths: Dict[str, str] = {}
    message: Optional[str] = None


class DatasetRegistryEntry(BaseModel):
    dataset_id: str
    name: str
    created_at: str
    updated_at: str
    raw_path: str
    cleaned_path: Optional[str] = None
    basket_path: Optional[str] = None
    format: str
    size_bytes: int
    can_be_analyzed: bool
    suitability_summary: Dict[str, str]
    cleaning_status: str
    olap_ready: bool
    is_active_for_olap: bool
    metrics: Dict[str, Any] = {}


class DatasetListResponse(BaseModel):
    total_datasets: int
    active_dataset_id: Optional[str]
    datasets: List[DatasetRegistryEntry]
