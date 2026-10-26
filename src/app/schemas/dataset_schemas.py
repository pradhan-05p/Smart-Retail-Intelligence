"""
Pydantic schemas for the stateless dataset profiling endpoints (Phase 1).
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel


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
