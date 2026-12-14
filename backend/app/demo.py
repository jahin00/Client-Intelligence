"""A finished demo project, seeded once on startup.

New users otherwise open the app to an empty project list and cannot see what
the platform produces. The demo is one coherent sample case (a dental clinic
in Dhaka wanting a website with online booking) run through the real pipeline
— analysis, design, estimate and a draft proposal — so every screen has real
output to show, including the approval gate: the proposal is left unapproved
on purpose, so the review-and-approve step can be tried on it.

Seeding is idempotent (it runs only when no project carries the demo name)
and can be turned off with CIP_SEED_DEMO=0. The demo is clearly labelled as a
sample; it is not a real client's data.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import governance, ingestion, lifecycle, pipeline, planning
from .audit import record
from .models import (ApprovalEvent, Artifact, ArtifactKind, ArtifactStatus,
                     AuditEvent, LifecycleEvent, Project, ProjectStatus,
                     RateCard, Source)

DEMO_NAME = "Demo — Northgate Dental Studio (sample project)"

DEMO_BRIEF = """Client brief — website redesign and online booking system
Client: Northgate Dental Studio, Dhanmondi, Dhaka
Prepared by: Dr. Farhana Rahman, Owner and Lead Dentist

Background: The clinic has operated since 2016 with 4 dentists, 6 treatment rooms and about 1,850 active patients.
Patient records are kept in an Excel register and appointments are booked by phone into a paper diary.
The current website was built in 2019, is not mobile friendly, and has no online booking.

Problems: About 18% of booked appointments end as no-shows, 809 of 4,478 appointments between January and October 2026.
Patients call outside working hours and cannot book an appointment.
The front desk spends roughly 2 hours a day confirming appointments by phone.
Treatment prices are not published anywhere, so patients must call to ask about fees.

Goals and requirements:
The clinic needs online booking so patients can book, reschedule and cancel appointments at any time.
Patients must receive automatic SMS and WhatsApp reminders before each appointment.
The new system should reduce the no-show rate from about 18% to below 10% within six months of launch.
The patient register must be migrated from Excel into the new system without losing history.
The front desk needs an admin panel to manage bookings without the paper diary.
The website must publish treatment prices and dentist profiles in English and Bangla.
Patients should be able to pay an advance by mobile banking or card.

Scope: A mobile-first website of about 12 pages, online booking with dentist-wise schedules, reminders, advance payment, data migration, and an admin panel.

Budget and timeline: The approved budget is USD 12,000 and the clinic expects the estimate to stay inside it.
The clinic wants to launch on 1 February 2027, with an 8-week delivery window starting early December 2026.

Success measures: The goal is online bookings reaching at least 40% of all bookings within three months of launch.
A second goal is a no-show rate below 10% and front-desk confirmation calls reduced by half."""

DEMO_SITE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><title>Northgate Dental Studio — Dhanmondi</title></head>
<body>
<h1>Northgate Dental Studio</h1>
<p>Family dental care in Dhanmondi, Dhaka since 2016. Call 01712-345678 to book.</p>
<img src="clinic-front.jpg">
<img src="treatment-room.jpg">
<h2>Our services</h2>
<p>Scaling, filling, root canal, crowns, braces, whitening.</p>
<h2>Opening hours</h2>
<p>Saturday to Thursday, 10 AM to 8 PM. Friday closed.</p>
</body>
</html>"""


def seed_demo_project(s: Session) -> Project | None:
    """Create the demo project and run the full pipeline on it.

    Returns the new project, or None when the demo already exists.
    """
    existing = s.scalar(select(Project).where(Project.name == DEMO_NAME))
    if existing is not None:
        # Upgrade pre-Phase-4 demo rows: flag synthetic, park in internal
        # review (unapproved, so Send demonstrates the 409 gate), and make
        # sure the companion demo deals exist.
        existing.is_demo = True
        if (existing.lifecycle_stage or "lead") == "proposal_draft":
            lifecycle.transition(s, existing, "internal_review", "system:demo",
                                 "Demo: awaiting internal approval (Send is gated)")
        seed_demo_deals(s)
        s.commit()
        return None

    project = Project(
        name=DEMO_NAME,
        client_name="Northgate Dental Studio",
        industry="Healthcare",
        brief=DEMO_BRIEF,
        status=ProjectStatus.draft,
        is_demo=True,
    )
    s.add(project)
    s.flush()

    for filename, text, content_type in (
        ("client-brief.txt", DEMO_BRIEF, "text/plain"),
        ("current-website.html", DEMO_SITE_HTML, "text/html"),
    ):
        data = text.encode("utf-8")
        extracted = ingestion.extract_file(filename, data)
        s.add(Source(
            project_id=project.id, kind="file", name=filename, content_type=content_type,
            sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
            extracted_text=extracted.text, meta=extracted.meta,
        ))
    s.flush()

    pipeline.run_analysis(s, project)
    rates = {r.role: r.hourly_rate for r in s.scalars(select(RateCard)).all()} or dict(planning.DEFAULT_RATES)
    pipeline.run_design(s, project, rates)
    pipeline.run_proposal(s, project)
    # Park in internal review with the proposal still unapproved: clicking
    # Send on the deal board demonstrates the 409 approval gate live.
    lifecycle.transition(s, project, "internal_review", "system:demo",
                         "Demo: awaiting internal approval (Send is gated)")
    record(s, project.id, "system:demo", "demo.seeded", {"client": project.client_name})
    seed_demo_deals(s)
    s.commit()
    return project


