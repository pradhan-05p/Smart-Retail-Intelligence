"""
Ingestion service: the single entry point for uploads, inspection, loading,
dataset lookup and deletion. Routers and analytics only talk to this module.

Storage layout (all under ``DATASETS_DIR``; nothing is ever written to data/raw):

    .incoming/<token>.part                 upload in progress (removed on failure/restart)
    <dataset_id>/source/original.csv       immutable raw upload (read-only, SHA-256 recorded)
    <dataset_id>/warehouse/v<N>.duckdb     published star schema of version N
    <dataset_id>/warehouse/v<N>.building.duckdb, tmp/   only while a load runs

A version becomes visible to readers only through ``Registry.publish_version``,
which runs after the warehouse file has been fully built, verified, checkpointed,
closed and atomically renamed. Failed or cancelled loads delete their files and
leave the previously published version (if any) untouched.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb

from src.config import settings
from src.ingestion import ids
from src.ingestion.csv_source import SUPPORTED_DELIMITERS, SUPPORTED_ENCODINGS, _sample_records, decode_head, sniff_encoding
from src.ingestion.dates import DATE_FORMAT_GROUPS, detect_date_format, group_catalog
from src.ingestion.errors import (
    Conflict,
    DatasetLimitReached,
    DatasetNotFound,
    DatasetNotReady,
    DatasetNotSelected,
    IngestionCancelled,
    IngestionError,
    InvalidMapping,
    InvalidRequest,
    InvalidUpload,
    UploadTooLarge,
)
from src.ingestion.inspection import NULL_TOKENS, inspect_file
from src.ingestion.jobs import JobRunner, LiveJob
from src.ingestion.mapping import mapping_by_name, validate_mapping
from src.ingestion.pipeline import CLEANING_RULES, REJECTION_RULES, SERVICE_RULE, STAGES, WARNING_DEFS, IngestConfig, IngestionPipeline, NothingToLoad
from src.ingestion.registry import Registry, utcnow
from src.ingestion.roles import role_catalog

logger = logging.getLogger("sri.ingestion")

SOURCE_RELATIVE = "source/original.csv"
ALLOWED_EXTENSIONS = (".csv", ".txt", ".tsv")
PERSIST_INTERVAL_S = 1.0

SAMPLES: Dict[str, Dict[str, Any]] = {
    "online_retail_ii": {
        "label": "Online Retail II — cleaned benchmark CSV (bundled)",
        "description": "UCI Online Retail II transactions 2009-2011 as cleaned by the offline benchmark pipeline. "
                       "Loaded only when you choose it.",
        "path": lambda: settings.SAMPLE_ONLINE_RETAIL_CSV,
        "filename": "online_retail_cleaned.csv",
    },
}

STAGE_DEFINITIONS = {
    "raw": "Records exactly as read from the uploaded file (after CSV parsing only). Column statistics use the "
           "raw text; records with a wrong field count are counted but cannot be profiled per column.",
    "validated": "Records that passed structural and type validation (keys present, valid timestamp and numbers), "
                 "with values trimmed, null tokens treated as missing and identifiers normalised.",
    "cleaned": "Validated records remaining after the optional cleaning rules. Equal to 'validated' when "
               "cleaning was not applied.",
    "warehouse": "Rows actually stored in fact_sales, recomputed from the star schema after loading. Must equal "
                 "'cleaned' or the version is not published.",
}


@dataclass
class ReadyDataset:
    dataset_id: str
    version: int
    path: Path
    display_name: str
    mapped_roles: List[str]
    manifest: Dict[str, Any]


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _on_rm_error(func, path, exc_info):  # pragma: no cover - platform specific
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except Exception:
        raise


def _remove_tree(path: Path, attempts: int = 5) -> bool:
    root = ids.datasets_root()
    resolved = path.resolve()
    if resolved == root or root not in resolved.parents:
        raise RuntimeError("Refusing to delete a path outside the datasets directory.")
    for attempt in range(attempts):
        if not resolved.exists():
            return True
        try:
            shutil.rmtree(resolved, onerror=_on_rm_error)
            return True
        except OSError:
            time.sleep(0.2 * (attempt + 1))
    return not resolved.exists()


def _remove_files(*paths: Path) -> None:
    for path in paths:
        for candidate in (path, Path(str(path) + ".wal")):
            try:
                if candidate.is_dir():
                    shutil.rmtree(candidate, ignore_errors=True)
                elif candidate.exists():
                    candidate.unlink()
            except OSError:
                logger.warning("Could not remove temporary file %s", candidate.name)


def _codec_for(encoding: str) -> str:
    return {"utf-8": "utf-8-sig", "utf-16": "utf-16", "cp1252": "cp1252", "latin-1": "latin-1"}[encoding]


class IngestionService:
    def __init__(self, registry: Optional[Registry] = None) -> None:
        self.registry = registry or Registry()
        self.jobs = JobRunner(settings.INGEST_WORKERS)
        self._recover()

    # ── startup recovery ────────────────────────────────────────────────────

    def _recover(self) -> None:
        try:
            self.registry.recover_interrupted()
            for part in ids.incoming_dir().glob("*.part"):
                try:
                    part.unlink()
                except OSError:
                    pass
            for dataset_id in self.registry.datasets_marked_deleting():
                if _remove_tree(ids.dataset_dir(dataset_id)):
                    self.registry.delete_dataset_rows(dataset_id)
            known = set(self.registry.list_all_dataset_ids())
            for child in ids.datasets_root().iterdir():
                if not child.is_dir() or not ids.DATASET_ID_PATTERN.fullmatch(child.name):
                    continue
                if child.name not in known:
                    _remove_tree(child)  # orphan from an interrupted registration
                    continue
                wdir = child / "warehouse"
                for building in wdir.glob("*.building.duckdb*") if wdir.exists() else []:
                    _remove_files(building)
                if (child / "tmp").exists():
                    shutil.rmtree(child / "tmp", ignore_errors=True)
        except Exception:  # never prevent the app from starting
            logger.exception("Ingestion recovery step failed")

    def shutdown(self) -> None:
        self.jobs.shutdown()

    # ── public catalogue / configuration ────────────────────────────────────

    def config(self) -> Dict[str, Any]:
        return {
            "limits": {
                "max_upload_bytes": settings.MAX_UPLOAD_BYTES,
                "max_datasets": settings.MAX_DATASETS,
                "max_columns": settings.CSV_MAX_COLUMNS,
                "max_field_bytes": settings.CSV_MAX_FIELD_BYTES,
            },
            "accepted_extensions": list(ALLOWED_EXTENSIONS),
            "encodings": [{"value": k, "label": v} for k, v in SUPPORTED_ENCODINGS.items()],
            "delimiters": [{"value": k, "label": v} for k, v in SUPPORTED_DELIMITERS.items()],
            "decimal_separators": [{"value": ".", "label": "Point (1234.56)"}, {"value": ",", "label": "Comma (1234,56)"}],
            "date_formats": group_catalog(),
            "roles": role_catalog(),
            "null_tokens": NULL_TOKENS,
            "cleaning_rules": [{"code": c, "label": l, "description": d} for c, l, d in CLEANING_RULES],
            "optional_rules": [{"code": SERVICE_RULE[0], "label": SERVICE_RULE[1], "description": SERVICE_RULE[2]}],
            "rejection_reasons": [{"code": c, "label": l, "description": d} for c, l, d in REJECTION_RULES],
            "warnings": [{"code": c, "label": l, "description": d} for c, l, d in WARNING_DEFS],
            "stages": STAGES,
            "stage_definitions": STAGE_DEFINITIONS,
            "revenue_tolerance": settings.REVENUE_TOLERANCE,
        }

    def list_samples(self) -> List[Dict[str, Any]]:
        out = []
        for sample_id, spec in SAMPLES.items():
            path: Path = spec["path"]()
            out.append({
                "sample_id": sample_id,
                "label": spec["label"],
                "description": spec["description"],
                "available": path.is_file(),
                "size_bytes": path.stat().st_size if path.is_file() else None,
            })
        return out

    # ── uploads ─────────────────────────────────────────────────────────────

    def _check_capacity(self) -> None:
        if self.registry.count_datasets() >= settings.MAX_DATASETS:
            raise DatasetLimitReached(
                f"The dataset limit ({settings.MAX_DATASETS}) has been reached. Delete a dataset before uploading another."
            )

    @staticmethod
    def validate_filename(filename: Optional[str]) -> str:
        name = ids.sanitize_filename(filename)
        if not name.lower().endswith(ALLOWED_EXTENSIONS):
            raise InvalidUpload(
                f"Unsupported file type for '{name}'. Upload a .csv file (comma, semicolon, tab or pipe delimited).",
                code="unsupported_file_type",
            )
        return name

    async def receive_upload(self, request, filename: Optional[str], display_name: Optional[str]) -> Dict[str, Any]:
        """Stream the raw request body to disk with a hard size limit, then register and inspect it."""
        from starlette.concurrency import run_in_threadpool
        from starlette.requests import ClientDisconnect

        name = self.validate_filename(filename)
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > settings.MAX_UPLOAD_BYTES:
                    raise UploadTooLarge(self._too_large_message())
            except ValueError as exc:
                raise InvalidRequest("Invalid Content-Length header.") from exc
        self._check_capacity()

        part = ids.incoming_dir() / f"{secrets.token_hex(8)}.part"
        digest = hashlib.sha256()
        size = 0
        try:
            with open(part, "wb") as fh:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > settings.MAX_UPLOAD_BYTES:
                        raise UploadTooLarge(self._too_large_message())
                    digest.update(chunk)
                    fh.write(chunk)
        except ClientDisconnect as exc:
            _remove_files(part)
            raise InvalidUpload("The upload was interrupted before it finished.", code="upload_interrupted") from exc
        except BaseException:
            _remove_files(part)
            raise
        if size == 0:
            _remove_files(part)
            raise InvalidUpload("The uploaded file is empty (0 bytes).", code="empty_file")
        return await run_in_threadpool(self._register_staged, part, digest.hexdigest(), size, name, display_name, "upload")

    def create_sample_dataset(self, sample_id: str) -> Dict[str, Any]:
        spec = SAMPLES.get(sample_id)
        if spec is None:
            raise DatasetNotFound("Unknown sample dataset.", code="sample_not_found")
        source: Path = spec["path"]()
        if not source.is_file():
            raise DatasetNotFound(
                "The bundled sample file is not present on this server.", code="sample_not_available",
                hint="Place the cleaned Online Retail II CSV at the configured SAMPLE_ONLINE_RETAIL_CSV path.",
            )
        size = source.stat().st_size
        if size > settings.MAX_UPLOAD_BYTES:
            raise UploadTooLarge(self._too_large_message())
        self._check_capacity()
        part = ids.incoming_dir() / f"{secrets.token_hex(8)}.part"
        digest = hashlib.sha256()
        try:
            with open(source, "rb") as src, open(part, "wb") as dst:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    digest.update(chunk)
                    dst.write(chunk)
        except BaseException:
            _remove_files(part)
            raise
        return self._register_staged(part, digest.hexdigest(), size, spec["filename"], spec["label"], "sample")

    def _too_large_message(self) -> str:
        return f"The file exceeds the upload limit of {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB."

    def _register_staged(self, part: Path, sha256: str, size: int, filename: str,
                         display_name: Optional[str], source_kind: str) -> Dict[str, Any]:
        dataset_id = ids.new_dataset_id()
        while ids.dataset_dir(dataset_id).exists():
            dataset_id = ids.new_dataset_id()
        ddir = ids.dataset_dir(dataset_id)
        dest = ddir / SOURCE_RELATIVE
        try:
            dest.parent.mkdir(parents=True, exist_ok=False)
            os.replace(part, dest)
            try:
                inspection = inspect_file(dest)
            except IngestionError:
                raise
            except Exception as exc:
                logger.exception("Inspection failed for upload %s", dataset_id)
                raise InvalidUpload("The file could not be read as a CSV table.", code="unreadable_file") from exc
            os.chmod(dest, stat.S_IREAD)
            record = {
                "dataset_id": dataset_id,
                "display_name": ids.sanitize_display_name(display_name, filename),
                "original_filename": filename,
                "source_kind": source_kind,
                "source_file": SOURCE_RELATIVE,
                "source_size_bytes": size,
                "source_sha256": sha256,
                "inspection": inspection,
            }
            self.registry.create_dataset(record, max_datasets=settings.MAX_DATASETS)
        except BaseException:
            _remove_files(part)
            _remove_tree(ddir)
            raise
        ds = self.registry.get_dataset(dataset_id)
        return {"dataset": self.public_dataset(ds), "inspection": inspection}

    def reinspect(self, dataset_id: str, *, encoding: Optional[str], delimiter: Optional[str],
                  decimal_separator: Optional[str]) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        if ds["status"] == "processing":
            raise Conflict("The dataset is being loaded; wait for the job to finish.")
        source = ids.contained_path(dataset_id, ds["source_file"])
        inspection = inspect_file(source, encoding=encoding, delimiter=delimiter, decimal_separator=decimal_separator)
        self.registry.update_dataset(dataset_id, inspection_json=inspection)
        return {"dataset": self.public_dataset(self.registry.get_dataset(dataset_id)), "inspection": inspection}

    # ── ingest ──────────────────────────────────────────────────────────────

    def start_ingest(self, dataset_id: str, request: Dict[str, Any]) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        if ds["status"] == "processing" or self.registry.active_job_for_dataset(dataset_id):
            raise Conflict("This dataset is already being loaded. Wait for the current job or cancel it.")
        source = ids.contained_path(dataset_id, ds["source_file"])
        inspection = ds.get("inspection") or {}

        encoding = request.get("encoding") or (inspection.get("encoding") or {}).get("encoding")
        delimiter = request.get("delimiter") or (inspection.get("delimiter") or {}).get("value")
        decimal = request.get("decimal_separator") or (inspection.get("decimal_separator") or {}).get("value") or "."
        if encoding not in SUPPORTED_ENCODINGS:
            raise InvalidMapping("Unsupported encoding.", details={"supported": list(SUPPORTED_ENCODINGS)})
        if delimiter not in SUPPORTED_DELIMITERS:
            raise InvalidMapping("Unsupported delimiter.", details={"supported": list(SUPPORTED_DELIMITERS)})
        if decimal not in (".", ","):
            raise InvalidMapping("Decimal separator must be '.' or ','.")
        stored = (
            (inspection.get("encoding") or {}).get("encoding"),
            (inspection.get("delimiter") or {}).get("value"),
            (inspection.get("decimal_separator") or {}).get("value"),
        )
        if (encoding, delimiter, decimal) != stored:
            inspection = inspect_file(source, encoding=encoding, delimiter=delimiter, decimal_separator=decimal)
            self.registry.update_dataset(dataset_id, inspection_json=inspection)

        columns = [c["name"] for c in inspection["header"]["columns"]]
        mapping = validate_mapping(columns, request.get("mapping") or {})

        group = request.get("date_format")
        if group is not None and group not in DATE_FORMAT_GROUPS:
            raise InvalidMapping("Unknown date format.", details={"supported": list(DATE_FORMAT_GROUPS)})
        if group is None:
            detection = self._detect_dates(source, encoding, delimiter, mapping["invoice_date"])
            if detection.get("ambiguous"):
                raise InvalidMapping(
                    "The invoice dates could be read day-first or month-first. Choose the date format explicitly.",
                    code="date_format_required",
                    details={"candidates": detection.get("candidates")},
                )
            if not detection.get("group"):
                raise InvalidMapping(
                    "None of the supported date formats matches the mapped invoice date column.",
                    code="date_format_unrecognised",
                    details={"examples": detection.get("unparsed_examples")},
                )
            group = detection["group"]

        apply_cleaning = bool(request.get("apply_cleaning", False))
        exclude_service = bool(request.get("exclude_service_codes", False))
        if request.get("display_name"):
            self.registry.update_dataset(
                dataset_id, display_name=ids.sanitize_display_name(request["display_name"], ds["display_name"]))

        config = IngestConfig(
            columns=columns, mapping=mapping, encoding=encoding, codec=_codec_for(encoding), delimiter=delimiter,
            decimal_separator=decimal, date_format_group=group, apply_cleaning=apply_cleaning,
            exclude_service_codes=exclude_service, null_tokens=list(NULL_TOKENS),
            revenue_tolerance=float(settings.REVENUE_TOLERANCE),
        )
        config_dict = config.to_dict()
        config_sha = hashlib.sha256(json.dumps(config_dict, sort_keys=True).encode("utf-8")).hexdigest()
        version = self.registry.create_version(dataset_id, config_dict, config_sha)
        job_id = ids.new_job_id()
        try:
            self.registry.create_job(job_id, dataset_id, version)
            self.jobs.submit(job_id, dataset_id, lambda live: self._run_job(live, version, config))
        except BaseException:
            self.registry.fail_version(dataset_id, version, "Could not start the load job.")
            raise
        return self.job_status(job_id)

    def _detect_dates(self, source: Path, encoding: str, delimiter: str, column: int) -> Dict[str, Any]:
        with open(source, "rb") as fh:
            head = fh.read(settings.INSPECT_SAMPLE_BYTES)
        complete = len(head) >= source.stat().st_size
        enc = sniff_encoding(head, complete, encoding if encoding != "utf-16" else None)
        text = decode_head(head, enc, complete)
        records = [r for r in _sample_records(text, delimiter, complete, settings.INSPECT_SAMPLE_ROWS + 1) if r]
        values = [r[column] for r in records[1:] if len(r) > column]
        return detect_date_format(values)

    def _report(self, live: LiveJob, **progress: Any) -> None:
        live.progress.update(progress)
        live.progress["updated_at"] = utcnow()
        now = time.time()
        stage = progress.get("stage")
        if stage != live.last_stage or now - live.last_persist >= PERSIST_INTERVAL_S:
            live.last_stage = stage
            live.last_persist = now
            try:
                self.registry.update_job(live.job_id, stage=stage, progress_json=dict(live.progress))
            except Exception:
                logger.warning("Could not persist progress for job %s", live.job_id)

    def _run_job(self, live: LiveJob, version: int, config: IngestConfig) -> None:
        job_id, dataset_id = live.job_id, live.dataset_id
        ddir = ids.dataset_dir(dataset_id)
        wdir = ddir / "warehouse"
        tmp = ddir / "tmp"
        build = wdir / f"v{version}.building.duckdb"
        final = wdir / f"v{version}.duckdb"
        staging = tmp / f"v{version}.staging.duckdb"
        spill = tmp / f"v{version}.spill"
        try:
            self.registry.update_job(job_id, status="running", stage="parsing", started_at=utcnow())
            if live.cancel_event.is_set():
                raise IngestionCancelled("The load was cancelled.")
            ds = self.registry.get_dataset(dataset_id)
            source = ids.contained_path(dataset_id, ds["source_file"])
            if _hash_file(source) != ds["source_sha256"]:
                raise InvalidUpload("The stored raw upload no longer matches its recorded SHA-256 checksum.",
                                    code="source_integrity")
            wdir.mkdir(parents=True, exist_ok=True)
            tmp.mkdir(parents=True, exist_ok=True)
            _remove_files(build, staging)
            pipeline = IngestionPipeline(
                dataset_id=dataset_id, version=version, source_path=source, source_sha256=ds["source_sha256"],
                build_path=build, staging_path=staging, temp_dir=spill, config=config,
                report=lambda **p: self._report(live, **p), cancel_event=live.cancel_event,
                connection_holder=live.connection_holder,
            )
            manifest = pipeline.run()
            if live.cancel_event.is_set():
                raise IngestionCancelled("The load was cancelled.")
            self._report(live, stage="publishing", fraction=0.995)
            _remove_files(final)
            os.replace(build, final)
            manifest["warehouse"]["file_size_bytes"] = final.stat().st_size
            manifest["config"] = config.to_dict()
            previous = self.registry.publish_version(
                dataset_id, version, warehouse_file=f"warehouse/v{version}.duckdb", manifest=manifest)
            from src.analytics import warehouse_frames

            warehouse_frames.invalidate(dataset_id)
            if previous is not None and previous != version:
                old = wdir / f"v{previous}.duckdb"
                _remove_files(old)
            live.progress.update({"stage": "done", "fraction": 1.0})
            self.registry.update_job(job_id, status="succeeded", stage="done", finished_at=utcnow(),
                                     progress_json=dict(live.progress))
        except IngestionCancelled:
            _remove_files(build, staging, spill)
            self.registry.fail_version(dataset_id, version, "Cancelled by the user.", cancelled=True)
            self.registry.update_job(job_id, status="cancelled", stage="cancelled", finished_at=utcnow(),
                                     error="Cancelled by the user.")
        except NothingToLoad as exc:
            _remove_files(build, staging, spill)
            analysis = exc.analysis
            analysis["config"] = config.to_dict()
            counts = analysis.get("counts", {})
            message = (f"No rows could be loaded: {counts.get('rows_rejected', 0):,} of "
                       f"{counts.get('records_read', 0):,} records were rejected and "
                       f"{counts.get('rows_excluded', 0):,} were excluded by cleaning rules. See the audit for reasons.")
            self.registry.fail_version(dataset_id, version, message, manifest=analysis)
            self.registry.update_job(job_id, status="failed", stage="failed", finished_at=utcnow(), error=message)
        except IngestionError as exc:
            _remove_files(build, staging, spill)
            self.registry.fail_version(dataset_id, version, exc.message)
            self.registry.update_job(job_id, status="failed", stage="failed", finished_at=utcnow(), error=exc.message)
        except Exception:
            logger.exception("Ingestion job %s failed", job_id)
            _remove_files(build, staging, spill)
            message = "The load failed because of an internal error. Details were written to the server log."
            try:
                self.registry.fail_version(dataset_id, version, message)
                self.registry.update_job(job_id, status="failed", stage="failed", finished_at=utcnow(), error=message)
            except Exception:
                logger.exception("Could not record failure for job %s", job_id)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ── jobs ────────────────────────────────────────────────────────────────

    def job_status(self, job_id: str) -> Dict[str, Any]:
        ids.validate_job_id(job_id)
        job = self.registry.get_job(job_id)
        live = self.jobs.get(job_id)
        progress = dict(job.get("progress") or {})
        if live is not None and live.progress:
            progress.update(live.progress)
        stage = progress.get("stage") or job.get("stage")
        if job["status"] in ("succeeded", "failed", "cancelled"):
            stage = job.get("stage") or stage
        return {
            "job_id": job["job_id"],
            "dataset_id": job["dataset_id"],
            "version": job["version"],
            "kind": job["kind"],
            "status": job["status"],
            "stage": stage,
            "stages": STAGES,
            "progress": {
                "fraction": 1.0 if job["status"] == "succeeded" else progress.get("fraction", 0.0),
                "rows_read": progress.get("rows_read"),
                "bytes_read": progress.get("bytes_read"),
                "bytes_total": progress.get("bytes_total"),
            },
            "created_at": job["created_at"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "error": job["error"],
        }

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        status = self.job_status(job_id)
        if status["status"] in ("queued", "running"):
            if not self.jobs.cancel(job_id):
                # Not running in this process (e.g. stale after restart): mark it cancelled.
                self.registry.update_job(job_id, status="cancelled", stage="cancelled", finished_at=utcnow(),
                                         error="Cancelled by the user.")
                self.registry.fail_version(status["dataset_id"], status["version"], "Cancelled by the user.",
                                           cancelled=True)
            self.jobs.wait(job_id, timeout=10)
        return self.job_status(job_id)

    def wait_for_job(self, job_id: str, timeout: float = 120.0) -> Dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.job_status(job_id)
            if status["status"] in ("succeeded", "failed", "cancelled"):
                return status
            time.sleep(0.05)
        return self.job_status(job_id)

    # ── datasets ────────────────────────────────────────────────────────────

    def public_dataset(self, ds: Dict[str, Any]) -> Dict[str, Any]:
        summary = None
        if ds.get("current_version"):
            version = self.registry.get_version(ds["dataset_id"], ds["current_version"])
            manifest = (version or {}).get("manifest") or {}
            counts = manifest.get("counts", {})
            summary = {
                "version": ds["current_version"],
                "loaded_at": (version or {}).get("finished_at"),
                "records_read": counts.get("records_read"),
                "rows_rejected": counts.get("rows_rejected"),
                "rows_excluded": counts.get("rows_excluded"),
                "rows_loaded": counts.get("rows_loaded"),
                "retention_rate_pct": counts.get("retention_rate_pct"),
                "date_min": (version or {}).get("date_min"),
                "date_max": (version or {}).get("date_max"),
                "cleaning_applied": (manifest.get("cleaning") or {}).get("applied"),
                "capabilities": manifest.get("capabilities"),
            }
        job = self.registry.latest_job_for_dataset(ds["dataset_id"])
        inspection = ds.get("inspection") or {}
        return {
            "dataset_id": ds["dataset_id"],
            "display_name": ds["display_name"],
            "original_filename": ds["original_filename"],
            "source_kind": ds["source_kind"],
            "status": ds["status"],
            "created_at": ds["created_at"],
            "updated_at": ds["updated_at"],
            "source": {
                "size_bytes": ds["source_size_bytes"],
                "sha256": ds["source_sha256"],
                "columns": (inspection.get("header") or {}).get("count"),
                "estimated_rows": (inspection.get("sample") or {}).get("estimated_total_rows"),
            },
            "current_version": ds["current_version"],
            "selectable": ds["current_version"] is not None,
            "summary": summary,
            "last_error": ds["last_error"],
            "job": self.job_status(job["job_id"]) if job else None,
        }

    def list_datasets(self) -> List[Dict[str, Any]]:
        return [self.public_dataset(ds) for ds in self.registry.list_datasets()]

    def dataset_detail(self, dataset_id: str) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        detail = self.public_dataset(ds)
        detail["versions"] = [
            {k: v.get(k) for k in ("version", "status", "created_at", "finished_at", "rows_read", "rows_loaded",
                                   "rows_rejected", "rows_excluded", "date_min", "date_max", "error",
                                   "config_sha256")}
            for v in self.registry.list_versions(dataset_id)
        ]
        return detail

    def inspection(self, dataset_id: str) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        return {"dataset": self.public_dataset(ds), "inspection": ds.get("inspection")}

    def resolve_ready(self, dataset_id: Optional[str]) -> ReadyDataset:
        if not dataset_id or dataset_id in ("active", "default"):
            raise DatasetNotSelected(
                "No dataset selected. Upload a CSV or choose a loaded dataset, then pass its dataset_id.",
            )
        ids.validate_dataset_id(dataset_id)
        ds = self.registry.get_dataset(dataset_id)
        if ds["current_version"] is None:
            state = {"uploaded": "has been uploaded but not loaded yet",
                     "processing": "is still being loaded",
                     "failed": "failed to load"}.get(ds["status"], "is not loaded")
            raise DatasetNotReady(f"Dataset '{ds['display_name']}' {state}.", details={"status": ds["status"]})
        version = self.registry.get_version(dataset_id, ds["current_version"])
        if not version or not version.get("warehouse_file"):
            raise DatasetNotReady("The dataset has no published warehouse.")
        path = ids.contained_path(dataset_id, version["warehouse_file"])
        if not path.is_file():
            raise DatasetNotReady("The dataset's warehouse file is missing; reload the dataset.")
        manifest = version.get("manifest") or {}
        config = version.get("config") or {}
        mapped = [role for role, idx in (config.get("mapping") or {}).items() if idx is not None]
        return ReadyDataset(dataset_id=dataset_id, version=int(ds["current_version"]), path=path,
                            display_name=ds["display_name"], mapped_roles=mapped, manifest=manifest)

    def open_warehouse(self, dataset_id: Optional[str]) -> duckdb.DuckDBPyConnection:
        ready = self.resolve_ready(dataset_id)
        con = duckdb.connect(str(ready.path), read_only=True)
        try:
            owner = con.execute("SELECT value FROM meta_dataset WHERE key = 'dataset_id'").fetchone()
        except duckdb.Error:
            con.close()
            raise DatasetNotReady("The warehouse file is not a valid dataset warehouse.")
        if not owner or owner[0] != dataset_id:
            con.close()
            raise DatasetNotReady("The warehouse file does not belong to this dataset.")
        return con

    def audit(self, dataset_id: str, version: Optional[int] = None) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        if version is None:
            version = ds["current_version"]
            if version is None:
                attempts = [v for v in self.registry.list_versions(dataset_id) if v["status"] in ("failed",)]
                version = attempts[-1]["version"] if attempts else None
        if version is None:
            raise DatasetNotReady("This dataset has not been loaded yet, so there is no audit.",
                                  details={"status": ds["status"]})
        record = self.registry.get_version(dataset_id, int(version))
        if record is None:
            raise DatasetNotFound("That dataset version does not exist.", code="version_not_found")
        manifest = record.get("manifest")
        if not manifest:
            raise DatasetNotReady("No audit was recorded for this version.", details={"status": record["status"]})
        return {
            "dataset": self.public_dataset(ds),
            "version": record["version"],
            "version_status": record["status"],
            "version_error": record.get("error"),
            "published": record["status"] == "ready",
            "stage_definitions": STAGE_DEFINITIONS,
            "manifest": manifest,
        }

    def issue_samples(self, dataset_id: str, kind: Optional[str], code: Optional[str], limit: int) -> Dict[str, Any]:
        if kind is not None and kind not in ("rejected", "excluded", "warning"):
            raise InvalidRequest("kind must be one of rejected, excluded, warning.")
        con = self.open_warehouse(dataset_id)
        try:
            sql = "SELECT kind, code, record_no, line_no, raw_values FROM audit_issue_sample WHERE 1 = 1"
            params: List[Any] = []
            if kind:
                sql += " AND kind = ?"
                params.append(kind)
            if code:
                sql += " AND code = ?"
                params.append(code)
            sql += " ORDER BY kind, code, record_no LIMIT ?"
            params.append(max(1, min(int(limit), 200)))
            rows = con.execute(sql, params).fetchall()
            columns = [r[0] for r in con.execute(
                "SELECT source_name FROM meta_source_columns ORDER BY column_index").fetchall()]
        finally:
            con.close()
        return {
            "dataset_id": dataset_id,
            "columns": columns,
            "samples": [
                {"kind": r[0], "code": r[1], "record_no": int(r[2]), "line_no": int(r[3]),
                 "values": json.loads(r[4]) if r[4] else []}
                for r in rows
            ],
        }

    def delete_dataset(self, dataset_id: str) -> Dict[str, Any]:
        ds = self.registry.get_dataset(dataset_id)
        active = self.registry.active_job_for_dataset(dataset_id)
        if active:
            self.jobs.cancel(active["job_id"])
            if not self.jobs.wait(active["job_id"], timeout=20):
                raise Conflict("The dataset is still being loaded; cancel the job and try again.")
        self.registry.update_dataset(dataset_id, status="deleting")
        from src.analytics import warehouse_frames

        warehouse_frames.invalidate(dataset_id)
        removed = _remove_tree(ids.dataset_dir(dataset_id))
        if removed:
            self.registry.delete_dataset_rows(dataset_id)
        return {
            "dataset_id": dataset_id,
            "display_name": ds["display_name"],
            "deleted": True,
            "files_removed": removed,
            "message": "Dataset and all of its files were deleted." if removed else
                       "Dataset removed from the registry; some files were locked and will be removed on next start.",
        }


_service: Optional[IngestionService] = None
_service_lock = threading.Lock()


def get_ingestion_service() -> IngestionService:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                _service = IngestionService()
    return _service


def shutdown_ingestion_service() -> None:
    """Stop background jobs and drop the singleton (a fresh service is created on next use)."""
    global _service
    with _service_lock:
        if _service is not None:
            _service.shutdown()
        _service = None
