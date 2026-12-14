"""Client-to-proposal lifecycle.

Stages (the client journey, distinct from the legacy pipeline `status`):

    lead -> qualified -> discovery -> proposal_draft -> internal_review
         -> sent -> viewed -> revision -> internal_review -> sent ...
         -> accepted -> handover        (rejected is reachable from any
                                          open stage; rejected -> lead reopens;
                                          lost, with a required reason, is a
                                          terminal outcome from any stage
                                          past lead)

`viewed` is kept as a stage for backward compatibility, but semantically it
is an event (portal opened, first_viewed_at), not evidence the client read
the proposal. `lost` is terminal: a revived deal starts as a new lead, so
win-rate denominators are not rewritten.

`Project.status` (draft/analyzing/needs_review/approved/sent/won/lost) is kept
for backward compatibility with the existing UI and databases. Lifecycle
transitions mirror the stages that have a legacy equivalent (sent/viewed/
revision -> sent, accepted/handover -> won, rejected -> lost) so existing
counts keep working; early stages leave `status` to the pipeline.

Rules enforced here:
  * Manual transitions must follow TRANSITIONS; illegal jumps raise
    LifecycleError (the API returns 409 with the allowed next stages).
  * System actions (analysis, proposal generation, approval, sharing, portal
    views, proposal edits) move the stage forward only, via advance_to() /
    on_proposal_changed(), so re-running analysis on a sent proposal (the
    scheduled re-audit does exactly this) never regresses the client journey.
  * sent_at / first_viewed_at record the FIRST send/view; last_sent_at /
    last_viewed_at / view_count track repeats. Legacy rows keep NULL
    timestamps: nothing here invents dates for work done before this module
    existed. Analytics reports that coverage gap instead.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import record
from .models import LifecycleEvent, Project, ProjectStatus

STAGES = (
    "lead", "qualified", "discovery", "proposal_draft", "internal_review",
    "sent", "viewed", "revision", "accepted", "rejected", "lost", "handover",
)

# Main-chain order for forward-only system advances. `rejected`/`lost` are
# off-chain terminal outcomes, not steps towards handover.
_CHAIN = (
    "lead", "qualified", "discovery", "proposal_draft", "internal_review",
    "sent", "viewed", "revision", "accepted", "handover",
)
_RANK = {stage: i for i, stage in enumerate(_CHAIN)}

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "lead": ("qualified", "rejected"),
    "qualified": ("discovery", "rejected", "lost"),
    "discovery": ("proposal_draft", "rejected", "lost"),
    "proposal_draft": ("internal_review", "discovery", "rejected", "lost"),
    "internal_review": ("sent", "proposal_draft", "rejected", "lost"),
    "sent": ("viewed", "revision", "accepted", "rejected", "lost"),
    "viewed": ("revision", "accepted", "rejected", "lost"),
    "revision": ("internal_review", "proposal_draft", "rejected", "lost"),
    "accepted": ("handover",),
    "rejected": ("lead",),  # reopen a rejected lead
    "lost": (),  # terminal; a revived deal is a new lead
    "handover": (),  # terminal
}

OPEN_STAGES = ("lead", "qualified", "discovery", "proposal_draft",
               "internal_review", "sent", "viewed", "revision")

# Legacy pipeline status -> lifecycle stage, used only to backfill rows that
# predate the lifecycle columns. `approved` means internal review passed and
# the proposal is waiting to be sent, which is still internal_review here;
# the proposal artifact's own status distinguishes "in review" from "approved".
LEGACY_STATUS_TO_STAGE = {
    ProjectStatus.draft: "lead",
    ProjectStatus.analyzing: "discovery",
    ProjectStatus.needs_review: "internal_review",
    ProjectStatus.approved: "internal_review",
    ProjectStatus.sent: "sent",
    ProjectStatus.won: "accepted",
    ProjectStatus.lost: "rejected",
}

# Lifecycle stage -> legacy status mirror. Stages not listed leave `status`
# alone (the pipeline owns draft/analyzing/needs_review/approved).
_STAGE_TO_LEGACY_STATUS = {
    "sent": ProjectStatus.sent,
    "viewed": ProjectStatus.sent,
    "revision": ProjectStatus.sent,
    "accepted": ProjectStatus.won,
    "handover": ProjectStatus.won,
    "rejected": ProjectStatus.lost,
    "lost": ProjectStatus.lost,
}


class LifecycleError(RuntimeError):
    """Raised for an illegal stage transition. Carries the allowed next stages."""

    def __init__(self, from_stage: str, to_stage: str, message: str | None = None):
        self.from_stage = from_stage
        self.to_stage = to_stage
        self.allowed = list(TRANSITIONS.get(from_stage, ()))
        super().__init__(message or (
            f"Cannot move from '{from_stage}' to '{to_stage}'. "
            f"Allowed next stages: {', '.join(self.allowed) or 'none (terminal)'}."
        ))


def allowed_transitions(stage: str) -> list[str]:
    return list(TRANSITIONS.get(stage, ()))


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def transition(s: Session, project: Project, to_stage: str, actor: str, note: str = "",
               *, now: datetime | None = None, _system: bool = False) -> LifecycleEvent | None:
    """Move a project to `to_stage`, validating the jump unless `_system`.

    Returns the recorded event, or None for a same-stage no-op (idempotent:
    no duplicate event, no timestamp churn). Caller commits.
    """
    if to_stage not in STAGES:
        raise LifecycleError(project.lifecycle_stage or "lead", to_stage)
    from_stage = project.lifecycle_stage or "lead"
    if from_stage == to_stage:
        return None
    if not _system and to_stage not in TRANSITIONS.get(from_stage, ()):
        raise LifecycleError(from_stage, to_stage)

    at = _now(now)
    if to_stage == "lost" and not (note or "").strip():
        raise LifecycleError(from_stage, to_stage,
                             "Moving to 'lost' requires a reason (note).")
    if to_stage == "accepted" and project.valid_until is not None:
        valid_until = project.valid_until
        if valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=timezone.utc)
        if at > valid_until:
            raise LifecycleError(
                from_stage, to_stage,
                f"Proposal expired on {valid_until.date().isoformat()} "
                "(valid_until); it cannot be accepted. Re-issue a new version.")
    project.lifecycle_stage = to_stage
    project.stage_changed_at = at
    if to_stage == "sent":
        project.sent_at = project.sent_at or at  # first send anchors time-to-acceptance
        project.last_sent_at = at
    elif to_stage == "viewed":
        project.first_viewed_at = project.first_viewed_at or at
        project.last_viewed_at = at
    elif to_stage == "revision":
        project.revision_count = (project.revision_count or 0) + 1
    elif to_stage == "accepted":
        project.accepted_at = project.accepted_at or at
    elif to_stage == "rejected":
        project.rejected_at = at
    elif to_stage == "lost":
        project.lost_at = at
        project.lost_reason = note.strip()
    elif to_stage == "lead" and from_stage == "rejected":
        project.rejected_at = None  # reopened; the rejection stays in the event history
        project.status = ProjectStatus.draft

    legacy = _STAGE_TO_LEGACY_STATUS.get(to_stage)
    if legacy is not None:
        project.status = legacy

    event = LifecycleEvent(project_id=project.id, from_stage=from_stage, to_stage=to_stage,
                           actor=actor, note=note, at=at)
    s.add(event)
    record(s, project.id, actor, "lifecycle.transition",
           {"from": from_stage, "to": to_stage, "note": note})
    return event


def advance_to(s: Session, project: Project, to_stage: str, actor: str, note: str = "",
               *, now: datetime | None = None) -> LifecycleEvent | None:
    """Forward-only move for system actions. Never regresses, never revives a
    rejected project, and skips adjacency (e.g. sharing a legacy project whose
    stage was backfilled as `lead` still lands on `sent`, because it was sent)."""
    current = project.lifecycle_stage or "lead"
    if current in ("rejected", "lost") or to_stage not in _RANK or current not in _RANK:
        return None
    if _RANK[to_stage] <= _RANK[current]:
        return None
    return transition(s, project, to_stage, actor, note, now=now, _system=True)


def on_proposal_changed(s: Session, project: Project, actor: str,
                        *, now: datetime | None = None) -> LifecycleEvent | None:
    """A new proposal version was created (generated or human-edited).

    After the client has seen a proposal this is a revision; during internal
    review it invalidates the review and returns to draft; earlier it simply
    means a draft now exists. Accepted/handover/rejected projects keep their
    stage: editing a won proposal does not un-win it.
    """
    current = project.lifecycle_stage or "lead"
    if current in ("sent", "viewed"):
        return transition(s, project, "revision", actor,
                          "New proposal version after sending", now=now, _system=True)
    if current == "internal_review":
        return transition(s, project, "proposal_draft", actor,
                          "New proposal version; internal review restarted", now=now, _system=True)
    if current in ("lead", "qualified", "discovery"):
        return advance_to(s, project, "proposal_draft", actor, "Proposal draft created", now=now)
    return None


def record_portal_view(s: Session, project: Project, *, now: datetime | None = None) -> None:
    """The client opened the share link (portal-opened event, not evidence
    the proposal was read). Counts every view; only the first view moves
    sent -> viewed. Honest limit: with no sign-in, the owner opening their
    own share link also counts as a view."""
    at = _now(now)
    project.view_count = (project.view_count or 0) + 1
    project.first_viewed_at = project.first_viewed_at or at
    project.last_viewed_at = at
    if (project.lifecycle_stage or "lead") == "sent":
        transition(s, project, "viewed", "system:portal",
                   "Portal opened via share link (not evidence of reading)",
                   now=at, _system=True)
    record(s, project.id, "system:portal", "portal.viewed", {"view_count": project.view_count})


def backfill_legacy_stages(s: Session) -> int:
    """Give pre-lifecycle rows the stage their legacy status implies.

    Only touches rows still at the column default (`lead`/NULL) whose status
    says they got further, so it is idempotent and safe to run on every
    startup. Timestamps are deliberately NOT backfilled: when a legacy
    proposal was sent or viewed is unknown, and analytics says so.
    Returns how many rows were updated. Caller commits.
    """
    rows = s.scalars(select(Project).where(
        Project.lifecycle_stage.is_(None) | (Project.lifecycle_stage == "lead"))).all()
    updated = 0
    for p in rows:
        stage = LEGACY_STATUS_TO_STAGE.get(p.status, "lead")
        if stage != (p.lifecycle_stage or "lead"):
            p.lifecycle_stage = stage
            updated += 1
        elif p.lifecycle_stage is None:
            p.lifecycle_stage = "lead"
            updated += 1
    return updated
