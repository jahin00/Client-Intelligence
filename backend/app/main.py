"""HTTP API.

Security state (see docs/SECURITY_STATE.md for the full, honest picture):
there is no sign-in and no per-user identity. `current_role()` always returns
"admin" because this is a single-user local app; `require(...)` does enforce
role membership server-side, but with identity fixed at admin that only
matters once real authentication exists. The one real access control today is
the per-project share token for the read-only client portal, plus an optional
shared API key (CIP_API_KEY) for headless/networked use. Do not expose this
API to a network without reading docs/SECURITY_STATE.md.
"""
from __future__ import annotations

import io
import httpx
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import analytics, governance, ingestion, jobs, lifecycle, pipeline, scopeiq_import
from .audit import record
from .config import settings
from .db import get_session, init_db, SessionLocal
from .models import (ApprovalEvent, Artifact, ArtifactKind, ArtifactStatus, AuditEvent, Job,
                     LifecycleEvent, Project, ProjectStatus, RateCard, ShareLink, Source)
from .pipeline import GateError
from . import planning

@asynccontextmanager
async def lifespan(_app: FastAPI):
    _startup()
    yield


app = FastAPI(title="Client Intelligence & Proposal Platform", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DEFAULT_RATE_CARD = planning.DEFAULT_RATES


def _startup() -> None:
    init_db()
    with SessionLocal() as s:
        if s.scalar(select(RateCard).limit(1)) is None:
            for role, rate in DEFAULT_RATE_CARD.items():
                s.add(RateCard(role=role, hourly_rate=rate, currency="USD"))
            s.commit()
    if os.environ.get("CIP_SEED_DEMO", "1") != "0":
        try:
            from . import demo
            with SessionLocal() as s:
                demo.seed_demo_project(s)
        except Exception:  # a demo must never stop the app from starting
            import logging
            logging.getLogger(__name__).exception("Demo project seeding failed")
    jobs.register("analyze", lambda s, p, _: pipeline.run_analysis(s, p))
    jobs.register("design", lambda s, p, _: pipeline.run_design(s, p, _rate_map(s)))
    jobs.register("propose", lambda s, p, _: _propose_result(s, p))
    jobs.register("web_research", lambda s, p, _: pipeline.run_web_research(s, p))
    from . import scheduler
    scheduler.start_loop(int(os.environ.get("CIP_REAUDIT_INTERVAL", "3600")))


def _propose_result(s: Session, p: Project) -> dict:
    art = pipeline.run_proposal(s, p)
    s.commit()
    return {"proposal_artifact_id": art.id, "version": art.version}


def _rate_map(s: Session) -> dict[str, float]:
    return {r.role: r.hourly_rate for r in s.scalars(select(RateCard)).all()}


def current_role() -> str:
    """Single local user: the app runs on the owner's machine, so there is no sign-in.

    This always returns "admin". It is NOT authentication: anyone who can reach
    the API is admin. See docs/SECURITY_STATE.md.
    """
    return "admin"


def require(*roles: str):
    """Server-side role check, plus an optional shared API key.

    Role membership is enforced (403 when the current role is not listed),
    but identity is not authenticated (see current_role), so today this is
    plumbing for future auth, not a security boundary by itself.

    If CIP_API_KEY is set, every route using this dependency additionally
    requires a matching X-API-Key header (401 otherwise). The client portal
    and /healthz do not use this dependency: the portal's per-project share
    token is its credential. Note the bundled web UI does not send an API
    key, so enabling CIP_API_KEY is for headless/API use until the UI gains
    a key field; the desktop app on 127.0.0.1 does not need it.
    """
    import secrets as _secrets

    def dep(role: str = Depends(current_role),
            x_api_key: str | None = Header(default=None)) -> str:
        expected = os.environ.get("CIP_API_KEY", "")
        if expected and not _secrets.compare_digest(x_api_key or "", expected):
            raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header.")
        if roles and role not in roles:
            raise HTTPException(status_code=403, detail=f"Role '{role}' cannot do this.")
        return role
    return dep


def actor_for(role: str) -> str:
    return f"user:{role}"


# ---- schemas ----------------------------------------------------------------------

class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    client_name: str = Field(min_length=2, max_length=200)
    industry: str = ""
    website_url: str | None = None
    brief: str = ""


class UrlSourceIn(BaseModel):
    url: str = Field(min_length=4, max_length=500)


class RateIn(BaseModel):
    rates: dict[str, float]


class ApproveIn(BaseModel):
    note: str = ""
    acknowledge_unverified: bool = False
    valid_until: str | None = None  # ISO datetime; sets proposal expiry""


class TransitionIn(BaseModel):
    to_stage: str = Field(min_length=2, max_length=32)
    note: str = Field(default="", max_length=500)  # reason; required for lost
    valid_until: str | None = None  # ISO datetime; sets proposal expiry


class ShareLinkIn(BaseModel):
    expires_in_days: int = Field(default=governance.DEFAULT_SHARE_LINK_DAYS, ge=1, le=365)


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _parse_dt(value: str | None):
    if not value:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="valid_until must be an ISO datetime.")


