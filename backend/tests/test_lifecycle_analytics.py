"""Lifecycle, versioning/approvals, analytics math, and the honest RBAC state.

Analytics expectations below are computed by hand from the seed data, not by
mirroring the implementation.
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-lifecycle-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, current_role  # noqa: E402

DAY0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def wait_job(client, job_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/jobs/{job_id}").json()
        if body["status"] in {"succeeded", "failed"}:
            return body
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def make_project(client, name="Lifecycle Co"):
    r = client.post("/api/projects", json={"name": name, "client_name": name})
    assert r.status_code == 201, r.text
    return r.json()


def transition(client, pid, stage, expect=200):
    r = client.post(f"/api/projects/{pid}/lifecycle/transition", json={"to_stage": stage})
    assert r.status_code == expect, r.text
    return r


# ---- lifecycle state machine -------------------------------------------------------

def test_new_project_starts_as_lead_with_validated_transitions(client):
    p = make_project(client, "Lead Co")
    assert p["lifecycle_stage"] == "lead"
    assert p["allowed_transitions"] == ["qualified", "rejected"]
    assert p["sent_at"] is None and p["revision_count"] == 0

    # Illegal jumps are refused with the allowed next stages named.
    bad = transition(client, p["id"], "sent", expect=409)
    detail = bad.json()["detail"]
    assert detail["from_stage"] == "lead" and detail["allowed_transitions"] == ["qualified", "rejected"]
    transition(client, p["id"], "accepted", expect=409)
    transition(client, p["id"], "nonsense_stage", expect=409)

    # Same-stage is an idempotent no-op, not an error and not a duplicate event.
    noop = transition(client, p["id"], "lead").json()
    assert noop["changed"] is False and noop["stage"] == "lead"

    for stage in ("qualified", "discovery", "proposal_draft", "internal_review"):
        out = transition(client, p["id"], stage).json()
        assert out["changed"] is True and out["stage"] == stage

    # Sending requires an approved proposal, not just the right stage.
    blocked = transition(client, p["id"], "sent", expect=409)
    assert "approved" in blocked.json()["detail"]

    events = client.get(f"/api/projects/{p['id']}/lifecycle").json()["events"]
    assert [e["to_stage"] for e in events] == [
        "lead", "qualified", "discovery", "proposal_draft", "internal_review"]


def test_rejected_can_reopen_and_handover_is_terminal(client):
    p = make_project(client, "Reopen Co")
    transition(client, p["id"], "rejected")
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["lifecycle_stage"] == "rejected" and out["status"] == "lost"
    assert out["rejected_at"] is not None

    transition(client, p["id"], "lead")
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["lifecycle_stage"] == "lead" and out["status"] == "draft"
    assert out["rejected_at"] is None  # cleared on reopen; history keeps the event
    stages = [e["to_stage"] for e in client.get(f"/api/projects/{p['id']}/lifecycle").json()["events"]]
    assert stages == ["lead", "rejected", "lead"]


def test_full_client_journey_sent_viewed_revision_accepted_handover(client):
    p = make_project(client, "Journey Co")
    pid = p["id"]
    up = client.post(f"/api/projects/{pid}/sources/files",
                     files={"file": ("brief.txt", b"We must support online booking. Budget is $20,000.",
                                     "text/plain")})
    assert up.status_code == 201, up.text
    for kind in ("analyze", "design", "propose"):
        job = wait_job(client, client.post(f"/api/projects/{pid}/jobs/{kind}").json()["job_id"])
        assert job["status"] == "succeeded", job

    # Pipeline advanced the stage: discovery on analysis, draft on proposal.
    assert client.get(f"/api/projects/{pid}").json()["lifecycle_stage"] == "proposal_draft"

    proposal = client.get(f"/api/projects/{pid}/artifacts?kind=proposal").json()[0]
    assert proposal["version"] == 1
    approved = client.post(f"/api/artifacts/{proposal['id']}/approve", json={"note": "ship it"})
    assert approved.status_code == 200 and approved.json()["approved_at"]
    assert client.get(f"/api/projects/{pid}").json()["lifecycle_stage"] == "internal_review"

    link = client.post(f"/api/projects/{pid}/share-link").json()
    out = client.get(f"/api/projects/{pid}").json()
    assert out["lifecycle_stage"] == "sent" and out["status"] == "sent"
    assert out["sent_at"] and out["last_sent_at"] == out["sent_at"]
    first_sent_at = out["sent_at"]

    # Client opens the portal twice: first view moves the stage, both count.
    assert client.get(f"/api/portal/{link['token']}").status_code == 200
    out = client.get(f"/api/projects/{pid}").json()
    assert out["lifecycle_stage"] == "viewed" and out["view_count"] == 1
    first_viewed_at = out["first_viewed_at"]
    assert first_viewed_at
    assert client.get(f"/api/portal/{link['token']}").status_code == 200
    out = client.get(f"/api/projects/{pid}").json()
    assert out["view_count"] == 2 and out["first_viewed_at"] == first_viewed_at

    # Editing the sent proposal: version increments, revision round starts,
    # and the unapproved new version re-locks export.
    edited = client.patch(f"/api/artifacts/{proposal['id']}",
                          json={"markdown": "# Revised proposal", "brand": {}})
    assert edited.status_code == 200 and edited.json()["version"] == 2
    out = client.get(f"/api/projects/{pid}").json()
    assert out["lifecycle_stage"] == "revision" and out["revision_count"] == 1
    assert client.post(f"/api/projects/{pid}/proposal/export?format=md").status_code == 409

    # Approving the revision returns it to internal review; re-sharing sends
    # it again without moving the first-sent timestamp.
    v2 = client.get(f"/api/projects/{pid}/artifacts?kind=proposal").json()[0]
    client.post(f"/api/artifacts/{v2['id']}/approve", json={})
    assert client.get(f"/api/projects/{pid}").json()["lifecycle_stage"] == "internal_review"
    client.post(f"/api/projects/{pid}/share-link")
    out = client.get(f"/api/projects/{pid}").json()
    assert out["lifecycle_stage"] == "sent" and out["sent_at"] == first_sent_at
    assert out["last_sent_at"] >= first_sent_at

    transition(client, pid, "accepted")
    out = client.get(f"/api/projects/{pid}").json()
    assert out["status"] == "won" and out["accepted_at"]
    transition(client, pid, "sent", expect=409)  # no going back from accepted
    transition(client, pid, "handover")
    transition(client, pid, "lead", expect=409)  # terminal

    versions = client.get(f"/api/projects/{pid}/proposal/versions").json()
    assert [(v["version"], v["status"]) for v in versions] == [(1, "approved"), (2, "approved")]
    approvals = client.get(f"/api/projects/{pid}/approvals").json()
    assert [(a["artifact_version"], a["decision"]) for a in approvals] == [
        (2, "approved"), (1, "approved")]  # newest first
    assert approvals[1]["note"] == "ship it"


def test_internal_rejection_records_decision_and_returns_to_draft(client):
    p = make_project(client, "Review Co")
    pid = p["id"]
    for stage in ("qualified", "discovery", "proposal_draft", "internal_review"):
        transition(client, pid, stage)
    # Seed a proposal version directly; the review endpoints are what is tested.
    from app.db import SessionLocal
    from app.models import Artifact, ArtifactKind

    with SessionLocal() as s:
        art = Artifact(project_id=pid, kind=ArtifactKind.proposal, version=1,
                       payload={"markdown": "# Draft", "brand": {}})
        s.add(art)
        s.commit()
        art_id = art.id

    rejected = client.post(f"/api/artifacts/{art_id}/reject", json={"note": "pricing unclear"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    assert client.get(f"/api/projects/{pid}").json()["lifecycle_stage"] == "proposal_draft"
    # A rejected proposal cannot be sent.
    transition(client, pid, "internal_review")
    transition(client, pid, "sent", expect=409)

    approvals = client.get(f"/api/projects/{pid}/approvals").json()
    assert len(approvals) == 1
    assert approvals[0]["decision"] == "rejected" and approvals[0]["note"] == "pricing unclear"
    assert approvals[0]["actor"] == "user:admin" and approvals[0]["at"]


def test_demo_project_has_a_lifecycle_stage(client):
    from app import demo

    rows = client.get("/api/projects").json()
    demo_row = next(r for r in rows if r["name"] == demo.DEMO_NAME)
    # Analysis + proposal ran at seed time; parked in internal review with
    # approval deliberately pending so Send demonstrates the 409 gate.
    assert demo_row["lifecycle_stage"] == "internal_review"
    assert demo_row["is_demo"] is True
    assert demo_row["sent_at"] is None


# ---- analytics math on seeded data with known answers -------------------------------

def _seed_analytics_db():
    """Seven live projects (+1 archived) with hand-computed expectations."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app import models  # noqa: F401  (register tables)
    from app.models import Artifact, ArtifactKind, Project, ProjectStatus

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()

    def project(name, stage, status=ProjectStatus.draft, **kw):
        p = Project(name=name, client_name=name, lifecycle_stage=stage, status=status, **kw)
        s.add(p)
        s.flush()
        return p

    def proposal(p, versions=1):
        for v in range(1, versions + 1):
            s.add(Artifact(project_id=p.id, kind=ArtifactKind.proposal, version=v, payload={}))

    def estimate(p, low, high):
        s.add(Artifact(project_id=p.id, kind=ArtifactKind.estimate, version=1,
                       payload={"cost_low": low, "cost_high": high, "currency": "USD"}))

    a = project("A", "handover", ProjectStatus.won, sent_at=DAY0, last_sent_at=DAY0,
                first_viewed_at=DAY0 + timedelta(days=1), view_count=3,
                accepted_at=DAY0 + timedelta(days=10), revision_count=1)
    proposal(a, versions=2)
    estimate(a, 9000, 11000)  # midpoint 10000

    b = project("B", "accepted", ProjectStatus.won, sent_at=DAY0,
                first_viewed_at=DAY0 + timedelta(days=2), view_count=1,
                accepted_at=DAY0 + timedelta(days=20))
    proposal(b)
    estimate(b, 4000, 6000)  # midpoint 5000

    c = project("C", "rejected", ProjectStatus.lost, sent_at=DAY0,
                rejected_at=DAY0 + timedelta(days=5))
    proposal(c)
    estimate(c, 2000, 4000)  # midpoint 3000

    d = project("D", "viewed", ProjectStatus.sent, sent_at=DAY0,
                first_viewed_at=DAY0 + timedelta(days=1), view_count=2)
    proposal(d)
    estimate(d, 10000, 14000)  # midpoint 12000, open pipeline

    project("E", "lead")  # no proposal, no estimate: coverage, not zero value

    f = project("F-legacy", "accepted", ProjectStatus.won)  # stage known, no timestamps
    proposal(f)

    g = project("G-bad-dates", "accepted", ProjectStatus.won,
                sent_at=DAY0 + timedelta(days=10), accepted_at=DAY0 + timedelta(days=5))
    proposal(g)
    estimate(g, 1000, 1000)

    h = project("H-archived", "accepted", ProjectStatus.won, archived=True,
                sent_at=DAY0, accepted_at=DAY0 + timedelta(days=1))
    proposal(h)
    estimate(h, 999999, 999999)

    s.commit()
    return s


