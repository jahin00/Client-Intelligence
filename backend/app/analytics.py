"""Proposal analytics, computed from the projects/artifacts already stored.

Definitions (kept explicit because these numbers are only useful if the
reader knows exactly what was counted):

  * Universe: non-archived projects (archived excluded unless requested).
  * proposals_created: projects with at least one proposal artifact version.
    proposal_versions: total proposal artifact rows across those projects.
  * sent / viewed / accepted: a project counts when its timestamp exists OR
    its current stage proves it got there (sent/viewed/revision/accepted/
    handover for sent; accepted/handover for accepted). Viewed is stricter:
    only first_viewed_at or stage == viewed counts, because a proposal can be
    accepted without the portal ever being opened. Legacy rows (stage known,
    timestamp NULL) therefore count in the funnel but are reported in
    `coverage` so nobody mistakes them for timed data.
  * rejected: current stage == rejected (a reopened project no longer counts;
    its rejection remains in the lifecycle event history). Rejected is
    reopenable, so it is NOT decided-against for win rate.
  * win_rate = accepted / (accepted + lost); None when nothing is decided.
    Open and rejected deals are excluded and reported as open_excluded.
  * Unit is the deal (project), never the proposal version: re-sends,
    revisions and repeat portal views count once per deal.
  * Every rate in `metrics` carries numerator, denominator, open_excluded,
    definition_id and definition text (see docs/METRIC_DICTIONARY.md).
  * Cohorts group deals by first-sent month (`cohorts_by_sent_month`) and by
    lead-created month (`cohorts_by_lead_month`); a deal sent in January and
    accepted in February belongs to the January sent cohort.
  * sent_value prices each sent deal from the estimate snapshot embedded in
    the exact proposal version that was sent (cost_working, else the
    low/high midpoint), never from a later estimate. Sent deals without a
    sent-version snapshot are counted unvalued, not priced from newer data.
  * time_in_stage uses append-only lifecycle events: median days over
    completed visits, with currently-open visits counted separately and
    never averaged in. Legacy deals without events contribute no visits.
  * time_to_acceptance: first sent_at -> accepted_at in days, only for
    projects that have both timestamps. Rows with accepted before sent
    (clock or data errors) are excluded and counted in
    `invalid_date_order`, never silently averaged in.
  * revisions: entries into the revision stage (Project.revision_count,
    recorded when a new proposal version is created after sending).
    Draft versions created before the first send are not revisions; they show
    up in proposal_versions instead.
  * pipeline value: latest estimate per open-stage project; value is the
    midpoint of cost_low/cost_high, with low/high sums alongside. Grouped by
    estimate currency; a single headline total is only reported when every
    valued project shares one currency. Projects without an estimate are
    counted in coverage, not valued at zero.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .lifecycle import OPEN_STAGES, STAGES
from .models import Artifact, ArtifactKind, LifecycleEvent, Project, ProjectStatus

_SENT_OR_BEYOND = {"sent", "viewed", "revision", "accepted", "handover", "lost"}
_ACCEPTED_OR_BEYOND = {"accepted", "handover"}

# Metric dictionary: definition_id -> (unit, definition). The API returns
# these verbatim with every metric so a percentage never travels without
# its denominator. Mirrored in docs/METRIC_DICTIONARY.md.
METRIC_DEFINITIONS: dict[str, tuple[str, str]] = {
    "win_rate": ("ratio", "Accepted deals / (accepted + lost deals). Open and "
                          "rejected (reopenable) deals are excluded, counted "
                          "in open_excluded. Unit: deal."),
    "sent_to_accepted": ("ratio", "Accepted deals / deals ever sent. Sent deals "
                                   "still open are in the denominator and "
                                   "counted in open_excluded. Unit: deal."),
    "view_rate": ("ratio", "Sent deals whose portal was opened at least once / "
                            "deals ever sent. Repeat views count once; a view "
                            "is portal-opened, not evidence of reading."),
    "revision_rate": ("ratio", "Sent deals that entered revision at least once / "
                                "deals ever sent. Repeat revision rounds count "
                                "once per deal."),
    "proposal_to_sent": ("ratio", "Deals ever sent / deals with at least one "
                                   "proposal version. Unit: deal, not version."),
    "stage_conversion": ("ratio", "Deals that reached the later stage / deals "
                                   "that reached the earlier stage, from "
                                   "lifecycle events plus current-stage and "
                                   "timestamp evidence. Legacy deals without "
                                   "events do not get inferred intermediate "
                                   "stages."),
    "sent_value": ("currency", "Sum over sent deals of the estimate snapshot "
                                "embedded in the exact proposal version sent "
                                "(cost_working, else low/high midpoint), by "
                                "currency. Sent deals without a sent-version "
                                "snapshot are unvalued, never priced from a "
                                "later estimate."),
    "time_in_stage": ("days", "Median days per completed visit to a stage, "
                               "from lifecycle events. Visits still open are "
                               "counted separately and excluded from the "
                               "median."),
    "time_to_acceptance": ("days", "First sent_at to accepted_at in days, "
                                    "accepted deals with both timestamps and "
                                    "valid date order only."),
}


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; everything stored is UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _latest_estimates(s: Session, project_ids: set[str]) -> dict[str, dict]:
    rows = s.scalars(select(Artifact).where(Artifact.kind == ArtifactKind.estimate)).all()
    best: dict[str, Artifact] = {}
    for r in rows:
        if r.project_id not in project_ids:
            continue
        if r.project_id not in best or r.version > best[r.project_id].version:
            best[r.project_id] = r
    return {pid: (a.payload or {}) for pid, a in best.items()}


def _value_block(projects: list[Project], estimates: dict[str, dict]) -> dict:
    by_currency: dict[str, dict] = defaultdict(
        lambda: {"projects": 0, "low": 0.0, "midpoint": 0.0, "high": 0.0})
    valued = 0
    for p in projects:
        est = estimates.get(p.id)
        if not est or est.get("cost_low") is None or est.get("cost_high") is None:
            continue
        low, high = float(est["cost_low"]), float(est["cost_high"])
        bucket = by_currency[est.get("currency") or "USD"]
        bucket["projects"] += 1
        bucket["low"] += low
        bucket["high"] += high
        bucket["midpoint"] += (low + high) / 2
        valued += 1
    currencies = {
        cur: {"projects": b["projects"], "low": round(b["low"], 2),
              "midpoint": round(b["midpoint"], 2), "high": round(b["high"], 2)}
        for cur, b in sorted(by_currency.items())
    }
    single = next(iter(currencies.values())) if len(currencies) == 1 else None
    return {
        "projects_total": len(projects),
        "projects_with_estimate": valued,
        "projects_without_estimate": len(projects) - valued,
        "by_currency": currencies,
        # Headline total only when it is not mixing currencies.
        "midpoint_total": single["midpoint"] if single else None,
        "currency": next(iter(currencies)) if single else None,
    }


def _metric(definition_id: str, numerator: int, denominator: int,
            open_excluded: int, value: float | None = None) -> dict:
    unit, definition = METRIC_DEFINITIONS[definition_id]
    return {
        "definition_id": definition_id,
        "definition": definition,
        "unit": unit,
        "numerator": numerator,
        "denominator": denominator,
        "open_excluded": open_excluded,
        "value": _ratio(numerator, denominator) if value is None else value,
    }


def _month(dt: datetime | None) -> str:
    dt = _aware(dt)
    return dt.strftime("%Y-%m") if dt else "unknown"


def _sent_value_block(sent_projects: list[Project],
                      proposal_by_id: dict[str, Artifact]) -> dict:
    """Price sent deals from the sent version's embedded estimate snapshot."""
    by_currency: dict[str, dict] = defaultdict(
        lambda: {"deals": 0, "total": 0.0, "low": 0.0, "high": 0.0})
    valued = 0
    for p in sent_projects:
        art = proposal_by_id.get(p.sent_proposal_artifact_id or "")
        snap = ((art.payload or {}).get("estimate_snapshot") or {}) if art else {}
        if snap.get("cost_low") is None or snap.get("cost_high") is None:
            continue  # unvalued: never substitute a later estimate
        low, high = float(snap["cost_low"]), float(snap["cost_high"])
        working = snap.get("cost_working")
        amount = float(working) if working is not None else (low + high) / 2
        bucket = by_currency[snap.get("currency") or "USD"]
        bucket["deals"] += 1
        bucket["total"] += amount
        bucket["low"] += low
        bucket["high"] += high
        valued += 1
    currencies = {
        cur: {"deals": b["deals"], "total": round(b["total"], 2),
              "low": round(b["low"], 2), "high": round(b["high"], 2)}
        for cur, b in sorted(by_currency.items())
    }
    single = next(iter(currencies.values())) if len(currencies) == 1 else None
    unit, definition = METRIC_DEFINITIONS["sent_value"]
    return {
        "definition_id": "sent_value", "definition": definition, "unit": unit,
        "numerator": valued, "denominator": len(sent_projects),
        "open_excluded": 0, "unvalued_sent_deals": len(sent_projects) - valued,
        "by_currency": currencies,
        "total": single["total"] if single else None,
        "currency": next(iter(currencies)) if single else None,
    }


