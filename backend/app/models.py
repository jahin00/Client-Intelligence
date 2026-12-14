"""Persistence model.

Design: structured tables for the entities that are queried and governed
(projects, sources, jobs, audit events, rate cards, versioned outputs) and a
typed `Artifact` table for AI-generated results (findings, problems, gaps,
research, solutions, features, estimates, proposals). Each artifact stores its
JSON payload, a confidence score, and the source ids that back it, so every
claim can be traced.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ProjectStatus(str, enum.Enum):
    draft = "draft"
    analyzing = "analyzing"
    needs_review = "needs_review"
    approved = "approved"
    sent = "sent"
    won = "won"
    lost = "lost"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class ArtifactKind(str, enum.Enum):
    finding = "finding"
    research = "research"
    problem = "problem"
    gap = "gap"
    solution = "solution"
    feature = "feature"
    estimate = "estimate"
    proposal = "proposal"


class ArtifactStatus(str, enum.Enum):
    draft = "draft"
    approved = "approved"
    rejected = "rejected"


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    client_name: Mapped[str] = mapped_column(String(200))
    industry: Mapped[str] = mapped_column(String(120), default="")
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    brief: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[ProjectStatus] = mapped_column(Enum(ProjectStatus), default=ProjectStatus.draft)
    # Client-to-proposal lifecycle stage (see app/lifecycle.py). A plain string,
    # not an Enum: SQLite stores Enum as VARCHAR + CHECK, so adding enum values
    # would reject new stages in databases created by older versions. The
    # server_default lets db._add_missing_columns upgrade old databases in place;
    # legacy rows are then backfilled from `status` (timestamps stay NULL, so
    # analytics can report honest coverage instead of inventing dates).
    lifecycle_stage: Mapped[str] = mapped_column(String(32), default="lead", server_default="lead", index=True)
    stage_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # first send
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    archived: Mapped[bool] = mapped_column(default=False)
    # Synthetic demo deal (seeded sample data). The UI banners it as
    # synthetic and analytics reports how many demo deals are in the
    # universe, so seeded numbers are never quoted as real results.
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    brand: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    reaudit_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_audit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Legacy plaintext share token. No longer issued or read: share links live
    # in ShareLink as hashes bound to one approved version. Column kept so old
    # databases upgrade in place; init_db migrates any live token to a hash.
    share_token: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    # The exact version the client was sent. A later edit is a new draft
    # version; it never changes what was sent.
    sent_proposal_artifact_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sent_proposal_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sent_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    share_links: Mapped[list["ShareLink"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    sources: Mapped[list["Source"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    artifacts: Mapped[list["Artifact"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Source(Base):
    """An uploaded file or a URL. Stores extracted text, a content hash, and metadata."""

    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # file | url | text
    name: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(120), default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    storage_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship(back_populates="sources")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(64))  # ingest | analyze | research | solve | estimate | propose
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Artifact(Base):
    """A versioned AI or human output. Every version is kept; only one is current per (project, kind, key)."""

    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("project_id", "kind", "key", "version", name="uq_artifact_version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[ArtifactKind] = mapped_column(Enum(ArtifactKind), index=True)
    key: Mapped[str] = mapped_column(String(120), default="main")
    version: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[ArtifactStatus] = mapped_column(Enum(ArtifactStatus), default=ArtifactStatus.draft)
    created_by: Mapped[str] = mapped_column(String(32), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # SHA-256 of the canonical payload at save time, and the hash the
    # approval was granted on. Export/portal refuse if they diverge.
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    project: Mapped[Project] = relationship(back_populates="artifacts")


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    actor: Mapped[str] = mapped_column(String(120))  # "system:<component>" or "user:<role>"
    action: Mapped[str] = mapped_column(String(120))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class RateCard(Base):
    """Hourly rates per role, configured by the admin."""

    __tablename__ = "rate_cards"

    role: Mapped[str] = mapped_column(String(64), primary_key=True)
    hourly_rate: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class AppSetting(Base):
    """Local application settings (for example, the Figma token or the proposal template)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class LifecycleEvent(Base):
    """One client-to-proposal lifecycle transition. Append-only; the current
    stage lives on Project.lifecycle_stage, this table is the history."""

    __tablename__ = "lifecycle_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    from_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_stage: Mapped[str] = mapped_column(String(32), index=True)
    actor: Mapped[str] = mapped_column(String(120))  # "user:<role>" or "system:<component>"
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ApprovalEvent(Base):
    """One internal review decision on one artifact version.

    Artifact.approved_by/approved_at only ever showed the latest approval and
    were overwritten on re-approval; this table keeps every decision
    (approved / rejected), who made it, and on which version.
    """

    __tablename__ = "approval_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    artifact_id: Mapped[str] = mapped_column(String(32), index=True)
    artifact_kind: Mapped[str] = mapped_column(String(32))
    artifact_version: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(32))  # approved | rejected
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor: Mapped[str] = mapped_column(String(120))
    note: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ShareLink(Base):
    """One client-portal link: hashed token, bound to one immutable approved
    proposal version, expiring and revocable. The plaintext token is shown
    once at creation and never stored."""

    __tablename__ = "share_links"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    artifact_id: Mapped[str] = mapped_column(String(32), index=True)
    artifact_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    project: Mapped[Project] = relationship(back_populates="share_links")