def test_analytics_math_on_seeded_data():
    from app import analytics

    out = analytics.compute(_seed_analytics_db())

    assert out["projects_total"] == 7  # archived H excluded
    assert out["by_stage"]["lead"] == 1
    assert out["by_stage"]["viewed"] == 1
    assert out["by_stage"]["rejected"] == 1
    assert out["by_stage"]["accepted"] == 3
    assert out["by_stage"]["handover"] == 1

    # sent: A B C D F G = 6; viewed: A B D = 3; accepted: A B F G = 4
    assert out["funnel"] == {
        "proposals_created": 6, "proposal_versions": 7, "sent": 6,
        "viewed": 3, "accepted": 4, "rejected": 1, "lost": 0, "handover": 1,
    }
    assert out["rates"] == {
        # Phase 3: win = accepted/(accepted+lost); rejected C is reopenable
        # and excluded, so 4/(4+0). See test_analytics_definitions.py.
        "win_rate": 1.0,
        "sent_to_accepted": 0.6667,  # 4 / 6
        "sent_to_viewed": 0.5,       # 3 / 6
        "revision_rate": 0.1667,     # A revised / 6 sent deals
        "proposal_to_sent": 1.0,     # 6 / 6
    }
    # Durations: A 10d, B 20d. F has no timestamps; G is date-order invalid.
    assert out["time_to_acceptance_days"] == {
        "mean": 15.0, "median": 15.0, "min": 10.0, "max": 20.0,
        "n": 2, "accepted_total": 4, "invalid_date_order": 1,
    }
    assert out["revisions"]["total_revision_rounds"] == 1
    assert out["revisions"]["projects_with_revisions"] == 1
    assert out["revisions"]["avg_revisions_per_sent"] == 0.17   # 1 / 6
    assert out["revisions"]["avg_proposal_versions_per_proposal"] == 1.17  # 7 / 6
    assert out["revisions"]["total_portal_views"] == 6          # 3 + 1 + 2

    open_value = out["pipeline_value_open"]  # D (valued) + E (no estimate)
    assert open_value["projects_total"] == 2
    assert open_value["projects_with_estimate"] == 1
    assert open_value["projects_without_estimate"] == 1
    assert open_value["midpoint_total"] == 12000
    assert open_value["currency"] == "USD"
    assert open_value["by_currency"]["USD"] == {
        "projects": 1, "low": 10000, "midpoint": 12000, "high": 14000}

    won = out["value_won"]  # A 10000 + B 5000 + G 1000; F has no estimate
    assert won["projects_total"] == 4 and won["projects_with_estimate"] == 3
    assert won["midpoint_total"] == 16000
    assert out["value_lost"]["midpoint_total"] == 3000

    cov = out["coverage"]  # legacy F counts in the funnel, not in timed data
    assert cov["sent_with_sent_at"] == 5 and cov["sent_total"] == 6
    assert cov["viewed_with_first_viewed_at"] == 3 and cov["viewed_total"] == 3
    assert cov["accepted_with_accepted_at"] == 3 and cov["accepted_total"] == 4


