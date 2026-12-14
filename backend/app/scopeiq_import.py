"""ScopeIQ ProjectModel JSON import (contract: docs/SCOPEIQ_CONTRACT.md).

Boundary: ScopeIQ owns requirements/scope/effort uncertainty; CIP owns the
commercial proposal. Importing never re-estimates: effort expected/low/high
are taken exactly, no band lookup, no CIP contingency. CIP adds rate,
discount, validity and a recorded human quote-point choice only.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from . import lifecycle, planning
from .audit import record
from .models import ArtifactKind, Project
from .pipeline import GateError, latest, save_artifact

SUPPORTED_MAJOR = 1
REQUIRED_SECTIONS = ("completeness", "elicitation_register", "features",
                     "scope", "acd_log", "estimate", "artefacts")


class ScopeIQImportError(ValueError):
    """Invalid ProjectModel; the API maps this to 422."""


class CommercialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hourly_rate: float | None = Field(default=None, gt=0, le=100000)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    discount_pct: float = Field(default=0.0, ge=0, le=90)
    quote_point: str = Field(default="p50", pattern="^(low|expected|p50|p80|high)$")
    valid_days: int | None = Field(default=None, ge=1, le=365)
    hours_per_day: float = Field(default=8.0, gt=0, le=24)


class ProjectModelIn(BaseModel):
    """Loose-but-checked envelope: known sections typed, extras preserved."""
    model_config = ConfigDict(extra="allow")
    schema_version: Any
    tool: str | None = None
    completeness: dict
    elicitation_register: list[dict]
    features: list[dict]
    scope: dict
    acd_log: dict
    estimate: dict
    artefacts: list


class ScopeIQImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_model: dict
    commercial: CommercialIn = CommercialIn()


def _major(schema_version: Any) -> int | None:
    if isinstance(schema_version, bool):
        return None
    if isinstance(schema_version, int):
        return schema_version
    if isinstance(schema_version, float) and schema_version.is_integer():
        return int(schema_version)
    if isinstance(schema_version, str):
        head = schema_version.strip().split(".")[0]
        return int(head) if head.isdigit() else None
    return None


def canonical_hash(model: dict) -> str:
    blob = json.dumps(model, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def traceability_ids(model: dict) -> list[str]:
    ids: list[str] = []
    graph = model.get("traceability_graph") or {}
    for section in ("objectives", "business_requirements", "requirements",
                    "acceptance_criteria", "test_cases"):
        for row in graph.get(section) or []:
            if isinstance(row, dict) and row.get("id"):
                ids.append(str(row["id"]))
    for row in model.get("elicitation_register") or []:
        if isinstance(row, dict) and row.get("id"):
            ids.append(str(row["id"]))
    return ids


def validate_model(raw: dict) -> ProjectModelIn:
    if not isinstance(raw, dict):
        raise ScopeIQImportError("project_model must be a JSON object.")
    major = _major(raw.get("schema_version"))
    if major is None:
        raise ScopeIQImportError(
            f"ProjectModel schema_version {raw.get('schema_version')!r} is not a version number.")
    if major != SUPPORTED_MAJOR:
        raise ScopeIQImportError(
            f"Unsupported ProjectModel schema_version major {major} "
            f"(this CIP supports major {SUPPORTED_MAJOR} only).")
    missing = [k for k in REQUIRED_SECTIONS if k not in raw]
    if missing:
        raise ScopeIQImportError(
            f"ProjectModel missing required section(s): {', '.join(missing)}.")
    try:
        model = ProjectModelIn.model_validate(raw)
    except ValidationError as exc:
        raise ScopeIQImportError(f"ProjectModel failed validation: {exc.errors()}") from exc
    dupes = sorted(i for i, n in Counter(traceability_ids(raw)).items() if n > 1)
    if dupes:
        raise ScopeIQImportError(
            f"Duplicate traceability id(s) in ProjectModel: {', '.join(dupes)}. "
            "Fix them in ScopeIQ and re-export; CIP does not silently reconcile ids.")
    feature_keys = [str(f.get("key")) for f in model.features if f.get("key")]
    dup_keys = sorted(k for k, n in Counter(feature_keys).items() if n > 1)
    if dup_keys:
        raise ScopeIQImportError(f"Duplicate feature key(s): {', '.join(dup_keys)}.")
    _effort_block(model, hours_per_day=8.0)  # numeric sanity, value discarded
    return model


def _num(estimate: dict, *keys: str) -> float | None:
    for k in keys:
        v = estimate.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return None


def _effort_block(model: ProjectModelIn, hours_per_day: float) -> dict:
    """Normalise ScopeIQ estimate to the contract effort block. Exact values."""
    e = model.estimate
    p50 = _num(e, "p50_days", "low_days")
    p80 = _num(e, "p80_days", "high_days")
    expected = _num(e, "p50_days", "likely_days", "expected_days")
    if p50 is None or p80 is None or expected is None:
        raise ScopeIQImportError(
            "ProjectModel estimate must carry numeric p50_days and p80_days "
            "(ScopeIQ v3 does); CIP will not invent effort.")
    if min(p50, p80, expected) <= 0 or p80 < p50:
        raise ScopeIQImportError(
            f"ProjectModel effort range is incoherent (p50={p50}, p80={p80}).")
    contingency_days = _num(e, "contingency_days") or 0.0
    return {
        "unit": "person_days",
        "hours_per_day": float(hours_per_day),
        "hours_per_day_basis": "CIP commercial conversion assumption (ScopeIQ "
                               "reports person-days); overridable at import.",
        "low": p50, "expected": expected, "high": p80,
        "p50": p50, "p80": p80,
        "method": e.get("method") or "ScopeIQ three-point/Monte Carlo",
        "contingency_included": contingency_days > 0,
        "contingency_days_included": contingency_days,
        "assumptions": [a.get("text") if isinstance(a, dict) else str(a)
                        for a in (model.acd_log.get("assumptions") or [])],
    }


def _feature_payload(f: dict, graph_features: dict[str, dict]) -> dict:
    key = str(f.get("key") or f.get("feature") or "feature")
    ac = f.get("acceptance_criteria") or ""
    acceptance = [x.strip() for x in ac.split("|") if x.strip()] if isinstance(ac, str) else list(ac)
    return {
        "name": f.get("feature") or f.get("name") or key,
        "description": f.get("user_stories") or "",
        "priority": str(f.get("moscow") or "should").lower(),
        "band": None,
        "solves": f.get("category") or "",
        "acceptance": acceptance,
        "traceability_id": (graph_features.get(key) or {}).get("requirement_id"),
        "scopeiq_key": key,
        "provenance": f.get("provenance"),
        "evidence": f.get("evidence"),
        "effort_source": "scopeiq",
    }


def _diff(previous: dict | None, estimate: dict, feature_keys: list[str],
          model_hash: str) -> dict:
    if not previous:
        return {"first_import": True, "added_features": feature_keys,
                "removed_features": [], "effort_days_before": None,
                "effort_days_after": estimate["effort_days"],
                "model_hash_before": None, "model_hash_after": model_hash}
    prev_keys = (previous.get("provenance") or {}).get("feature_keys") or []
    return {
        "first_import": False,
        "added_features": sorted(set(feature_keys) - set(prev_keys)),
        "removed_features": sorted(set(prev_keys) - set(feature_keys)),
        "effort_days_before": previous.get("effort_days"),
        "effort_days_after": estimate["effort_days"],
        "quote_before": previous.get("cost_working"),
        "quote_after": estimate["cost_working"],
        "model_hash_before": (previous.get("provenance") or {}).get("model_hash"),
        "model_hash_after": model_hash,
        "identical_model": (previous.get("provenance") or {}).get("model_hash") == model_hash,
    }


def import_project_model(s: Session, project: Project, body: ScopeIQImportIn,
                         actor: str) -> dict:
    raw = body.project_model
    model = validate_model(raw)
    commercial = body.commercial
    effort = _effort_block(model, commercial.hours_per_day)
    model_hash = canonical_hash(raw)

    cost = model.estimate.get("cost") or {}
    if commercial.hourly_rate is not None:
        hourly_rate, rate_source = commercial.hourly_rate, "commercial_rate_card"
    elif isinstance(cost.get("day_rate"), (int, float)) and cost["day_rate"] > 0:
        hourly_rate = float(cost["day_rate"]) / commercial.hours_per_day
        rate_source = "scopeiq_day_rate"
    else:
        raise ScopeIQImportError(
            "No commercial hourly_rate supplied and the ProjectModel carries no "
            "day_rate; CIP will not invent a price rate.")
    currency = commercial.currency or cost.get("currency") or "USD"
    duration = model.estimate.get("duration") or {}
    weeks = None
    point_duration = duration.get(commercial.quote_point) or duration.get("p80") or {}
    if isinstance(point_duration, dict):
        weeks = point_duration.get("weeks_rounded_up_half")
    assumptions = [a for a in effort["assumptions"] if a][:20] or None
    estimate = planning.estimate_from_scopeiq(
        effort, hourly_rate=hourly_rate, currency=currency,
        discount_pct=commercial.discount_pct, quote_point=commercial.quote_point,
        chosen_by=actor, chosen_at=datetime.now(timezone.utc).isoformat(),
        rate_source=rate_source, assumptions=assumptions,
        timeline_weeks=weeks)
    graph = raw.get("traceability_graph") or {}
    graph_features = {str(f.get("key")): f for f in graph.get("features") or []
                      if isinstance(f, dict)}
    features = [_feature_payload(f, graph_features) for f in model.features]
    feature_keys = [f["scopeiq_key"] for f in features]
    ids = traceability_ids(raw)
    provenance = {
        "source": "scopeiq", "schema_version": raw.get("schema_version"),
        "model_hash": model_hash, "feature_keys": feature_keys,
        "traceability_ids": ids,
        "label": f"Imported from ScopeIQ schema v{raw.get('schema_version')} "
                 f"+ sha256:{model_hash[:12]}",
    }
    estimate["provenance"] = provenance

    previous_art = latest(s, project.id, ArtifactKind.estimate)
    previous = previous_art.payload if previous_art and \
        previous_art.payload.get("effort_source") == "scopeiq" else None
    diff = _diff(previous, estimate, feature_keys, model_hash)

    for f in features:
        save_artifact(s, project, ArtifactKind.feature, f,
                      key=f["scopeiq_key"][:40], actor=actor)
    for gap in model.elicitation_register:
        save_artifact(s, project, ArtifactKind.gap, {
            "title": gap.get("question") or gap.get("element") or "Open question",
            "category": gap.get("element_key") or gap.get("id"),
            "traceability_id": gap.get("id"), "status": gap.get("status"),
            "effort_source": "scopeiq",
        }, key=str(gap.get("element_key") or gap.get("id"))[:40], actor=actor)
    est_art = save_artifact(s, project, ArtifactKind.estimate, estimate, actor=actor)

    problems = [{"title": "Scope imported from ScopeIQ",
                 "detail": f"{len(features)} feature(s), estimability: "
                           f"{(model.completeness or {}).get('estimability_verdict', 'see ScopeIQ')}. "
                           f"{provenance['label']}."}]
    open_questions = [g.get("question") for g in model.elicitation_register
                      if g.get("question")]
    md = planning.render_proposal_markdown(ctx={
        "client_name": project.client_name,
        "executive_summary": "Scope and effort were analysed in ScopeIQ and imported "
                             "without re-estimation; pricing below applies commercial "
                             "rate/discount to the imported range at a recorded quote point.",
        "problems": problems,
        "solutions": [{"solution": "Imported ScopeIQ scope", "addresses": []}],
        "features": features, "estimate": estimate,
        "open_questions": open_questions,
    })
    proposal = save_artifact(s, project, ArtifactKind.proposal, {
        "markdown": md, "brand": {"primary_color": (project.brand or {}).get(
            "primary_color", "#1f4e79")},
        "generator": {"provider": "scopeiq-import", "model": None,
                      "generated_at": datetime.now(timezone.utc).isoformat()},
        "effort_source": "scopeiq",
        "estimate_snapshot": estimate,
        "provenance": provenance,
        "import_diff": diff,
        "tokens": 0,
    }, confidence=0.6, actor=actor)
    if commercial.valid_days:
        project.valid_until = datetime.now(timezone.utc) + timedelta(
            days=commercial.valid_days)
    lifecycle.on_proposal_changed(s, project, actor)
    record(s, project.id, actor, "scopeiq.imported", {
        "schema_version": raw.get("schema_version"), "model_hash": model_hash,
        "estimate_version": est_art.version, "proposal_version": proposal.version,
        "quote_point": commercial.quote_point, "diff": diff})
    return {
        "effort_source": "scopeiq",
        "estimate": estimate,
        "estimate_version": est_art.version,
        "proposal_version": proposal.version,
        "proposal_artifact_id": proposal.id,
        "diff": diff,
        "provenance": provenance,
        "traceability": {"ids_preserved": len(ids), "features": len(features),
                         "open_questions": len(open_questions)},
        "valid_until": project.valid_until.isoformat() if project.valid_until else None,
    }
