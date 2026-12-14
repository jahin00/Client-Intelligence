"""Scheduled re-audits. Re-fetches each project's public website on its schedule, re-runs analysis, and
creates a notification when scores drop. Runs in-process; each run is recorded as an analyze job."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from . import ingestion, pipeline
from .audit import record
from .db import SessionLocal
from .models import Job, JobStatus, Notification, Project, Source

log = logging.getLogger(__name__)
DROP_THRESHOLD = 10
ALERT_BELOW = 70


def _previous_scores(s, project_id: str) -> dict[str, int]:
    job = s.scalar(
        select(Job).where(Job.project_id == project_id, Job.kind == "analyze", Job.status == JobStatus.succeeded)
        .order_by(Job.finished_at.desc()).limit(1)
    )
    if not job:
        return {}
    return {a["dimension"]: a["score"] for a in job.result.get("audit", [])}


def compare(previous: dict[str, int], current: list[dict]) -> list[str]:
    alerts = []
    for a in current:
        dim, score = a["dimension"], a["score"]
        if dim in previous:
            drop = previous[dim] - score
            if drop >= DROP_THRESHOLD:
                alerts.append(f"{dim} fell {drop} points ({previous[dim]} → {score})")
        if score < ALERT_BELOW and (dim not in previous or previous[dim] >= ALERT_BELOW):
            alerts.append(f"{dim} is now below {ALERT_BELOW} ({score})")
    return alerts


def reaudit_project(s, project: Project, now: datetime) -> list[str]:
    html, fetch_meta = ingestion.fetch_url(project.website_url)
    ex = ingestion.extract_html(html)
    previous = _previous_scores(s, project.id)

    src = s.scalar(select(Source).where(Source.project_id == project.id, Source.kind == "url"))
    if src is None:
        src = Source(project_id=project.id, kind="url", name=fetch_meta["final_url"], content_type="text/html")
        s.add(src)
    src.sha256 = ingestion.sha256_bytes(html.encode())
    src.extracted_text = ex.text
    src.meta = {**ex.meta, **fetch_meta}
    src.retrieved_at = now
    s.flush()

    result = pipeline.run_analysis(s, project)
    job = Job(project_id=project.id, kind="analyze", status=JobStatus.succeeded, attempts=1,
              result=result, finished_at=now)
    s.add(job)
    project.last_audit_at = now
    alerts = compare(previous, result["audit"]) if previous else []
    record(s, project.id, "system:scheduler", "reaudit.completed", {"alerts": alerts})
    return alerts


def run_due_reaudits(now: datetime | None = None, force: bool = False) -> list[str]:
    """Run every due re-audit once. Returns ids of projects audited. `force` ignores the schedule."""
    now = now or datetime.now(timezone.utc)
    audited: list[str] = []
    with SessionLocal() as s:
        projects = s.scalars(select(Project).where(
            Project.archived.is_(False), Project.reaudit_days > 0, Project.website_url.is_not(None))).all()
        for p in projects:
            due = force or p.last_audit_at is None or now - _aware(p.last_audit_at) >= timedelta(days=p.reaudit_days)
            if not due:
                continue
            try:
                alerts = reaudit_project(s, p, now)
                for alert in alerts:
                    s.add(Notification(project_id=p.id, title=f"Re-audit: {p.name}", body=alert))
                audited.append(p.id)
                s.commit()
            except Exception as exc:  # one site failing must not stop the others
                s.rollback()
                log.warning("re-audit failed for %s: %s", p.id, exc)
                s.add(Notification(project_id=p.id, title=f"Re-audit failed: {p.name}", body=str(exc)[:500]))
                s.commit()
    return audited


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def start_loop(interval_seconds: int) -> None:
    def loop():
        while True:
            try:
                run_due_reaudits()
            except Exception:  # pragma: no cover
                log.exception("scheduler pass failed")
            threading.Event().wait(interval_seconds)

    threading.Thread(target=loop, name="cip-scheduler", daemon=True).start()