def test_analytics_endpoint_shape(client):
    out = client.get("/api/analytics/proposals").json()
    assert out["projects_total"] >= 1
    assert set(out["funnel"]) == {"proposals_created", "proposal_versions", "sent",
                                   "viewed", "accepted", "rejected", "lost", "handover"}
    assert "coverage" in out and "pipeline_value_open" in out
    assert "metrics" in out and "cohorts_by_sent_month" in out
    assert "time_in_stage" in out and "sent_value" in out
    # The journey test above sent and won a proposal in this shared database.
    assert out["funnel"]["sent"] >= 1 and out["funnel"]["accepted"] >= 1
    assert out["coverage"]["sent_with_sent_at"] >= 1


def test_reanalysis_never_regresses_a_won_project():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import pipeline
    from app.db import Base
    from app import models  # noqa: F401
    from app.models import Project, ProjectStatus

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    p = Project(name="Won", client_name="Won Co", brief="We must book online.",
                status=ProjectStatus.won, lifecycle_stage="accepted",
                sent_at=DAY0, accepted_at=DAY0 + timedelta(days=3))
    s.add(p)
    s.commit()

    pipeline.run_analysis(s, p)  # what a scheduled re-audit does
    s.commit()
    assert p.lifecycle_stage == "accepted"
    assert p.status == ProjectStatus.won


