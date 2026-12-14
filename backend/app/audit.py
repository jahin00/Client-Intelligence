"""Append-only audit trail for AI outputs, human edits, approvals, and exports."""
from __future__ import annotations

from sqlalchemy.orm import Session

from .models import AuditEvent


def record(s: Session, project_id: str | None, actor: str, action: str, detail: dict | None = None) -> None:
    s.add(AuditEvent(project_id=project_id, actor=actor, action=action, detail=detail or {}))