# Companion synthetic deals so the board/analytics show every outcome.
# All are flagged is_demo and bannered synthetic in the UI; their numbers
# must never be quoted as real results.
DEMO_DEALS = (
    "Demo — Harbor Legal (sample lead)",
    "Demo — Brightpath Tutoring (sample accepted)",
    "Demo — Cedar Retail Group (sample lost)",
)


def _demo_project(s: Session, name: str, client: str, industry: str, brief: str) -> Project:
    p = Project(name=name, client_name=client, industry=industry, brief=brief,
                status=ProjectStatus.draft, is_demo=True)
    s.add(p)
    s.flush()
    s.add(LifecycleEvent(project_id=p.id, from_stage=None, to_stage="lead",
                         actor="system:demo", note="Synthetic demo deal seeded"))
    return p


def _walk(s: Session, p: Project, stages: list[str], start_days_ago: int,
          note: str = "") -> None:
    """Walk valid transitions with backdated timestamps (one per day)."""
    from datetime import datetime, timedelta, timezone

    base = datetime.now(timezone.utc) - timedelta(days=start_days_ago)
    for i, stage in enumerate(stages):
        # Artifact creation/approval may already have advanced the stage
        # past some walk steps (approval lands in internal_review).
        chain = lifecycle.STAGES
        if chain.index(p.lifecycle_stage or "lead") >= chain.index(stage):
            continue
        lifecycle.transition(s, p, stage, "system:demo",
                             note if stage == stages[-1] else "Synthetic demo history",
                             now=base + timedelta(days=i))


def seed_demo_deals(s: Session) -> list[Project]:
    """Seed lead / accepted / lost demo deals once. Caller commits."""
    from datetime import datetime, timedelta, timezone

    if s.scalar(select(Project).where(Project.name == DEMO_DEALS[0])):
        return []
    created = []

    lead = _demo_project(s, DEMO_DEALS[0], "Harbor Legal", "Legal services",
                         "Sample lead: intake-form automation enquiry, not yet qualified.")
    created.append(lead)

    won = _demo_project(s, DEMO_DEALS[1], "Brightpath Tutoring", "Education",
                        "Sample accepted deal: booking and reminder system.")
    estimate = {"effort_source": "cip_band", "currency": "USD", "cost_low": 7200.0,
                "cost_working": 8500.0, "cost_high": 10400.0, "total_hours": 120.0,
                "timeline_weeks": 5, "contingency_pct": 15, "range_only": False}
    pipeline.save_artifact(s, won, ArtifactKind.estimate, estimate)
    proposal = pipeline.save_artifact(s, won, ArtifactKind.proposal, {
        "markdown": "# Proposal — Brightpath Tutoring (synthetic demo)\n\n"
                    "Booking and reminder system. Sample content only.",
        "brand": {}, "estimate_snapshot": estimate,
        "generator": {"provider": "mock", "model": "deterministic-offline-mock"},
    })
    pipeline.approve_artifact(s, proposal, approver="admin",
                              note="Synthetic demo approval")
    won.valid_until = datetime.now(timezone.utc) + timedelta(days=20)
    _walk(s, won, ["qualified", "discovery", "proposal_draft", "internal_review"],
          start_days_ago=21)
    _walk(s, won, ["sent", "viewed", "accepted"], start_days_ago=14,
          note="Synthetic demo: client accepted (recorded by staff)")
    won.sent_proposal_artifact_id = proposal.id
    won.sent_proposal_version = proposal.version
    won.sent_content_hash = proposal.approved_content_hash or governance.canonical_payload_hash(proposal.payload)
    created.append(won)

    lost = _demo_project(s, DEMO_DEALS[2], "Cedar Retail Group", "Retail",
                         "Sample lost deal: inventory dashboard, lost on price.")
    _walk(s, lost, ["qualified", "discovery", "proposal_draft", "internal_review",
                    "sent"], start_days_ago=30)
    _walk(s, lost, ["lost"], start_days_ago=9,
          note="Synthetic demo: client chose a cheaper vendor (price)")
    created.append(lost)

    for p in created:
        record(s, p.id, "system:demo", "demo.seeded", {"client": p.client_name})
    s.flush()
    return created


def reset_demo(s: Session) -> dict:
    """Delete every synthetic demo deal and reseed from scratch. Caller commits
    via seed (which commits); returns the fresh demo project ids."""
    demo_ids = [p.id for p in s.scalars(
        select(Project).where(Project.is_demo.is_(True))).all()]
    # Legacy demo rows seeded before is_demo existed.
    legacy = s.scalars(select(Project).where(Project.name == DEMO_NAME)).all()
    demo_ids += [p.id for p in legacy if p.id not in demo_ids]
    for pid in demo_ids:
        for model in (LifecycleEvent, ApprovalEvent, AuditEvent):
            for row in s.scalars(select(model).where(model.project_id == pid)).all():
                s.delete(row)
        project = s.get(Project, pid)
        if project is not None:
            s.delete(project)  # cascades sources/artifacts/share links
    s.commit()
    seed_demo_project(s)
    fresh = s.scalars(select(Project).where(Project.is_demo.is_(True))).all()
    return {"deleted": len(demo_ids), "seeded": len(fresh),
            "project_ids": [p.id for p in fresh]}