# ---- legacy database upgrade ---------------------------------------------------------

def test_legacy_rows_get_stage_from_status_but_no_invented_timestamps(tmp_path):
    import sqlite3

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import analytics, db as dbmod, lifecycle
    from app.models import Artifact, LifecycleEvent, ApprovalEvent

    old = tmp_path / "old.db"
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, client_name TEXT, industry TEXT, "
                "website_url TEXT, brief TEXT, status TEXT, archived BOOLEAN, tokens_used INTEGER, "
                "created_at TEXT, updated_at TEXT)")
    for pid, status in [("p1", "sent"), ("p2", "won"), ("p3", "draft"),
                        ("p4", "needs_review"), ("p5", "lost"), ("p6", "approved")]:
        con.execute("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, pid, pid, "", None, "", status, 0, 0,
                     "2026-11-01 00:00:00", "2026-11-01 00:00:00"))
    con.commit()
    con.close()

    eng = create_engine(f"sqlite:///{old}")
    # New tables are created by create_all in init_db; old table gains columns.
    dbmod.Base.metadata.create_all(bind=eng, tables=[Artifact.__table__,
                                                     LifecycleEvent.__table__,
                                                     ApprovalEvent.__table__])
    original = dbmod.engine
    try:
        dbmod.engine = eng
        dbmod._add_missing_columns()
    finally:
        dbmod.engine = original

    s = sessionmaker(bind=eng)()
    updated = lifecycle.backfill_legacy_stages(s)
    s.commit()
    assert updated == 5  # every row except the draft/lead one
    from app.models import Project

    stages = {p.id: p.lifecycle_stage for p in s.query(Project).all()}
    assert stages == {"p1": "sent", "p2": "accepted", "p3": "lead",
                      "p4": "internal_review", "p5": "rejected", "p6": "internal_review"}
    # Backfill is idempotent and timestamps stay honestly NULL.
    assert lifecycle.backfill_legacy_stages(s) == 0
    assert all(p.sent_at is None and p.accepted_at is None for p in s.query(Project).all())

    out = analytics.compute(s)
    assert out["funnel"]["sent"] == 2       # p1 sent + p2 accepted
    assert out["funnel"]["accepted"] == 1
    assert out["coverage"]["sent_with_sent_at"] == 0  # known stage, unknown date
    assert out["time_to_acceptance_days"]["n"] == 0
    assert out["time_to_acceptance_days"]["mean"] is None
    # Phase 3: rejected is reopenable, not lost: 1 accepted / (1 + 0 lost),
    # with the rejected + open deals reported as open_excluded.
    assert out["rates"]["win_rate"] == 1.0
    assert out["metrics"]["win_rate"]["open_excluded"] == 5


