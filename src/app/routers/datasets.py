"""
Dataset registry and ingestion API.

    GET    /api/datasets                         list registered datasets
    GET    /api/datasets/config                  limits, roles, formats, rule catalogue
    POST   /api/datasets/uploads?filename=...    stream a CSV (raw request body) -> inspection
    GET    /api/datasets/samples                 bundled samples that can be loaded explicitly
    POST   /api/datasets/samples/{sample_id}     stage a bundled sample like an upload
    GET    /api/datasets/{id}                    dataset detail incl. version history
    GET    /api/datasets/{id}/inspection         latest inspection
    POST   /api/datasets/{id}/inspection         re-inspect with encoding/delimiter overrides
    POST   /api/datasets/{id}/ingest             start a load job with an explicit mapping (202)
    GET    /api/datasets/{id}/audit              before/after data-quality audit of a version
    GET    /api/datasets/{id}/issues             example rows per rejection/exclusion/warning
    DELETE /api/datasets/{id}                    delete the dataset and all of its files
    GET    /api/jobs/{job_id}                    job status / progress (poll)
    POST   /api/jobs/{job_id}/cancel             cancel a queued or running job
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query, Request, status

from src.app.schemas.ingestion_schemas import (
    AuditResponse,
    DatasetDetail,
    DatasetListResponse,
    DeleteResponse,
    IngestRequest,
    InspectionResponse,
    IssueSamplesResponse,
    JobStatus,
    ReinspectRequest,
    SampleListResponse,
    UploadResponse,
)
from src.config import settings
from src.ingestion.service import get_ingestion_service

router = APIRouter(prefix="/datasets", tags=["Datasets & Ingestion"])
jobs_router = APIRouter(prefix="/jobs", tags=["Datasets & Ingestion"])


@router.get("", response_model=DatasetListResponse, summary="List registered datasets")
def list_datasets():
    datasets = get_ingestion_service().list_datasets()
    return {"total": len(datasets), "limit": settings.MAX_DATASETS, "datasets": datasets}


@router.get("/config", summary="Ingestion limits, column roles, formats and rule catalogue")
def ingestion_config():
    return get_ingestion_service().config()


@router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED,
    response_model=UploadResponse,
    summary="Upload a CSV file (raw request body) and inspect it",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}},
                        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def upload_dataset(
    request: Request,
    filename: str = Query(..., min_length=1, max_length=255, description="Original file name (display only)."),
    name: Optional[str] = Query(None, max_length=120, description="Optional display name."),
):
    """
    Streams the request body to disk (bounded memory, hard size limit), stores it as an
    immutable raw upload under a generated dataset ID and returns the inspection:
    encoding, delimiter, header, 50-row preview, column profiles and the proposed mapping.
    Nothing is loaded until ``POST /api/datasets/{id}/ingest`` is called.
    """
    return await get_ingestion_service().receive_upload(request, filename, name)


@router.get("/samples", response_model=SampleListResponse, summary="Bundled sample datasets")
def list_samples():
    return {"samples": get_ingestion_service().list_samples()}


@router.post("/samples/{sample_id}", status_code=status.HTTP_201_CREATED, response_model=UploadResponse,
             summary="Stage a bundled sample dataset (explicit user action, never automatic)")
def stage_sample(sample_id: str):
    return get_ingestion_service().create_sample_dataset(sample_id)


@router.get("/{dataset_id}", response_model=DatasetDetail, summary="Dataset detail")
def get_dataset(dataset_id: str):
    return get_ingestion_service().dataset_detail(dataset_id)


@router.get("/{dataset_id}/inspection", response_model=InspectionResponse, summary="Latest inspection")
def get_inspection(dataset_id: str):
    return get_ingestion_service().inspection(dataset_id)


@router.post("/{dataset_id}/inspection", response_model=InspectionResponse,
             summary="Re-inspect with explicit encoding / delimiter / decimal separator")
def reinspect(dataset_id: str, body: ReinspectRequest):
    return get_ingestion_service().reinspect(
        dataset_id, encoding=body.encoding, delimiter=body.delimiter, decimal_separator=body.decimal_separator
    )


@router.post("/{dataset_id}/ingest", status_code=status.HTTP_202_ACCEPTED, response_model=JobStatus,
             summary="Load the dataset with an explicit column mapping (background job)")
def ingest(dataset_id: str, body: IngestRequest):
    return get_ingestion_service().start_ingest(dataset_id, body.model_dump())


@router.get("/{dataset_id}/audit", response_model=AuditResponse, summary="Before/after data-quality audit")
def audit(dataset_id: str, version: Optional[int] = Query(None, ge=1)):
    return get_ingestion_service().audit(dataset_id, version)


@router.get("/{dataset_id}/issues", response_model=IssueSamplesResponse,
            summary="Example records per rejection reason, cleaning rule or warning")
def issues(
    dataset_id: str,
    kind: Optional[str] = Query(None, description="rejected | excluded | warning"),
    code: Optional[str] = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=200),
):
    return get_ingestion_service().issue_samples(dataset_id, kind, code, limit)


@router.delete("/{dataset_id}", response_model=DeleteResponse, summary="Delete a dataset and all of its files")
def delete_dataset(dataset_id: str):
    return get_ingestion_service().delete_dataset(dataset_id)


@jobs_router.get("/{job_id}", response_model=JobStatus, summary="Job status and progress")
def job_status(job_id: str):
    return get_ingestion_service().job_status(job_id)


@jobs_router.post("/{job_id}/cancel", response_model=JobStatus, summary="Cancel a queued or running job")
def cancel_job(job_id: str):
    return get_ingestion_service().cancel_job(job_id)