def _share_link_active(p: Project) -> bool:
    return any(link.revoked_at is None and not governance.is_expired(link.expires_at)
               for link in (p.share_links or []))


def _record_sent(p: Project, proposal: Artifact) -> None:
    """Bind the send to the exact approved version the client receives."""
    from datetime import datetime, timedelta, timezone

    p.sent_proposal_artifact_id = proposal.id
    p.sent_proposal_version = proposal.version
    p.sent_content_hash = proposal.approved_content_hash or governance.canonical_payload_hash(proposal.payload)
    if p.valid_until is None and governance.DEFAULT_VALID_DAYS:
        p.valid_until = datetime.now(timezone.utc) + timedelta(days=governance.DEFAULT_VALID_DAYS)


def project_out(p: Project) -> dict:
    stage = p.lifecycle_stage or "lead"
    return {
        "id": p.id, "name": p.name, "client_name": p.client_name, "industry": p.industry,
        "website_url": p.website_url, "status": p.status.value, "tokens_used": p.tokens_used,
        "token_budget": settings.token_budget_per_project,
        "created_at": p.created_at.isoformat(), "updated_at": p.updated_at.isoformat(),
        "brand": p.brand or {}, "reaudit_days": p.reaudit_days,
        "last_audit_at": p.last_audit_at.isoformat() if p.last_audit_at else None,
        # Plaintext share tokens are never stored or returned; shown once at
        # creation. share_link_active says whether a live link exists.
        "share_token": None,
        "share_link_active": _share_link_active(p),
        "is_demo": bool(p.is_demo),
        "valid_until": _iso(p.valid_until),
        "lost_at": _iso(p.lost_at), "lost_reason": p.lost_reason or "",
        "sent_proposal_artifact_id": p.sent_proposal_artifact_id,
        "sent_proposal_version": p.sent_proposal_version,
        "sent_content_hash": p.sent_content_hash,
        # Client-to-proposal lifecycle (additive; older UI ignores these).
        "lifecycle_stage": stage,
        "allowed_transitions": lifecycle.allowed_transitions(stage),
        "stage_changed_at": _iso(p.stage_changed_at),
        "sent_at": _iso(p.sent_at), "last_sent_at": _iso(p.last_sent_at),
        "first_viewed_at": _iso(p.first_viewed_at), "last_viewed_at": _iso(p.last_viewed_at),
        "view_count": p.view_count or 0,
        "accepted_at": _iso(p.accepted_at), "rejected_at": _iso(p.rejected_at),
        "revision_count": p.revision_count or 0,
    }


def artifact_out(a: Artifact) -> dict:
    return {
        "id": a.id, "kind": a.kind.value, "key": a.key, "version": a.version, "payload": a.payload,
        "confidence": a.confidence, "source_ids": a.source_ids, "status": a.status.value,
        "created_by": a.created_by, "approved_by": a.approved_by,
        "content_hash": a.content_hash,
        "approved_content_hash": a.approved_content_hash,
        "generator": governance.generator_of(a) if a.kind == ArtifactKind.proposal else None,
        "approved_at": _iso(a.approved_at),
        "created_at": a.created_at.isoformat(),
    }


def _get_project(s: Session, project_id: str) -> Project:
    p = s.get(Project, project_id)
    if p is None or p.archived:
        raise HTTPException(status_code=404, detail="Project not found.")
    return p


def _check_budget(p: Project) -> None:
    if p.tokens_used >= settings.token_budget_per_project:
        raise HTTPException(status_code=429, detail="Project AI budget reached. An admin must raise the cap.")


# ---- health -----------------------------------------------------------------------

@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "llm_provider": settings.llm_provider, "research_mode": settings.research_mode}


# ---- projects ---------------------------------------------------------------------

@app.post("/api/projects", status_code=201)
def create_project(body: ProjectIn, role: str = Depends(require("admin", "consultant")),
                   s: Session = Depends(get_session)) -> dict:
    p = Project(name=body.name, client_name=body.client_name, industry=body.industry,
                website_url=body.website_url, brief=body.brief)
    s.add(p)
    s.flush()
    s.add(LifecycleEvent(project_id=p.id, from_stage=None, to_stage="lead",
                         actor=actor_for(role), note="Project created"))
    record(s, p.id, actor_for(role), "project.created", {"name": p.name})
    s.commit()
    return project_out(p)