# ---- RBAC / API-key guard: what is actually enforced --------------------------------

def test_role_membership_is_enforced_server_side(client):
    """require() checks the role list. Identity is still fixed at admin (no
    sign-in), so this is plumbing, not authentication; see SECURITY_STATE.md."""
    p = make_project(client, "Roles Co")
    try:
        app.dependency_overrides[current_role] = lambda: "consultant"
        assert client.get("/api/projects").status_code == 200
        assert client.post(f"/api/projects/{p['id']}/archive").status_code == 403  # admin only
        assert client.put("/api/rate-card", json={"rates": {"pm": 50}}).status_code == 403

        app.dependency_overrides[current_role] = lambda: "client"
        assert client.get("/api/projects").status_code == 403
        assert client.get("/api/analytics/proposals").status_code == 403
    finally:
        app.dependency_overrides.pop(current_role, None)
    assert client.get("/api/me").json() == {"role": "admin"}


def test_optional_api_key_guard(client, monkeypatch):
    monkeypatch.setenv("CIP_API_KEY", "test-secret-key")
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/projects", headers={"X-API-Key": "test-secret-key"}).status_code == 200
    # Portal and healthz are exempt: the share token / liveness check are the point.
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/portal/not-a-real-token").status_code == 404
    monkeypatch.delenv("CIP_API_KEY")
    assert client.get("/api/projects").status_code == 200  # default: no key, local single user
