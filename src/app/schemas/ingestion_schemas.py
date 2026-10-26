"""
Pydantic v2 request/response models for the dataset ingestion & registry API.

Large nested documents (inspection results and load manifests) are typed as
``Dict[str, Any]``; their structure is documented in README "Data ingestion".
Top-level envelopes are validated so contract drift is caught by tests.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

EncodingName = Literal["utf-8", "utf-16", "cp1252", "latin-1"]
DelimiterChar = Literal[",", ";", "\t", "|"]
DecimalSeparator = Literal[".", ","]
DateFormatGroup = Literal["iso", "dmy", "mdy"]
DatasetStatus = Literal["uploaded", "processing", "ready", "failed", "deleting"]
JobState = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class IngestRequest(BaseModel):
    """Explicit instructions for loading an uploaded file into the warehouse."""

    model_config = ConfigDict(extra="forbid")

    mapping: Dict[str, Optional[str]] = Field(
        ..., description="Canonical role -> source column name (exactly as in the inspected header) or null."
    )
    date_format: Optional[DateFormatGroup] = Field(
        None, description="Timestamp format group. Required when detection reports day/month ambiguity."
    )
    apply_cleaning: bool = Field(False, description="Apply the project's retail cleaning rules.")
    exclude_service_codes: bool = Field(False, description="Also exclude non-merchandise service stock codes.")
    display_name: Optional[str] = Field(None, max_length=120)
    encoding: Optional[EncodingName] = None
    delimiter: Optional[DelimiterChar] = None
    decimal_separator: Optional[DecimalSeparator] = None

    @field_validator("mapping")
    @classmethod
    def _bounded_mapping(cls, value: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
        if len(value) > 64:
            raise ValueError("mapping has too many entries")
        for key, col in value.items():
            if len(key) > 64 or (col is not None and len(col) > 256):
                raise ValueError("mapping keys/values are too long")
        return value


class ReinspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encoding: Optional[EncodingName] = None
    delimiter: Optional[DelimiterChar] = None
    decimal_separator: Optional[DecimalSeparator] = None


class JobProgress(BaseModel):
    fraction: float = 0.0
    rows_read: Optional[int] = None
    bytes_read: Optional[int] = None
    bytes_total: Optional[int] = None


class JobStatus(BaseModel):
    job_id: str
    dataset_id: str
    version: Optional[int] = None
    kind: str
    status: JobState
    stage: Optional[str] = None
    stages: List[str]
    progress: JobProgress
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    error: Optional[str] = None


class DatasetSource(BaseModel):
    size_bytes: int
    sha256: str
    columns: Optional[int] = None
    estimated_rows: Optional[int] = None


class DatasetLoadSummary(BaseModel):
    version: int
    loaded_at: Optional[str] = None
    records_read: Optional[int] = None
    rows_rejected: Optional[int] = None
    rows_excluded: Optional[int] = None
    rows_loaded: Optional[int] = None
    retention_rate_pct: Optional[float] = None
    date_min: Optional[str] = None
    date_max: Optional[str] = None
    cleaning_applied: Optional[bool] = None
    capabilities: Optional[Dict[str, Any]] = None


class DatasetSummary(BaseModel):
    dataset_id: str
    display_name: str
    original_filename: str
    source_kind: Literal["upload", "sample"]
    status: DatasetStatus
    created_at: str
    updated_at: str
    source: DatasetSource
    current_version: Optional[int] = None
    selectable: bool
    summary: Optional[DatasetLoadSummary] = None
    last_error: Optional[str] = None
    job: Optional[JobStatus] = None


class DatasetDetail(DatasetSummary):
    versions: List[Dict[str, Any]] = Field(default_factory=list)


class DatasetListResponse(BaseModel):
    total: int
    limit: int
    datasets: List[DatasetSummary]


class UploadResponse(BaseModel):
    dataset: DatasetSummary
    inspection: Dict[str, Any]


class InspectionResponse(BaseModel):
    dataset: DatasetSummary
    inspection: Optional[Dict[str, Any]] = None


class AuditResponse(BaseModel):
    dataset: DatasetSummary
    version: int
    version_status: str
    version_error: Optional[str] = None
    published: bool
    stage_definitions: Dict[str, str]
    manifest: Dict[str, Any]


class DeleteResponse(BaseModel):
    dataset_id: str
    display_name: str
    deleted: bool
    files_removed: bool
    message: str


class IssueSample(BaseModel):
    kind: str
    code: str
    record_no: int
    line_no: int
    values: List[Optional[str]]


class IssueSamplesResponse(BaseModel):
    dataset_id: str
    columns: List[str]
    samples: List[IssueSample]


class SampleInfo(BaseModel):
    sample_id: str
    label: str
    description: str
    available: bool
    size_bytes: Optional[int] = None


class SampleListResponse(BaseModel):
    samples: List[SampleInfo]
