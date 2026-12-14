"""Background job runner.

A single worker thread drains an in-process queue. Each job is persisted (status, attempts,
error) so progress survives restarts and can be shown in the UI. Failures retry with
exponential backoff, and the final error message is stored for the user.

For multi-machine scale-out, replace `enqueue` with Celery/RQ publishing the same job id.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime, timezone

from sqlalchemy import select

from .db import SessionLocal
from .models import Job, JobStatus, Project

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
_q: "queue.Queue[str]" = queue.Queue()
_handlers: dict[str, callable] = {}
_worker: threading.Thread | None = None
_lock = threading.Lock()


def register(kind: str, fn) -> None:
    """fn(session, project, payload) -> dict. Raise to fail the job."""
    _handlers[kind] = fn


def enqueue(s, project_id: str, kind: str, payload: dict | None = None) -> Job:
    job = Job(project_id=project_id, kind=kind, status=JobStatus.queued)
    s.add(job)
    s.commit()
    _q.put(job.id)
    _ensure_worker()
    return job


def _ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_loop, name="cip-worker", daemon=True)
            _worker.start()


def _loop() -> None:
    while True:
        job_id = _q.get()
        try:
            _run(job_id)
        except Exception:  # pragma: no cover - last-resort guard so the worker never dies
            log.exception("worker crashed on job %s", job_id)
        finally:
            _q.task_done()


def _run(job_id: str) -> None:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        with SessionLocal() as s:
            job = s.get(Job, job_id)
            if job is None:
                return
            job.status = JobStatus.running
            job.attempts = attempt
            s.commit()
            project = s.scalar(select(Project).where(Project.id == job.project_id))
            handler = _handlers.get(job.kind)
            try:
                if handler is None or project is None:
                    raise RuntimeError(f"No handler or project for job kind '{job.kind}'")
                result = handler(s, project, {})
                job.status = JobStatus.succeeded
                job.result = result or {}
                job.error = None
                job.finished_at = datetime.now(timezone.utc)
                s.commit()
                return
            except Exception as exc:  # noqa: BLE001 - we record and retry any failure
                s.rollback()
                job = s.get(Job, job_id)
                job.error = f"{type(exc).__name__}: {exc}"
                if attempt == MAX_ATTEMPTS:
                    job.status = JobStatus.failed
                    job.finished_at = datetime.now(timezone.utc)
                    s.commit()
                    return
                s.commit()
        time.sleep(2 ** attempt * 0.1)  # short backoff; tune upward for network-bound jobs
