"""
Typed errors for the ingestion system.

Every error carries an HTTP status, a stable machine-readable ``code`` and a
human-readable ``message``. Messages never contain filesystem paths, SQL or
stack traces; the API layer serialises them verbatim.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class IngestionError(Exception):
    """Base class for all expected (user-facing) ingestion errors."""

    status_code: int = 400
    code: str = "ingestion_error"

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        status_code: Optional[int] = None,
        hint: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.hint = hint
        self.details = details or {}

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"detail": self.message, "code": self.code}
        if self.hint:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload


class InvalidRequest(IngestionError):
    status_code = 400
    code = "invalid_request"


class InvalidDatasetId(IngestionError):
    status_code = 400
    code = "invalid_dataset_id"


class DatasetNotSelected(IngestionError):
    status_code = 400
    code = "dataset_not_selected"


class DatasetNotFound(IngestionError):
    status_code = 404
    code = "dataset_not_found"


class JobNotFound(IngestionError):
    status_code = 404
    code = "job_not_found"


class DatasetNotReady(IngestionError):
    status_code = 409
    code = "dataset_not_ready"


class Conflict(IngestionError):
    status_code = 409
    code = "conflict"


class DatasetLimitReached(IngestionError):
    status_code = 409
    code = "dataset_limit_reached"


class UploadTooLarge(IngestionError):
    status_code = 413
    code = "upload_too_large"


class InvalidUpload(IngestionError):
    """The uploaded file cannot be read as a CSV table (empty, binary, malformed header...)."""

    status_code = 422
    code = "invalid_upload"


class InvalidMapping(IngestionError):
    status_code = 422
    code = "invalid_mapping"


class IngestionCancelled(IngestionError):
    status_code = 409
    code = "ingestion_cancelled"


class VerificationFailed(IngestionError):
    """Raised when post-load warehouse verification fails; the version is never published."""

    status_code = 500
    code = "warehouse_verification_failed"