@app.get("/api/projects")
def list_projects(role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> list[dict]:
    rows = s.scalars(select(Project).where(Project.archived.is_(False)).order_by(Project.updated_at.desc())).all()
    return [project_out(p) for p in rows]


@app.get("/api/projects/{project_id}")
def get_project(project_id: str, role: str = Depends(require("admin", "consultant")),
                s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    return project_out(p)


@app.post("/api/projects/{project_id}/archive")
def archive_project(project_id: str, role: str = Depends(require("admin")), s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    p.archived = True
    record(s, p.id, actor_for(role), "project.archived")
    s.commit()
    return {"archived": True}


# ---- sources ----------------------------------------------------------------------

@app.post("/api/projects/{project_id}/sources/files", status_code=201)
async def upload_file(project_id: str, file: UploadFile = File(...),
                      role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    try:
        extracted = ingestion.extract_file(file.filename or "upload", data)
    except ingestion.IngestionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:  # corrupt or unparseable documents never crash the server
        raise HTTPException(status_code=422, detail="File could not be parsed.")
    digest = ingestion.sha256_bytes(data)
    dup = s.scalar(select(Source).where(Source.project_id == p.id, Source.sha256 == digest))
    if dup:
        raise HTTPException(status_code=409, detail=f"Duplicate of existing source '{dup.name}'.")
    src = Source(project_id=p.id, kind="file", name=file.filename or "upload", content_type=file.content_type or "",
                 sha256=digest, size_bytes=len(data), extracted_text=extracted.text, meta=extracted.meta)
    s.add(src)
    record(s, p.id, actor_for(role), "source.added", {"name": src.name, "sha256": digest})
    s.commit()
    return {"id": src.id, "name": src.name, "meta": src.meta, "chars": len(src.extracted_text)}


@app.post("/api/projects/{project_id}/sources/url", status_code=201)
def add_url(project_id: str, body: UrlSourceIn, role: str = Depends(require("admin", "consultant")),
            s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    try:
        html, fetch_meta = ingestion.fetch_url(body.url)
    except ingestion.IngestionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception as exc:  # network failures are reported to the user, not swallowed
        raise HTTPException(status_code=502, detail=f"Could not fetch URL: {exc}")
    ex = ingestion.extract_html(html)
    meta = {**ex.meta, **fetch_meta}
    src = Source(project_id=p.id, kind="url", name=fetch_meta["final_url"], content_type="text/html",
                 sha256=ingestion.sha256_bytes(html.encode()), size_bytes=len(html),
                 extracted_text=ex.text, meta=meta,
                 storage_path=None)
    s.add(src)
    record(s, p.id, actor_for(role), "source.url_added", {"url": fetch_meta["final_url"]})
    s.commit()
    return {"id": src.id, "name": src.name, "meta": meta}


@app.get("/api/projects/{project_id}/sources")
def list_sources(project_id: str, role: str = Depends(require("admin", "consultant")),
                 s: Session = Depends(get_session)) -> list[dict]:
    _get_project(s, project_id)
    rows = s.scalars(select(Source).where(Source.project_id == project_id)).all()
    return [{"id": r.id, "kind": r.kind, "name": r.name, "sha256": r.sha256, "meta": r.meta,
             "retrieved_at": r.retrieved_at.isoformat()} for r in rows]


@app.delete("/api/projects/{project_id}/sources/{source_id}")
def delete_source(project_id: str, source_id: str, role: str = Depends(require("admin", "consultant")),
                  s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    src = s.scalar(select(Source).where(Source.id == source_id, Source.project_id == p.id))
    if not src:
        raise HTTPException(status_code=404, detail="Source not found in this project.")
    name = src.name
    s.delete(src)
    record(s, p.id, actor_for(role), "source.deleted", {"name": name})
    s.commit()
    return {"deleted": True, "name": name}


# ---- jobs -------------------------------------------------------------------------

@app.post("/api/projects/{project_id}/jobs/{kind}", status_code=202)
def start_job(project_id: str, kind: str, role: str = Depends(require("admin", "consultant")),
              s: Session = Depends(get_session)) -> dict:
    if kind not in {"analyze", "design", "propose", "web_research"}:
        raise HTTPException(status_code=400, detail="Unknown job kind.")
    p = _get_project(s, project_id)
    _check_budget(p)
    job = jobs.enqueue(s, p.id, kind)
    record(s, p.id, actor_for(role), f"job.{kind}.queued", {"job_id": job.id})
    s.commit()
    return {"job_id": job.id, "status": job.status.value}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> dict:
    job = s.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"id": job.id, "kind": job.kind, "status": job.status.value, "attempts": job.attempts,
            "error": job.error, "result": job.result}


# ---- artifacts & review -----------------------------------------------------------

@app.get("/api/projects/{project_id}/artifacts")
def list_artifacts(project_id: str, kind: str | None = None, role: str = Depends(require("admin", "consultant")),
                   s: Session = Depends(get_session)) -> list[dict]:
    _get_project(s, project_id)
    if kind:
        try:
            k = ArtifactKind(kind)
        except ValueError:
            raise HTTPException(status_code=400, detail="Unknown artifact kind.")
        rows = pipeline.latest_all(s, project_id, k)
    else:
        rows = [a for k in ArtifactKind for a in pipeline.latest_all(s, project_id, k)]
    return [artifact_out(a) for a in rows]


@app.patch("/api/artifacts/{artifact_id}")
def edit_artifact(artifact_id: str, payload: dict, role: str = Depends(require("admin", "consultant")),
                  s: Session = Depends(get_session)) -> dict:
    """Human edit creates a new version, so the AI original stays in the audit trail."""
    a = s.get(Artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    new = pipeline.save_artifact(s, a.project, a.kind, payload, key=a.key, confidence=a.confidence,
                                 source_ids=a.source_ids, actor=actor_for(role))
    record(s, a.project_id, actor_for(role), "artifact.edited",
           {"from_version": a.version, "to_version": new.version, "kind": a.kind.value})
    if a.kind == ArtifactKind.proposal:
        # Editing a sent proposal starts a revision round (version already
        # incremented by save_artifact); editing during internal review
        # restarts the review. The new version is unapproved either way, so
        # export/share stay gated until it is approved again.
        lifecycle.on_proposal_changed(s, a.project, actor_for(role))
    s.commit()
    return artifact_out(new)


@app.post("/api/artifacts/{artifact_id}/approve")
def approve(artifact_id: str, body: ApproveIn, role: str = Depends(require("admin", "consultant")),
            s: Session = Depends(get_session)) -> dict:
    a = s.get(Artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    try:
        pipeline.approve_artifact(s, a, approver=role, note=body.note,
                                  acknowledge_unverified=body.acknowledge_unverified)
    except GateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if body.valid_until:
        a.project.valid_until = _parse_dt(body.valid_until)
    if a.kind == ArtifactKind.proposal and (a.project.lifecycle_stage or "lead") in (
            "lead", "qualified", "discovery", "proposal_draft", "internal_review"):
        # Legacy mirror, only before sending: approving a revised version
        # after sending must not drag status back from sent to approved.
        a.project.status = ProjectStatus.approved
    s.commit()
    return artifact_out(a)


@app.post("/api/artifacts/{artifact_id}/reject")
def reject(artifact_id: str, body: ApproveIn, role: str = Depends(require("admin", "consultant")),
           s: Session = Depends(get_session)) -> dict:
    """Internal review rejection (not the client's decision; that is the
    lifecycle transition to `rejected`)."""
    a = s.get(Artifact, artifact_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    pipeline.reject_artifact(s, a, reviewer=role, note=body.note)
    s.commit()
    return artifact_out(a)


@app.post("/api/projects/{project_id}/scopeiq/import", status_code=201)
def import_scopeiq(project_id: str, body: scopeiq_import.ScopeIQImportIn,
                   role: str = Depends(require("admin", "consultant")),
                   s: Session = Depends(get_session)) -> dict:
    """Import a ScopeIQ ProjectModel (.scopeiq.json) without re-estimating.

    Unknown schema major / duplicate traceability ids -> 422. Creates new
    estimate + proposal versions (re-import diffs against the previous
    import); approval gates apply as usual before export/share."""
    p = _get_project(s, project_id)
    try:
        result = scopeiq_import.import_project_model(s, p, body, actor_for(role))
    except scopeiq_import.ScopeIQImportError as exc:
        s.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    s.commit()
    return result


@app.get("/api/projects/{project_id}/scene")
def scene(project_id: str, role: str = Depends(require("admin", "consultant")),
          s: Session = Depends(get_session)) -> dict:
    """Data for the 3D dashboard. The 2D views use the same data, so the two cannot disagree."""
    _get_project(s, project_id)
    problems = pipeline.latest_all(s, project_id, ArtifactKind.problem)
    features = pipeline.latest_all(s, project_id, ArtifactKind.feature)
    est = pipeline.latest(s, project_id, ArtifactKind.estimate)
    sev_map = {"high": 3, "medium": 2, "low": 1}
    nodes = []
    for i, p in enumerate(problems):
        severity = "high" if "high" in p.payload.get("detail", "") else "medium"
        nodes.append({"id": f"problem-{p.id}", "label": p.payload["title"], "type": "problem",
                      "severity": sev_map[severity], "angle": i * 360 / max(len(problems), 1)})
    for j, f in enumerate(features):
        nodes.append({"id": f"feature-{f.id}", "label": f.payload["name"], "type": "feature",
                      "priority": f.payload["priority"], "angle": j * 360 / max(len(features), 1)})
    return {
        "nodes": nodes,
        "timeline_weeks": est.payload["timeline_weeks"] if est else None,
        "cost_range": [est.payload["cost_low"], est.payload["cost_high"]] if est else None,
    }


@app.post("/api/projects/{project_id}/proposal/export")
def export_proposal(project_id: str, format: str = Query("md", pattern="^(md|html|docx|pdf)$"),
                    role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> Response:
    p = _get_project(s, project_id)
    try:
        proposal = pipeline.export_allowed(s, p)
    except GateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    md = governance.stamp_markdown(proposal.payload["markdown"], proposal)
    record(s, p.id, actor_for(role), "proposal.exported",
           {"format": format, "version": proposal.version,
            "content_hash": proposal.approved_content_hash})
    s.commit()
    if format == "md":
        return Response(md, media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="proposal-v{proposal.version}.md"'})
    if format == "html":
        html = planning.render_proposal_html(md, proposal.payload.get("brand", {}))
        return Response(html, media_type="text/html",
                        headers={"Content-Disposition": f'attachment; filename="proposal-v{proposal.version}.html"'})
    if format == "pdf":
        from .pdf_export import markdown_to_pdf

        pdf = markdown_to_pdf(md, proposal.payload.get("brand", {}))
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="proposal-v{proposal.version}.pdf"'})
    from docx import Document as DocxDocument
    doc = DocxDocument()
    for line in md.splitlines():
        if line.startswith("# "):
            doc.add_heading(line[2:], level=0)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=1)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:].replace("**", ""), style="List Bullet")
        elif line.startswith("|") and "---" not in line:
            pass  # tables are rendered in the markdown/html exports; DOCX keeps the narrative
        elif line.strip():
            doc.add_paragraph(line.replace("**", ""))
    buf = io.BytesIO()
    doc.save(buf)
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="proposal-v{proposal.version}.docx"'})


@app.post("/api/projects/{project_id}/share")
def mark_shared(project_id: str, role: str = Depends(require("admin", "consultant")),
                s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    try:
        proposal = pipeline.export_allowed(s, p)
    except GateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    _record_sent(p, proposal)
    _mark_sent(s, p, actor_for(role), "Marked as shared with the client")
    record(s, p.id, actor_for(role), "project.shared")
    s.commit()
    return project_out(p)


def _mark_sent(s: Session, p: Project, actor: str, note: str) -> None:
    """Record a send: first send sets sent_at; re-sending after a revision
    updates last_sent_at. Never regresses viewed/accepted/handover."""
    stage = p.lifecycle_stage or "lead"
    if stage == "revision":
        # Approved revision going back out (approval moved it to
        # internal_review, so this is only a safety path).
        lifecycle.transition(s, p, "internal_review", actor, "Revision approved", _system=True)
        stage = "internal_review"
    if stage in ("lead", "qualified", "discovery", "proposal_draft", "internal_review"):
        lifecycle.advance_to(s, p, "sent", actor, note)
    elif stage == "sent":
        from datetime import datetime, timezone
        p.last_sent_at = datetime.now(timezone.utc)
    # viewed/accepted/handover/rejected: sharing again changes no stage;
    # the audit record at the call site still logs the action.
    if stage not in ("accepted", "handover", "rejected"):
        p.status = ProjectStatus.sent


# ---- share links & client portal (read-only, approved proposals only) -----------------

@app.post("/api/projects/{project_id}/share-link")
def create_share_link(project_id: str, body: ShareLinkIn | None = None,
                      role: str = Depends(require("admin", "consultant")),
                      s: Session = Depends(get_session)) -> dict:
    """Create a portal link bound to the current approved version.

    The plaintext token (>=256-bit) is returned once and stored only as a
    SHA-256 hash. The link serves that immutable version forever (until
    expiry/revocation), even if a newer version is later approved."""
    p = _get_project(s, project_id)
    try:
        proposal = pipeline.export_allowed(s, p)
    except GateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    days = body.expires_in_days if body else governance.DEFAULT_SHARE_LINK_DAYS
    token = governance.new_share_token()
    link = ShareLink(
        project_id=p.id, artifact_id=proposal.id, artifact_version=proposal.version,
        content_hash=proposal.approved_content_hash,
        token_hash=governance.token_hash(token),
        expires_at=governance.expiry(days), created_by=actor_for(role))
    s.add(link)
    _record_sent(p, proposal)
    _mark_sent(s, p, actor_for(role), "Share link created for the client")
    record(s, p.id, actor_for(role), "share_link.created",
           {"link_id": link.id, "version": proposal.version,
            "expires_at": link.expires_at.isoformat()})
    s.commit()
    return {"token": token, "path": f"/portal/{token}", "link_id": link.id,
            "version": proposal.version, "expires_at": link.expires_at.isoformat(),
            "valid_until": _iso(p.valid_until)}


@app.get("/api/projects/{project_id}/share-links")
def list_share_links(project_id: str, role: str = Depends(require("admin", "consultant")),
                     s: Session = Depends(get_session)) -> list[dict]:
    """Link metadata only: tokens/hashes are never returned."""
    p = _get_project(s, project_id)
    rows = s.scalars(select(ShareLink).where(ShareLink.project_id == p.id)
                     .order_by(ShareLink.created_at.desc())).all()
    return [{"id": r.id, "version": r.artifact_version,
             "expires_at": _iso(r.expires_at), "revoked_at": _iso(r.revoked_at),
             "active": r.revoked_at is None and not governance.is_expired(r.expires_at),
             "view_count": r.view_count or 0, "created_at": r.created_at.isoformat()}
            for r in rows]


@app.delete("/api/projects/{project_id}/share-link")
def revoke_share_link(project_id: str, role: str = Depends(require("admin", "consultant")),
                      s: Session = Depends(get_session)) -> dict:
    """Revoke every active link for the project (legacy behaviour)."""
    from datetime import datetime, timezone

    p = _get_project(s, project_id)
    now = datetime.now(timezone.utc)
    revoked = 0
    for link in s.scalars(select(ShareLink).where(
            ShareLink.project_id == p.id, ShareLink.revoked_at.is_(None))).all():
        link.revoked_at = now
        revoked += 1
    p.share_token = None  # legacy plaintext, if any survived migration
    record(s, p.id, actor_for(role), "share_link.revoked", {"revoked": revoked})
    s.commit()
    return {"revoked": True, "revoked_count": revoked}


@app.delete("/api/projects/{project_id}/share-links/{link_id}")
def revoke_one_share_link(project_id: str, link_id: str,
                          role: str = Depends(require("admin", "consultant")),
                          s: Session = Depends(get_session)) -> dict:
    from datetime import datetime, timezone

    p = _get_project(s, project_id)
    link = s.scalar(select(ShareLink).where(ShareLink.id == link_id,
                                            ShareLink.project_id == p.id))
    if link is None:
        raise HTTPException(status_code=404, detail="Share link not found.")
    if link.revoked_at is None:
        link.revoked_at = datetime.now(timezone.utc)
        record(s, p.id, actor_for(role), "share_link.revoked", {"link_id": link.id})
        s.commit()
    return {"revoked": True, "link_id": link.id}


@app.get("/api/portal/{token}")
def portal(token: str, s: Session = Depends(get_session)) -> JSONResponse:
    """Public, read-only. A valid, unexpired, unrevoked link serves exactly
    the approved version it was bound to. The token authorizes this route
    only; it is not a staff credential."""
    link = s.scalar(select(ShareLink).where(
        ShareLink.token_hash == governance.token_hash(token)))
    if link is None or link.revoked_at is not None or governance.is_expired(link.expires_at):
        raise HTTPException(status_code=404, detail="This link is not valid, has expired, or has been revoked.")
    p = s.get(Project, link.project_id)
    proposal = s.get(Artifact, link.artifact_id)
    if p is None or p.archived or proposal is None \
            or proposal.status != ArtifactStatus.approved \
            or governance.canonical_payload_hash(proposal.payload) != link.content_hash \
            or proposal.approved_content_hash != link.content_hash:
        raise HTTPException(status_code=404, detail="No approved proposal is available yet.")
    # Portal-opened event (not evidence of reading): first view moves
    # sent -> viewed and stamps first_viewed_at. Owner opening their own
    # link counts too; there is no sign-in to tell them apart.
    from datetime import datetime, timezone

    link.view_count = (link.view_count or 0) + 1
    link.last_viewed_at = datetime.now(timezone.utc)
    lifecycle.record_portal_view(s, p)
    s.commit()
    body = {"client_name": p.client_name,
            "proposal_markdown": governance.stamp_markdown(proposal.payload["markdown"], proposal),
            "version": proposal.version, "brand": proposal.payload.get("brand", {}),
            "approved_by": proposal.approved_by,
            "approved_at": proposal.approved_at.isoformat() if proposal.approved_at else None,
            "valid_until": _iso(p.valid_until),
            "generator": governance.generator_of(proposal),
            "content_hash": link.content_hash}
    return JSONResponse(body, headers={
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    })


# ---- admin: rate card, audit ------------------------------------------------------

@app.get("/api/rate-card")
def get_rate_card(role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> dict:
    return _rate_map(s)


@app.put("/api/rate-card")
def put_rate_card(body: RateIn, role: str = Depends(require("admin")), s: Session = Depends(get_session)) -> dict:
    for r, rate in body.rates.items():
        if rate < 0 or rate > 1000:
            raise HTTPException(status_code=422, detail=f"Rate for {r} is out of range.")
        row = s.get(RateCard, r) or RateCard(role=r, hourly_rate=rate)
        row.hourly_rate = rate
        s.merge(row)
    record(s, None, actor_for(role), "rate_card.updated", body.rates)
    s.commit()
    return _rate_map(s)


@app.get("/api/projects/{project_id}/audit")
def audit_log(project_id: str, role: str = Depends(require("admin", "consultant")),
              s: Session = Depends(get_session)) -> list[dict]:
    _get_project(s, project_id)
    rows = s.scalars(select(AuditEvent).where(AuditEvent.project_id == project_id)
                     .order_by(AuditEvent.at.desc()).limit(500)).all()
    return [{"actor": r.actor, "action": r.action, "detail": r.detail, "at": r.at.isoformat()} for r in rows]


# ---- lifecycle, approvals, proposal versions, analytics ---------------------------

@app.get("/api/projects/{project_id}/lifecycle")
def get_lifecycle(project_id: str, role: str = Depends(require("admin", "consultant")),
                  s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    events = s.scalars(select(LifecycleEvent).where(LifecycleEvent.project_id == p.id)
                       .order_by(LifecycleEvent.at.asc())).all()
    stage = p.lifecycle_stage or "lead"
    return {
        "project_id": p.id, "stage": stage,
        "allowed_transitions": lifecycle.allowed_transitions(stage),
        "stages": list(lifecycle.STAGES),
        "sent_at": _iso(p.sent_at), "last_sent_at": _iso(p.last_sent_at),
        "first_viewed_at": _iso(p.first_viewed_at), "last_viewed_at": _iso(p.last_viewed_at),
        "view_count": p.view_count or 0,
        "accepted_at": _iso(p.accepted_at), "rejected_at": _iso(p.rejected_at),
        "revision_count": p.revision_count or 0,
        "valid_until": _iso(p.valid_until),
        "lost_at": _iso(p.lost_at), "lost_reason": p.lost_reason or "",
        "sent_proposal_version": p.sent_proposal_version,
        "sent_content_hash": p.sent_content_hash,
        "events": [{"from_stage": e.from_stage, "to_stage": e.to_stage, "actor": e.actor,
                    "note": e.note, "reason": e.note, "at": e.at.isoformat()} for e in events],
    }


@app.post("/api/projects/{project_id}/lifecycle/transition")
def transition_lifecycle(project_id: str, body: TransitionIn,
                         role: str = Depends(require("admin", "consultant")),
                         s: Session = Depends(get_session)) -> dict:
    """Move a project along the client lifecycle. Illegal jumps return 409
    with the allowed next stages; moving to `sent` additionally requires an
    approved proposal (the same gate as export/share)."""
    p = _get_project(s, project_id)
    stage = p.lifecycle_stage or "lead"
    if body.valid_until:
        p.valid_until = _parse_dt(body.valid_until)
    # Illegal jump first (so lead -> sent reports the state machine, not the
    # approval gate), then the approved-proposal gate for a legal send.
    sent_proposal = None
    if body.to_stage != stage and body.to_stage in lifecycle.allowed_transitions(stage) \
            and body.to_stage == "sent":
        try:
            sent_proposal = pipeline.export_allowed(s, p)
        except GateError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    try:
        event = lifecycle.transition(s, p, body.to_stage, actor_for(role), body.note)
    except lifecycle.LifecycleError as exc:
        s.rollback()
        raise HTTPException(status_code=409, detail={
            "message": str(exc), "from_stage": exc.from_stage,
            "to_stage": exc.to_stage, "allowed_transitions": exc.allowed})
    if sent_proposal is not None and event is not None:
        _record_sent(p, sent_proposal)
    s.commit()
    return {"project_id": p.id, "stage": p.lifecycle_stage,
            "changed": event is not None,
            "allowed_transitions": lifecycle.allowed_transitions(p.lifecycle_stage or "lead"),
            "project": project_out(p)}


@app.get("/api/projects/{project_id}/approvals")
def list_approvals(project_id: str, role: str = Depends(require("admin", "consultant")),
                   s: Session = Depends(get_session)) -> list[dict]:
    """Every internal review decision (who/when/which version), newest first."""
    _get_project(s, project_id)
    rows = s.scalars(select(ApprovalEvent).where(ApprovalEvent.project_id == project_id)
                     .order_by(ApprovalEvent.at.desc())).all()
    return [{"artifact_id": r.artifact_id, "artifact_kind": r.artifact_kind,
             "artifact_version": r.artifact_version, "decision": r.decision,
             "content_hash": r.content_hash,
             "actor": r.actor, "note": r.note, "at": r.at.isoformat()} for r in rows]


@app.get("/api/projects/{project_id}/proposal/versions")
def proposal_versions(project_id: str, role: str = Depends(require("admin", "consultant")),
                      s: Session = Depends(get_session)) -> list[dict]:
    """All proposal versions, oldest first. Version numbers increment on every
    regeneration or human edit; only an approved version can be exported."""
    _get_project(s, project_id)
    rows = s.scalars(select(Artifact).where(
        Artifact.project_id == project_id, Artifact.kind == ArtifactKind.proposal)
        .order_by(Artifact.version.asc())).all()
    return [{"id": a.id, "version": a.version, "status": a.status.value,
             "created_by": a.created_by, "created_at": a.created_at.isoformat(),
             "content_hash": a.content_hash,
             "approved_content_hash": a.approved_content_hash,
             "generator": governance.generator_of(a),
             # Markdown included so the UI can diff versions (incl. the
             # AI original, v1) without another round trip per version.
             "markdown": (a.payload or {}).get("markdown", ""),
             "approved_by": a.approved_by, "approved_at": _iso(a.approved_at)} for a in rows]


@app.post("/api/demo/reset")
def reset_demo(role: str = Depends(require("admin")), s: Session = Depends(get_session)) -> dict:
    """Delete synthetic demo deals and reseed them. Real projects untouched."""
    from . import demo

    return demo.reset_demo(s)


@app.get("/api/analytics/proposals")
def proposal_analytics(include_archived: bool = False,
                       role: str = Depends(require("admin", "consultant")),
                       s: Session = Depends(get_session)) -> dict:
    """Funnel counts, win rate, time-to-acceptance, revisions, pipeline value.
    Definitions and timestamp coverage are in app/analytics.py and the payload."""
    return analytics.compute(s, include_archived=include_archived)


@app.get("/api/me")
def me(role: str = Depends(require("admin", "consultant", "client"))) -> dict:
    return {"role": role}


# ---- brand, re-audit schedule, Figma import ----------------------------------------------

class BrandIn(BaseModel):
    primary_color: str = Field(default="#1f4e79", pattern=r"^#[0-9a-fA-F]{6}$")
    company_name: str = Field(default="", max_length=120)
    footer: str = Field(default="", max_length=200)


class ReauditIn(BaseModel):
    days: int = Field(ge=0, le=365)


class FigmaIn(BaseModel):
    url: str = Field(min_length=10, max_length=500)


class SettingsIn(BaseModel):
    figma_token: str | None = None      # send "" to clear, omit to keep
    proposal_template: str | None = None  # send "" to reset to the default layout
    search_provider: str | None = None  # off | brave | tavily
    search_api_key: str | None = None   # send "" to clear, omit to keep


@app.put("/api/projects/{project_id}/brand")
def set_brand(project_id: str, body: BrandIn, role: str = Depends(require("admin", "consultant")),
              s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    p.brand = body.model_dump()
    record(s, p.id, actor_for(role), "brand.updated", body.model_dump())
    s.commit()
    return project_out(p)


@app.put("/api/projects/{project_id}/reaudit")
def set_reaudit(project_id: str, body: ReauditIn, role: str = Depends(require("admin", "consultant")),
                s: Session = Depends(get_session)) -> dict:
    p = _get_project(s, project_id)
    if body.days and not p.website_url:
        raise HTTPException(status_code=422, detail="Add a website URL to this project before scheduling re-audits.")
    p.reaudit_days = body.days
    record(s, p.id, actor_for(role), "reaudit.scheduled", {"days": body.days})
    s.commit()
    return project_out(p)


@app.post("/api/projects/{project_id}/sources/figma", status_code=201)
def add_figma(project_id: str, body: FigmaIn, role: str = Depends(require("admin", "consultant")),
              s: Session = Depends(get_session)) -> dict:
    from . import figma
    from .settings_store import get_setting

    p = _get_project(s, project_id)
    token = get_setting(s, "figma_token")
    try:
        doc = figma.fetch_file(body.url, token)
    except figma.FigmaError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Figma: {exc}")
    text, summary = figma.summarize_document(doc)
    digest = ingestion.sha256_bytes(text.encode())
    src = Source(project_id=p.id, kind="figma", name=summary["file_name"] or "Figma file",
                 content_type="application/figma", sha256=digest, size_bytes=len(text),
                 extracted_text=text, meta=summary)
    s.add(src)
    record(s, p.id, actor_for(role), "source.figma_added", {"file": summary["file_name"]})
    s.commit()
    return {"id": src.id, "name": src.name, "meta": summary}


@app.get("/api/settings")
def get_app_settings(role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> dict:
    from .settings_store import get_setting

    return {"figma_token_set": bool(get_setting(s, "figma_token")),
            "search_provider": get_setting(s, "search_provider", "off"),
            "search_key_set": bool(get_setting(s, "search_api_key")),
            "proposal_template": get_setting(s, "proposal_template"),
            "default_template": planning.DEFAULT_TEMPLATE}


@app.put("/api/settings")
def put_app_settings(body: SettingsIn, role: str = Depends(require("admin", "consultant")),
                     s: Session = Depends(get_session)) -> dict:
    from .settings_store import set_setting

    if body.figma_token is not None:
        set_setting(s, "figma_token", body.figma_token.strip())
        record(s, None, actor_for(role), "settings.figma_token_changed")
    if body.search_provider is not None:
        from .search import PROVIDERS

        if body.search_provider not in PROVIDERS:
            raise HTTPException(status_code=422, detail="Search provider must be off, brave, or tavily.")
        set_setting(s, "search_provider", body.search_provider)
        record(s, None, actor_for(role), "settings.search_provider_changed", {"provider": body.search_provider})
    if body.search_api_key is not None:
        set_setting(s, "search_api_key", body.search_api_key.strip())
        record(s, None, actor_for(role), "settings.search_key_changed")
    if body.proposal_template is not None:
        if body.proposal_template.strip():
            missing = [k for k in ("client_name", "pricing") if "{{" + k + "}}" not in body.proposal_template]
            if missing:
                raise HTTPException(status_code=422, detail=f"Template must include {', '.join('{{' + m + '}}' for m in missing)}.")
        set_setting(s, "proposal_template", body.proposal_template.strip())
        record(s, None, actor_for(role), "settings.template_changed")
    s.commit()
    return get_app_settings(role, s)


@app.get("/api/notifications")
def list_notifications(role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> list[dict]:
    from .models import Notification

    rows = s.scalars(select(Notification).order_by(Notification.read.asc(), Notification.created_at.desc()).limit(100)).all()
    return [{"id": n.id, "project_id": n.project_id, "title": n.title, "body": n.body, "read": n.read,
             "created_at": n.created_at.isoformat()} for n in rows]


@app.post("/api/notifications/{notification_id}/read")
def mark_read(notification_id: str, role: str = Depends(require("admin", "consultant")), s: Session = Depends(get_session)) -> dict:
    from .models import Notification

    n = s.get(Notification, notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    n.read = True
    s.commit()
    return {"id": n.id, "read": True}


@app.post("/api/scheduler/run-now")
def run_reaudits_now(role: str = Depends(require("admin", "consultant"))) -> dict:
    from . import scheduler

    return {"audited_project_ids": scheduler.run_due_reaudits(force=True)}


# ---- serve the built web app from the same process (one-port deployment) -------------

WEB_DIR = Path(os.environ.get("CIP_WEB_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))

if WEB_DIR.is_dir():
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api" or full_path == "healthz":
            raise HTTPException(status_code=404, detail="Not found.")
        candidate = (WEB_DIR / full_path).resolve()
        if full_path and candidate.is_file() and WEB_DIR.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(WEB_DIR / "index.html")