def compute(s: Session, include_archived: bool = False) -> dict:
    q = select(Project)
    if not include_archived:
        q = q.where(Project.archived.is_(False))
    projects = list(s.scalars(q).all())
    ids = {p.id for p in projects}

    proposal_rows = [a for a in s.scalars(
        select(Artifact).where(Artifact.kind == ArtifactKind.proposal)).all()
        if a.project_id in ids]
    proposals_by_project = Counter(a.project_id for a in proposal_rows)
    proposal_by_id = {a.id: a for a in proposal_rows}
    estimates = _latest_estimates(s, ids)

    events_by_project: dict[str, list[LifecycleEvent]] = defaultdict(list)
    for e in s.scalars(select(LifecycleEvent).order_by(LifecycleEvent.at)).all():
        if e.project_id in ids:
            events_by_project[e.project_id].append(e)

    def stage(p: Project) -> str:
        return p.lifecycle_stage or "lead"

    by_stage = {st: 0 for st in STAGES}
    for p in projects:
        by_stage[stage(p)] = by_stage.get(stage(p), 0) + 1

    def reached(p: Project) -> set[str]:
        """Stages with evidence: events, current stage, milestone timestamps.
        Intermediate stages are never inferred for legacy deals."""
        stages = {e.to_stage for e in events_by_project.get(p.id, [])}
        stages.add(stage(p))
        stages.add("lead")
        if p.sent_at:
            stages.add("sent")
        if p.first_viewed_at:
            stages.add("viewed")
        if p.accepted_at:
            stages.add("accepted")
        if p.lost_at or stage(p) == "lost":
            stages.add("lost")
        return stages

    reached_by_id = {p.id: reached(p) for p in projects}
    sent = [p for p in projects if "sent" in reached_by_id[p.id]
            or stage(p) in (_SENT_OR_BEYOND - {"lost"})]
    viewed = [p for p in projects if p.first_viewed_at or (p.view_count or 0) > 0
              or "viewed" in reached_by_id[p.id]]
    accepted = [p for p in projects
                if p.accepted_at or stage(p) in _ACCEPTED_OR_BEYOND or p.status == ProjectStatus.won]
    # Lost is the terminal decided-against outcome. Rejected is reopenable
    # and reported separately; it does not enter the win-rate denominator.
    lost = [p for p in projects if stage(p) == "lost"]
    rejected = [p for p in projects if stage(p) == "rejected"]
    revised = [p for p in sent if (p.revision_count or 0) > 0
               or "revision" in reached_by_id[p.id]]
    open_deals = [p for p in projects if stage(p) in OPEN_STAGES]

    durations: list[float] = []
    invalid_date_order = 0
    for p in accepted:
        sent_at, accepted_at = _aware(p.sent_at), _aware(p.accepted_at)
        if sent_at and accepted_at:
            days = (accepted_at - sent_at).total_seconds() / 86400
            if days < 0:
                invalid_date_order += 1
            else:
                durations.append(days)

    total_revisions = sum(p.revision_count or 0 for p in projects)
    projects_with_revisions = sum(1 for p in projects if (p.revision_count or 0) > 0)

    open_projects = open_deals
    won_projects = [p for p in projects if stage(p) in _ACCEPTED_OR_BEYOND]
    lost_projects = [p for p in projects if stage(p) in ("rejected", "lost")]

    accepted_ids = {p.id for p in accepted}
    lost_ids = {p.id for p in lost}
    sent_ids = {p.id for p in sent}
    decided = len(accepted) + len(lost)
    metrics = {
        "win_rate": _metric("win_rate", len(accepted), decided,
                            len(projects) - decided),
        "sent_to_accepted": _metric(
            "sent_to_accepted", len(accepted_ids & sent_ids), len(sent),
            sum(1 for p in sent if stage(p) in OPEN_STAGES)),
        "view_rate": _metric("view_rate", len(viewed), len(sent),
                             sum(1 for p in sent if stage(p) in OPEN_STAGES)),
        "revision_rate": _metric("revision_rate", len(revised), len(sent),
                                 sum(1 for p in sent if stage(p) in OPEN_STAGES)),
        "proposal_to_sent": _metric(
            "proposal_to_sent", len(sent), len(proposals_by_project),
            sum(1 for p in open_deals if p.id in proposals_by_project)),
    }

    funnel_stages = ("lead", "qualified", "discovery", "proposal_draft",
                     "internal_review", "sent", "viewed", "accepted", "handover")
    reached_counts = {st: sum(1 for p in projects if st in reached_by_id[p.id])
                      for st in STAGES}
    stage_conversion = []
    for earlier, later in zip(funnel_stages, funnel_stages[1:]):
        both = sum(1 for p in projects
                   if earlier in reached_by_id[p.id] and later in reached_by_id[p.id])
        m = _metric("stage_conversion", both, reached_counts[earlier],
                    sum(1 for p in open_deals if earlier in reached_by_id[p.id]
                        and later not in reached_by_id[p.id]))
        stage_conversion.append({"from_stage": earlier, "to_stage": later, **m})

    # Time in stage from events: completed visits only in the median.
    visits: dict[str, list[float]] = defaultdict(list)
    open_visits: Counter = Counter()
    for p in projects:
        evts = events_by_project.get(p.id, [])
        for i, e in enumerate(evts):
            if i + 1 < len(evts):
                days = (_aware(evts[i + 1].at) - _aware(e.at)).total_seconds() / 86400
                if days >= 0:
                    visits[e.to_stage].append(days)
            elif e.to_stage == stage(p):
                open_visits[e.to_stage] += 1
    time_in_stage = {
        st: {
            "definition_id": "time_in_stage",
            "definition": METRIC_DEFINITIONS["time_in_stage"][1],
            "unit": "days",
            "median_days": (round(statistics.median(visits[st]), 2)
                            if visits.get(st) else None),
            "completed_visits": len(visits.get(st, [])),
            "open_visits": open_visits.get(st, 0),
        } for st in STAGES
    }

    def cohort_block(key_of) -> list[dict]:
        groups: dict[str, list[Project]] = defaultdict(list)
        for p in projects:
            groups[key_of(p)].append(p)
        rows = []
        for cohort in sorted(groups, key=lambda c: (c == "unknown", c)):
            members = groups[cohort]
            m_sent = [p for p in members if p.id in sent_ids]
            m_acc = [p for p in members if p.id in accepted_ids]
            m_lost = [p for p in members if p.id in lost_ids]
            m_open = [p for p in members if stage(p) in OPEN_STAGES]
            rows.append({
                "cohort": cohort,
                "deals": len(members),
                "sent": len(m_sent),
                "accepted": len(m_acc),
                "lost": len(m_lost),
                "open": len(m_open),
                "win_rate": _metric("win_rate", len(m_acc),
                                    len(m_acc) + len(m_lost),
                                    len(members) - len(m_acc) - len(m_lost)),
                "sent_to_accepted": _metric(
                    "sent_to_accepted",
                    sum(1 for p in m_acc if p.id in sent_ids), len(m_sent),
                    sum(1 for p in m_sent if stage(p) in OPEN_STAGES)),
            })
        return rows

    def first_sent_at(p: Project) -> datetime | None:
        if p.sent_at:
            return p.sent_at
        sent_events = [e.at for e in events_by_project.get(p.id, [])
                       if e.to_stage == "sent"]
        return min(sent_events) if sent_events else None

    cohorts_by_sent = [r for r in cohort_block(
        lambda p: _month(first_sent_at(p)) if p.id in sent_ids else "not_sent")
        if r["cohort"] != "not_sent"]
    cohorts_by_lead = cohort_block(lambda p: _month(p.created_at))

    demo_deals = sum(1 for p in projects if getattr(p, "is_demo", False))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "include_archived": include_archived,
        "projects_total": len(projects),
        # Seeded sample deals inside the universe: the UI banners the
        # analytics as containing synthetic data when this is non-zero.
        "demo_deals": demo_deals,
        "synthetic_demo_data": demo_deals > 0,
        "by_stage": by_stage,
        "funnel": {
            "proposals_created": len(proposals_by_project),
            "proposal_versions": len(proposal_rows),
            "sent": len(sent),
            "viewed": len(viewed),
            "accepted": len(accepted),
            "rejected": len(rejected),  # reopenable; not in win denominator
            "lost": len(lost),
            "handover": by_stage.get("handover", 0),
        },
        "rates": {
            "win_rate": metrics["win_rate"]["value"],
            "sent_to_accepted": metrics["sent_to_accepted"]["value"],
            "sent_to_viewed": metrics["view_rate"]["value"],
            "revision_rate": metrics["revision_rate"]["value"],
            "proposal_to_sent": metrics["proposal_to_sent"]["value"],
        },
        "metrics": metrics,
        "metric_dictionary": {
            k: {"definition_id": k, "unit": v[0], "definition": v[1]}
            for k, v in METRIC_DEFINITIONS.items()
        },
        "reached_stage_deals": reached_counts,
        "stage_conversion": stage_conversion,
        "time_in_stage": time_in_stage,
        "cohorts_by_sent_month": cohorts_by_sent,
        "cohorts_by_lead_month": cohorts_by_lead,
        "sent_value": _sent_value_block(sent, proposal_by_id),
        "time_to_acceptance_days": {
            "mean": round(statistics.fmean(durations), 2) if durations else None,
            "median": round(statistics.median(durations), 2) if durations else None,
            "min": round(min(durations), 2) if durations else None,
            "max": round(max(durations), 2) if durations else None,
            "n": len(durations),
            "accepted_total": len(accepted),
            "invalid_date_order": invalid_date_order,
        },
        "revisions": {
            "total_revision_rounds": total_revisions,
            "projects_with_revisions": projects_with_revisions,
            "avg_revisions_per_sent": round(total_revisions / len(sent), 2) if sent else None,
            "avg_proposal_versions_per_proposal": (
                round(len(proposal_rows) / len(proposals_by_project), 2)
                if proposals_by_project else None),
            "total_portal_views": sum(p.view_count or 0 for p in projects),
        },
        "pipeline_value_open": _value_block(open_projects, estimates),
        "value_won": _value_block(won_projects, estimates),
        "value_lost": _value_block(lost_projects, estimates),
        "coverage": {
            "sent_with_sent_at": sum(1 for p in sent if p.sent_at),
            "sent_total": len(sent),
            "viewed_with_first_viewed_at": sum(1 for p in viewed if p.first_viewed_at),
            "viewed_total": len(viewed),
            "accepted_with_accepted_at": sum(1 for p in accepted if p.accepted_at),
            "accepted_total": len(accepted),
            "deals_with_lifecycle_events": sum(
                1 for p in projects if events_by_project.get(p.id)),
            "deals_total": len(projects),
            "note": ("Counts use current stage plus timestamps. Projects that reached a stage "
                     "before lifecycle tracking existed have NULL timestamps: they count in the "
                     "funnel but not in timed averages. The *_with_* fields show how much of "
                     "each count is backed by a recorded timestamp."),
        },
    }
