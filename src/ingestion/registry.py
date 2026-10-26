"""
Persistent, transactional dataset registry backed by SQLite.

Why SQLite: atomic multi-row updates (publishing a version flips several rows at
once), crash safety via WAL, and safe concurrent access from the request threads
and the background ingestion worker. The previous JSON registry could lose all
entries on a partial write; this one cannot.
"""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from src.config import settings
from src.ingestion.errors import DatasetNotFound, JobNotFound
from src.ingestion.ids import validate_dataset_id

MIGRATIONS_SUBDIR = "registry"


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _json_load(text: Optional[str]) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


class Registry:
    def __init__(self, db_path: Optional[Path] = None, migrations_dir: Optional[Path] = None) -> None:
        self.db_path = Path(db_path or settings.REGISTRY_DB_PATH)
        self.migrations_dir = Path(migrations_dir or (settings.MIGRATIONS_DIR / MIGRATIONS_SUBDIR))
        self._write_lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    # ── connection handling ─────────────────────────────────────────────────

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=30, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 30000")
        return con

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        con = self._connect()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Serialized write transaction (BEGIN IMMEDIATE ... COMMIT / ROLLBACK)."""
        with self._write_lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                yield con
                con.execute("COMMIT")
            except BaseException:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                con.close()

    def _migrate(self) -> None:
        with self._write_lock:
            con = self._connect()
            try:
                con.execute("PRAGMA journal_mode = WAL")
                con.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
                )
                applied = {row[0] for row in con.execute("SELECT version FROM schema_migrations")}
                for path in sorted(self.migrations_dir.glob("*.sql")):
                    version = int(path.name.split("_", 1)[0])
                    if version in applied:
                        continue
                    sql = path.read_text(encoding="utf-8")
                    con.execute("BEGIN IMMEDIATE")
                    try:
                        for statement in _split_sql(sql):
                            con.execute(statement)
                        con.execute(
                            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                            (version, path.name, utcnow()),
                        )
                        con.execute("COMMIT")
                    except BaseException:
                        con.execute("ROLLBACK")
                        raise
            finally:
                con.close()

    # ── datasets ────────────────────────────────────────────────────────────

    def create_dataset(self, record: Dict[str, Any], *, max_datasets: Optional[int] = None) -> Dict[str, Any]:
        now = utcnow()
        with self._tx() as con:
            if max_datasets is not None:
                count = con.execute("SELECT count(*) FROM datasets WHERE status <> 'deleting'").fetchone()[0]
                if count >= max_datasets:
                    from src.ingestion.errors import DatasetLimitReached

                    raise DatasetLimitReached(
                        f"The dataset limit ({max_datasets}) has been reached. Delete a dataset before uploading another.",
                    )
            con.execute(
                """
                INSERT INTO datasets (dataset_id, display_name, original_filename, source_kind, status,
                                      created_at, updated_at, source_file, source_size_bytes, source_sha256,
                                      inspection_json)
                VALUES (:dataset_id, :display_name, :original_filename, :source_kind, 'uploaded',
                        :now, :now, :source_file, :source_size_bytes, :source_sha256, :inspection_json)
                """,
                {**record, "now": now, "inspection_json": json.dumps(record.get("inspection"))},
            )
        return self.get_dataset(record["dataset_id"])

    def count_datasets(self) -> int:
        with self._read() as con:
            return int(con.execute("SELECT count(*) FROM datasets WHERE status <> 'deleting'").fetchone()[0])

    def get_dataset(self, dataset_id: str, *, include_deleting: bool = False) -> Dict[str, Any]:
        validate_dataset_id(dataset_id)
        with self._read() as con:
            row = con.execute("SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,)).fetchone()
        if row is None or (row["status"] == "deleting" and not include_deleting):
            raise DatasetNotFound(f"Dataset '{dataset_id}' was not found.")
        return self._dataset_dict(row)

    def list_datasets(self) -> List[Dict[str, Any]]:
        with self._read() as con:
            rows = con.execute(
                "SELECT * FROM datasets WHERE status <> 'deleting' ORDER BY created_at DESC, dataset_id"
            ).fetchall()
        return [self._dataset_dict(r) for r in rows]

    def list_all_dataset_ids(self) -> List[str]:
        with self._read() as con:
            return [r[0] for r in con.execute("SELECT dataset_id FROM datasets")]

    def update_dataset(self, dataset_id: str, **fields: Any) -> None:
        allowed = {"display_name", "status", "inspection_json", "current_version", "last_error"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"Cannot update dataset fields: {sorted(bad)}")
        if "inspection_json" in fields and not isinstance(fields["inspection_json"], (str, type(None))):
            fields["inspection_json"] = json.dumps(fields["inspection_json"])
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._tx() as con:
            cur = con.execute(
                f"UPDATE datasets SET {assignments}, updated_at = :now WHERE dataset_id = :dataset_id",
                {**fields, "now": utcnow(), "dataset_id": dataset_id},
            )
            if cur.rowcount == 0:
                raise DatasetNotFound(f"Dataset '{dataset_id}' was not found.")

    def delete_dataset_rows(self, dataset_id: str) -> None:
        with self._tx() as con:
            con.execute("DELETE FROM jobs WHERE dataset_id = ?", (dataset_id,))
            con.execute("DELETE FROM dataset_versions WHERE dataset_id = ?", (dataset_id,))
            con.execute("DELETE FROM datasets WHERE dataset_id = ?", (dataset_id,))

    def _dataset_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        data["inspection"] = _json_load(data.pop("inspection_json", None))
        return data

    # ── versions ────────────────────────────────────────────────────────────

    def create_version(self, dataset_id: str, config: Dict[str, Any], config_sha256: str) -> int:
        with self._tx() as con:
            row = con.execute(
                "SELECT status FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
            if row is None or row["status"] == "deleting":
                raise DatasetNotFound(f"Dataset '{dataset_id}' was not found.")
            if row["status"] == "processing":
                from src.ingestion.errors import Conflict

                raise Conflict("This dataset is already being loaded. Wait for the current job or cancel it.")
            version = con.execute(
                "SELECT coalesce(max(version), 0) + 1 FROM dataset_versions WHERE dataset_id = ?",
                (dataset_id,),
            ).fetchone()[0]
            con.execute(
                """
                INSERT INTO dataset_versions (dataset_id, version, status, created_at, config_json, config_sha256)
                VALUES (?, ?, 'building', ?, ?, ?)
                """,
                (dataset_id, version, utcnow(), json.dumps(config), config_sha256),
            )
            con.execute(
                "UPDATE datasets SET status = 'processing', last_error = NULL, updated_at = ? WHERE dataset_id = ?",
                (utcnow(), dataset_id),
            )
        return int(version)

    def get_version(self, dataset_id: str, version: int) -> Optional[Dict[str, Any]]:
        with self._read() as con:
            row = con.execute(
                "SELECT * FROM dataset_versions WHERE dataset_id = ? AND version = ?", (dataset_id, version)
            ).fetchone()
        return self._version_dict(row) if row else None

    def list_versions(self, dataset_id: str) -> List[Dict[str, Any]]:
        with self._read() as con:
            rows = con.execute(
                "SELECT * FROM dataset_versions WHERE dataset_id = ? ORDER BY version", (dataset_id,)
            ).fetchall()
        return [self._version_dict(r, include_manifest=False) for r in rows]

    def publish_version(self, dataset_id: str, version: int, *, warehouse_file: str,
                        manifest: Dict[str, Any]) -> Optional[int]:
        """Atomically make `version` the current one. Returns the previously current version."""
        counts = manifest.get("counts", {})
        profile = (manifest.get("profiles") or {}).get("warehouse") or {}
        with self._tx() as con:
            row = con.execute(
                "SELECT current_version, status FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
            if row is None or row["status"] == "deleting":
                raise DatasetNotFound(f"Dataset '{dataset_id}' was not found.")
            previous = row["current_version"]
            con.execute(
                """
                UPDATE dataset_versions
                   SET status = 'ready', finished_at = ?, warehouse_file = ?, manifest_json = ?,
                       rows_read = ?, rows_rejected = ?, rows_excluded = ?, rows_loaded = ?,
                       date_min = ?, date_max = ?, error = NULL
                 WHERE dataset_id = ? AND version = ? AND status = 'building'
                """,
                (
                    utcnow(), warehouse_file, json.dumps(manifest),
                    counts.get("records_read"), counts.get("rows_rejected"), counts.get("rows_excluded"),
                    counts.get("rows_loaded"), profile.get("date_min"), profile.get("date_max"),
                    dataset_id, version,
                ),
            )
            if previous is not None and previous != version:
                con.execute(
                    "UPDATE dataset_versions SET status = 'superseded' WHERE dataset_id = ? AND version = ?",
                    (dataset_id, previous),
                )
            con.execute(
                """
                UPDATE datasets SET current_version = ?, status = 'ready', last_error = NULL, updated_at = ?
                 WHERE dataset_id = ?
                """,
                (version, utcnow(), dataset_id),
            )
        return previous

    def fail_version(self, dataset_id: str, version: int, error: str, *, cancelled: bool = False,
                     manifest: Optional[Dict[str, Any]] = None) -> None:
        counts = (manifest or {}).get("counts", {})
        with self._tx() as con:
            con.execute(
                """
                UPDATE dataset_versions SET status = ?, finished_at = ?, error = ?, manifest_json = ?,
                       rows_read = ?, rows_rejected = ?, rows_excluded = ?, rows_loaded = ?
                 WHERE dataset_id = ? AND version = ? AND status = 'building'
                """,
                ("cancelled" if cancelled else "failed", utcnow(), error,
                 json.dumps(manifest) if manifest else None,
                 counts.get("records_read"), counts.get("rows_rejected"), counts.get("rows_excluded"),
                 counts.get("rows_loaded"), dataset_id, version),
            )
            row = con.execute(
                "SELECT current_version, status FROM datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
            if row is not None and row["status"] != "deleting":
                new_status = "ready" if row["current_version"] is not None else ("uploaded" if cancelled else "failed")
                con.execute(
                    "UPDATE datasets SET status = ?, last_error = ?, updated_at = ? WHERE dataset_id = ?",
                    (new_status, None if cancelled else error, utcnow(), dataset_id),
                )

    def _version_dict(self, row: sqlite3.Row, include_manifest: bool = True) -> Dict[str, Any]:
        data = dict(row)
        data["config"] = _json_load(data.pop("config_json", None))
        manifest = data.pop("manifest_json", None)
        if include_manifest:
            data["manifest"] = _json_load(manifest)
        return data

    # ── jobs ────────────────────────────────────────────────────────────────

    def create_job(self, job_id: str, dataset_id: str, version: int, kind: str = "ingest") -> Dict[str, Any]:
        with self._tx() as con:
            con.execute(
                """
                INSERT INTO jobs (job_id, dataset_id, version, kind, status, stage, created_at)
                VALUES (?, ?, ?, ?, 'queued', 'queued', ?)
                """,
                (job_id, dataset_id, version, kind, utcnow()),
            )
        return self.get_job(job_id)

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "stage", "progress_json", "started_at", "finished_at", "error"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"Cannot update job fields: {sorted(bad)}")
        if "progress_json" in fields and not isinstance(fields["progress_json"], (str, type(None))):
            fields["progress_json"] = json.dumps(fields["progress_json"])
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        with self._tx() as con:
            con.execute(f"UPDATE jobs SET {assignments} WHERE job_id = :job_id", {**fields, "job_id": job_id})

    def get_job(self, job_id: str) -> Dict[str, Any]:
        with self._read() as con:
            row = con.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFound("Job not found.")
        data = dict(row)
        data["progress"] = _json_load(data.pop("progress_json", None)) or {}
        return data

    def active_job_for_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as con:
            row = con.execute(
                "SELECT job_id FROM jobs WHERE dataset_id = ? AND status IN ('queued', 'running') "
                "ORDER BY created_at DESC LIMIT 1",
                (dataset_id,),
            ).fetchone()
        return self.get_job(row["job_id"]) if row else None

    def latest_job_for_dataset(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as con:
            row = con.execute(
                "SELECT job_id FROM jobs WHERE dataset_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (dataset_id,),
            ).fetchone()
        return self.get_job(row["job_id"]) if row else None

    # ── crash recovery ──────────────────────────────────────────────────────

    def recover_interrupted(self) -> Dict[str, int]:
        """Mark work interrupted by a restart as failed; keeps previously published versions usable."""
        message = "Interrupted: the server stopped while this load was running."
        with self._tx() as con:
            jobs = con.execute(
                "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? WHERE status IN ('queued', 'running')",
                (message, utcnow()),
            ).rowcount
            versions = con.execute(
                "UPDATE dataset_versions SET status = 'failed', error = ?, finished_at = ? WHERE status = 'building'",
                (message, utcnow()),
            ).rowcount
            con.execute(
                "UPDATE datasets SET status = CASE WHEN current_version IS NULL THEN 'failed' ELSE 'ready' END, "
                "last_error = ?, updated_at = ? WHERE status = 'processing'",
                (message, utcnow()),
            )
        return {"jobs": jobs, "versions": versions}

    def datasets_marked_deleting(self) -> List[str]:
        with self._read() as con:
            return [r[0] for r in con.execute("SELECT dataset_id FROM datasets WHERE status = 'deleting'")]


def _split_sql(sql: str) -> List[str]:
    """Split a migration file into statements (no semicolons inside our DDL literals)."""
    lines = [ln for ln in sql.splitlines() if not ln.strip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]
