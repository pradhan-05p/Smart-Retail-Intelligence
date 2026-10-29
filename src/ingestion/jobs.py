"""
Background execution of ingestion jobs.

Jobs run on a small thread pool (``INGEST_WORKERS``, default 1) so request threads
stay responsive. Each job owns a cancellation event; cancelling also interrupts the
job's in-flight DuckDB statement. Live progress is kept in memory and persisted to
the registry (throttled) so polling clients always get a recent state.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("sri.ingestion.jobs")


@dataclass
class LiveJob:
    job_id: str
    dataset_id: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    cancel_reason: str = "Cancelled by the user."
    progress: Dict[str, Any] = field(default_factory=dict)
    connection_holder: Dict[str, Any] = field(default_factory=dict)
    future: Optional[Future] = None
    last_persist: float = 0.0
    last_stage: Optional[str] = None


class JobRunner:
    def __init__(self, max_workers: int = 1) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max(1, max_workers), thread_name_prefix="sri-ingest")
        self._lock = threading.Lock()
        self._live: Dict[str, LiveJob] = {}
        self._closed = False

    def submit(self, job_id: str, dataset_id: str, fn: Callable[[LiveJob], None]) -> LiveJob:
        live = LiveJob(job_id=job_id, dataset_id=dataset_id)
        with self._lock:
            if self._closed:
                raise RuntimeError("Job runner is shut down.")
            self._live[job_id] = live

        def runner() -> None:
            try:
                fn(live)
            except Exception:  # pragma: no cover - fn handles its own errors
                logger.exception("Unhandled error in ingestion job %s", job_id)
            finally:
                with self._lock:
                    self._live.pop(job_id, None)

        live.future = self._executor.submit(runner)
        return live

    def get(self, job_id: str) -> Optional[LiveJob]:
        with self._lock:
            return self._live.get(job_id)

    def cancel(self, job_id: str) -> bool:
        live = self.get(job_id)
        if live is None:
            return False
        live.cancel_event.set()
        con = live.connection_holder.get("connection")
        if con is not None:
            try:
                con.interrupt()
            except Exception:
                pass
        return True

    def wait(self, job_id: str, timeout: float) -> bool:
        live = self.get(job_id)
        if live is None or live.future is None:
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            if live.future.done():
                return True
            time.sleep(0.05)
        return live.future.done()

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            live_jobs = list(self._live.values())
        for live in live_jobs:
            live.cancel_reason = "Interrupted: the server was stopped or restarted."
            self.cancel(live.job_id)
        self._executor.shutdown(wait=False, cancel_futures=True)
