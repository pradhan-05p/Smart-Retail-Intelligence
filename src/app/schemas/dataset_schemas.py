"""
Pydantic Schemas for Dataset Discovery, Profiling, and Universal Feasibility Endpoints.
"""

from typing import Dict, List, Optional, Any, Union
from pydantic import BaseModel, Field


class DiscoveredDataset(BaseModel):
    name: str
    relative_path: str
    absolute_path: str
    category: str  # 'raw' or 'processed'
    format: str
    size_bytes: int
    size_formatted: str
    is_excel: bool
    sheet_names: List[str] = []


class AvailableDatasetsResponse(BaseModel):
    total_datasets: int
    datasets: List[DiscoveredDataset]


class DatasetProfileRequest(BaseModel):
    file_path: Optional[str] = Field(
        default=None,
        description="Path to dataset file (relative to project root or absolute). If omitted, defaults to primary raw/processed dataset.",
    )
    sheet_name: Optional[Union[str, int]] = Field(
        default=None,
        description="Specific sheet name or index for Excel workbooks. If None, stacks all sheets.",
    )
    sample_size: Optional[int] = Field(
        default=None,
        description="Maximum rows to load for fast profiling (None for full scan).",
    )
    save_report: bool = Field(
        default=True,
        description="Whether to save JSON and Markdown profile reports to outputs/profiling.",
    )


class SuitabilityItem(BaseModel):
    status: str
    summary: str
    columns_used: List[str] = []
    missing_required: List[str] = []
    data_quality_issues: List[str] = []
    remedy_recommendations: List[str] = []
    # Backward compatibility aliases
    prerequisites_met: List[str] = []
    missing_prerequisites: List[str] = []
    warnings_and_leakage_risks: List[str] = []
    recommendations: List[str] = []


class SchemaMappingInfo(BaseModel):
    mapped_columns: Dict[str, str]
    reverse_mapping: Dict[str, str]
    missing_required: List[str]
    missing_extended: List[str]
    unmapped_columns: List[str]
    mapping_confidence: Dict[str, float]
    is_canonical: bool


class DatasetProfileResponse(BaseModel):
    metadata: Dict[str, Any]
    schema_mapping: SchemaMappingInfo
    inferred_roles: Optional[Dict[str, Any]] = None
    column_profiles: Dict[str, Any]
    quality_metrics: Dict[str, Any]
    suitability_assessments: Dict[str, SuitabilityItem]
    feasibility_report: Optional[Dict[str, Any]] = None
    data_preview: Optional[Dict[str, Any]] = None
    sample_records: List[Dict[str, Any]]
    readable_summary: str


class UniversalUploadResponse(BaseModel):
    success: bool
    dataset_id: str
    filename: str
    format: str
    size_bytes: int
    dataset_domain: str
    summary_metrics: Dict[str, Any]
    data_preview: Dict[str, Any]
    feasibility_report: Dict[str, Any]
    cleaning_plan: Dict[str, Any]
    registered_in_catalog: bool
    is_active_for_olap: bool
