"""End-to-end pipeline orchestration.

Stages (each writes versioned artifacts, never overwriting history):
  analyze  -> findings, gaps, audit, problems, research
  design   -> solutions, features, estimate
  propose  -> proposal draft (only from approved inputs, see approve_artifact)

Human review is a hard gate: a proposal can be exported only when its status is `approved`.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import analysis, governance, lifecycle, planning, research
from .audit import record
from .llm import get_provider
from .models import (ApprovalEvent, Artifact, ArtifactKind, ArtifactStatus, Project,
                     ProjectStatus, Source)


class GateError(RuntimeError):
    """Raised when an action violates a workflow rule (e.g., exporting an unapproved proposal)."""


def save_artifact(s: Session, project: Project, kind: ArtifactKind, payload: dict, *,
                  key: str = "main", confidence: float = 0.0, source_ids: list[str] | None = None,
                  actor: str = "system:pipeline") -> Artifact:
    current = s.scalar(
        select(Artifact)
        .where(Artifact.project_id == project.id, Artifact.kind == kind, Artifact.key == key)
        .order_by(Artifact.version.desc())
        .limit(1)
    )
    version = (current.version + 1) if current else 1
    art = Artifact(
        project_id=project.id, kind=kind, key=key, version=version, payload=payload,
        confidence=confidence, source_ids=source_ids or [], status=ArtifactStatus.draft,
        created_by=actor, content_hash=governance.canonical_payload_hash(payload),
    )
    s.add(art)
    s.flush()
    record(s, project.id, actor, "artifact.created", {"kind": kind.value, "key": key, "version": version})
    return art


def latest(s: Session, project_id: str, kind: ArtifactKind, key: str = "main") -> Artifact | None:
    return s.scalar(
        select(Artifact)
        .where(Artifact.project_id == project_id, Artifact.kind == kind, Artifact.key == key)
        .order_by(Artifact.version.desc())
        .limit(1)
    )


def latest_all(s: Session, project_id: str, kind: ArtifactKind) -> list[Artifact]:
    rows = s.scalars(select(Artifact).where(Artifact.project_id == project_id, Artifact.kind == kind)).all()
    best: dict[str, Artifact] = {}
    for r in rows:
        if r.key not in best or r.version > best[r.key].version:
            best[r.key] = r
    return list(best.values())


def run_analysis(s: Session, project: Project) -> dict:
    sources = s.scalars(select(Source).where(Source.project_id == project.id)).all()
    # The lifecycle stage only ever advances, so a scheduled re-audit of a
    # sent/won project cannot drag the client journey back to discovery.
    # The legacy status gets the same protection once a proposal is with the
    # client (previously a re-audit silently reset won -> needs_review).
    _early = (project.lifecycle_stage or "lead") in (
        "lead", "qualified", "discovery", "proposal_draft", "internal_review")
    if _early:
        project.status = ProjectStatus.analyzing
    lifecycle.advance_to(s, project, "discovery", "system:analysis", "Analysis started")
    requirements, all_text_parts, source_ids = [], [project.brief or ""], []
    for src in sources:
        source_ids.append(src.id)
        all_text_parts.append(src.extracted_text)
        requirements += analysis.extract_requirements(src.extracted_text, src.id)
    all_text = "\n".join(all_text_parts)

    gaps = analysis.detect_gaps(all_text)
    site_meta = next((src.meta for src in sources if src.kind == "url" and src.meta.get("title") is not None), None)
    if site_meta is None:
        site_meta = next((src.meta for src in sources if src.name.lower().endswith((".html", ".htm"))), None)
    audit = analysis.audit_website(site_meta) if site_meta else []
    problems = analysis.detect_problems(audit, gaps, source_ids)

    for r in requirements:
        save_artifact(s, project, ArtifactKind.finding, {**r.as_dict()}, key=f"req-{r.evidence[:24]}",
                      confidence=r.confidence, source_ids=r.source_ids)
    for g in gaps:
        save_artifact(s, project, ArtifactKind.gap, g.as_dict(), key=g.category, confidence=g.confidence)
    for p in problems:
        save_artifact(s, project, ArtifactKind.problem, p.as_dict(), key=p.title[:40], confidence=p.confidence,
                      source_ids=p.source_ids)
    research_payload = research.build_research(project.industry, [project.website_url] if project.website_url else [])
    save_artifact(s, project, ArtifactKind.research, research_payload, confidence=0.5)

    if _early:
        project.status = ProjectStatus.needs_review
    record(s, project.id, "system:analysis", "analysis.completed",
           {"requirements": len(requirements), "gaps": len(gaps), "problems": len(problems)})
    return {"requirements": len(requirements), "gaps": len(gaps), "problems": len(problems),
            "audit": [a.__dict__ for a in audit]}


def run_design(s: Session, project: Project, rates: dict[str, float] | None) -> dict:
    current_est = latest(s, project.id, ArtifactKind.estimate)
    if current_est is not None and current_est.payload.get("effort_source") == "scopeiq":
        raise GateError(
            "Effort is imported from ScopeIQ for this project; the CIP band "
            "estimator is disabled to avoid double-counting. Re-import an "
            "updated ProjectModel instead.")
    problems = [p for p in latest_all(s, project.id, ArtifactKind.problem)]
    gaps = [g for g in latest_all(s, project.id, ArtifactKind.gap)]
    titles = [p.payload["title"] for p in problems]
    design = planning.design_solutions(titles, [g.key for g in gaps])
    save_artifact(s, project, ArtifactKind.solution, {"solutions": design["solutions"]})
    for f in design["features"]:
        save_artifact(s, project, ArtifactKind.feature, f, key=f["name"][:40])
    est = planning.estimate(design["features"], rates, gap_keys=[g.key for g in gaps])
    save_artifact(s, project, ArtifactKind.estimate, est)
    record(s, project.id, "system:design", "design.completed", {"features": len(design["features"])})
    return {"features": len(design["features"]), "cost_range": [est["cost_low"], est["cost_high"]]}


def run_proposal(s: Session, project: Project, client_brief_brand: dict | None = None) -> Artifact:
    estimate_art = latest(s, project.id, ArtifactKind.estimate)
    if estimate_art is None:
        raise GateError("Run design/estimation before generating a proposal.")
    problems = [p.payload for p in latest_all(s, project.id, ArtifactKind.problem)]
    solution_art = latest(s, project.id, ArtifactKind.solution)
    solutions = (solution_art.payload or {}).get("solutions", []) if solution_art else []
    features = [f.payload for f in latest_all(s, project.id, ArtifactKind.feature)]
    gaps = [g.payload["title"] for g in latest_all(s, project.id, ArtifactKind.gap)]

    provider = get_provider()
    summary = provider.complete(
        "You write concise, factual proposal summaries. Never invent figures or capabilities.",
        f"Client: {project.client_name}. Industry: {project.industry}. Problems: "
        + "; ".join(p["title"] for p in problems[:8]) + ". Write a 3-sentence executive summary.",
    )
    from .settings_store import get_setting

    custom_template = get_setting(s, "proposal_template") or None
    md = planning.render_proposal_markdown(template=custom_template, ctx={
        "client_name": project.client_name,
        "executive_summary": summary.text or None,
        "problems": problems,
        "solutions": solutions,
        "features": features,
        "estimate": estimate_art.payload,
        "open_questions": gaps,
    })
    brand = client_brand_defaults({**(project.brand or {}), **(client_brief_brand or {})})
    from datetime import datetime, timezone

    generator = {"provider": provider.name,
                 "model": getattr(provider, "model", None),
                 "generated_at": datetime.now(timezone.utc).isoformat()}
    art = save_artifact(s, project, ArtifactKind.proposal,
                        {"markdown": md, "brand": brand, "generator": generator,
                         "effort_source": estimate_art.payload.get("effort_source", "cip_band"),
                         # Snapshot frozen into this version: later rate-card
                         # edits cannot change what this version quoted.
                         "estimate_snapshot": estimate_art.payload,
                         "tokens": summary.tokens},
                        confidence=0.6)
    project.tokens_used += summary.tokens
    # New version: draft early on, a revision round once the client has seen
    # a proposal, and a restart of internal review if one was under way.
    lifecycle.on_proposal_changed(s, project, "system:proposal")
    return art


def client_brand_defaults(brand: dict | None) -> dict:
    return {"primary_color": "#1f4e79", **(brand or {})}


def approve_artifact(s: Session, art: Artifact, approver: str, note: str = "",
                     acknowledge_unverified: bool = False) -> Artifact:
    from datetime import datetime, timezone

    if art.kind == ArtifactKind.proposal:
        current = latest(s, art.project_id, ArtifactKind.proposal, key=art.key)
        if current is not None and current.id != art.id:
            raise GateError(
                f"Version {art.version} is not the current proposal version "
                f"({current.version}); only the current version can be approved.")
        claims = governance.unverified_claims(art.payload)
        if claims and not acknowledge_unverified:
            raise GateError(
                f"{len(claims)} unverified claim(s) outside Assumptions; "
                "review them or approve with acknowledge_unverified=true.")
    digest = governance.canonical_payload_hash(art.payload)
    art.content_hash = digest
    art.approved_content_hash = digest
    art.status = ArtifactStatus.approved
    art.approved_by = approver
    art.approved_at = datetime.now(timezone.utc)
    # Approval history: approved_by/approved_at on the artifact only ever show
    # the latest decision, so every decision is also kept as its own record.
    s.add(ApprovalEvent(project_id=art.project_id, artifact_id=art.id,
                        artifact_kind=art.kind.value, artifact_version=art.version,
                        decision="approved", actor=f"user:{approver}", note=note,
                        content_hash=digest))
    record(s, art.project_id, f"user:{approver}", "artifact.approved",
           {"kind": art.kind.value, "key": art.key, "version": art.version,
            "content_hash": digest,
            "acknowledge_unverified": acknowledge_unverified})
    if art.kind == ArtifactKind.proposal:
        project = art.project
        if (project.lifecycle_stage or "lead") == "revision":
            # A revised proposal that passes review is ready to send again.
            lifecycle.transition(s, project, "internal_review", f"user:{approver}",
                                 "Revised proposal approved internally", _system=True)
        else:
            lifecycle.advance_to(s, project, "internal_review", f"user:{approver}",
                                 "Proposal approved internally")
    return art


def reject_artifact(s: Session, art: Artifact, reviewer: str, note: str = "") -> Artifact:
    """Internal review rejection. The version stays in history as rejected;
    a proposal under internal review goes back to draft for rework."""
    art.status = ArtifactStatus.rejected
    art.approved_by = None
    art.approved_at = None
    art.approved_content_hash = None
    s.add(ApprovalEvent(project_id=art.project_id, artifact_id=art.id,
                        artifact_kind=art.kind.value, artifact_version=art.version,
                        decision="rejected", actor=f"user:{reviewer}", note=note,
                        content_hash=governance.canonical_payload_hash(art.payload)))
    record(s, art.project_id, f"user:{reviewer}", "artifact.rejected",
           {"kind": art.kind.value, "key": art.key, "version": art.version, "note": note})
    if art.kind == ArtifactKind.proposal and (art.project.lifecycle_stage or "lead") == "internal_review":
        lifecycle.transition(s, art.project, "proposal_draft", f"user:{reviewer}",
                             "Proposal rejected in internal review", _system=True)
    return art


def export_allowed(s: Session, project: Project) -> Artifact:
    """The current proposal version, only if approved on exactly this content.

    A new edit is a new draft version, so it re-locks this gate until
    re-approved (revision re-approval). In-place payload mutation after
    approval is caught by the hash check."""
    proposal = latest(s, project.id, ArtifactKind.proposal)
    if proposal is None or proposal.status != ArtifactStatus.approved:
        raise GateError("Proposal must be approved by a reviewer before it can be exported or shared.")
    digest = governance.canonical_payload_hash(proposal.payload)
    if proposal.approved_content_hash is None:
        # Approved before hash binding existed: backfill once, honestly.
        proposal.content_hash = digest
        proposal.approved_content_hash = digest
    elif digest != proposal.approved_content_hash:
        raise GateError(
            "Proposal content changed after approval (hash mismatch); "
            "it must be reviewed and approved again before export or sharing.")
    return proposal



def run_web_research(s: Session, project: Project, client=None) -> dict:
    """Optional live research. Stores search snippets as unverified research, each with its source URL."""
    from . import search
    from .settings_store import get_setting

    provider = get_setting(s, "search_provider", "off")
    key = get_setting(s, "search_api_key")
    queries = search.build_queries(project.client_name, project.industry)
    hits = search.run_queries(provider, key, queries, client=client)
    payload = {
        "provider": provider,
        "queries": queries,
        "results": [h.as_dict() for h in hits],
        "warning": "Search snippets from third-party pages. Not verified. Check each source before relying on it.",
    }
    save_artifact(s, project, ArtifactKind.research, payload, key="web", confidence=0.4)
    record(s, project.id, "system:web_research", "web_research.completed",
           {"provider": provider, "queries": len(queries), "results": len(hits)})
    return {"results": len(hits), "queries": len(queries)}
