"""Phase 1 governance: hash-bound approval, lost/valid_until, share-link
tokens bound to an immutable version, provider stamp, unverified-claim gate."""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-governance-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def make_project(client, name):
    r = client.post("/api/projects", json={"name": name, "client_name": name})
    assert r.status_code == 201, r.text
    return r.json()


def seed_proposal(pid, markdown="# Proposal\n\nScope and pricing.", claims=None):
    from app import governance
    from app.db import SessionLocal
    from app.models import Artifact, ArtifactKind

    payload = {"markdown": markdown, "brand": {},
               "generator": {"provider": "mock", "model": None}}
    if claims is not None:
        payload["claims"] = claims
    with SessionLocal() as s:
        art = Artifact(project_id=pid, kind=ArtifactKind.proposal, version=1,
                       payload=payload,
                       content_hash=governance.canonical_payload_hash(payload))
        s.add(art)
        s.commit()
        return art.id


def approve(client, art_id, **kw):
    return client.post(f"/api/artifacts/{art_id}/approve", json=kw)


def approved_project(client, name, **seed_kw):
    p = make_project(client, name)
    art_id = seed_proposal(p["id"], **seed_kw)
    r = approve(client, art_id)
    assert r.status_code == 200, r.text
    return p, art_id


# ---- N x N transition matrix -------------------------------------------------

def test_transition_matrix_every_pair():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import lifecycle, models  # noqa: F401
    from app.db import Base
    from app.models import Project

    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    future = datetime.now(timezone.utc) + timedelta(days=30)
    checked = 0
    for from_stage in lifecycle.STAGES:
        for to_stage in lifecycle.STAGES:
            p = Project(name="M", client_name="M", lifecycle_stage=from_stage,
                        valid_until=future)
            s.add(p)
            s.flush()
            if to_stage == from_stage:
                assert lifecycle.transition(s, p, to_stage, "user:admin") is None
            elif to_stage in lifecycle.TRANSITIONS[from_stage]:
                ev = lifecycle.transition(s, p, to_stage, "user:admin",
                                          note="reason given")
                assert ev is not None and p.lifecycle_stage == to_stage
                assert ev.actor == "user:admin" and ev.at is not None
            else:
                with pytest.raises(lifecycle.LifecycleError):
                    lifecycle.transition(s, p, to_stage, "user:admin",
                                         note="reason given")
            checked += 1
            s.rollback()
    assert checked == len(lifecycle.STAGES) ** 2 == 144


def test_lost_requires_reason_and_is_terminal(client):
    p = make_project(client, "Lost Co")
    client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                json={"to_stage": "qualified"})
    r = client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                    json={"to_stage": "lost"})
    assert r.status_code == 409 and "reason" in r.json()["detail"]["message"]
    r = client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                    json={"to_stage": "lost", "note": "chose competitor on price"})
    assert r.status_code == 200, r.text
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["lifecycle_stage"] == "lost" and out["status"] == "lost"
    assert out["lost_reason"] == "chose competitor on price" and out["lost_at"]
    assert out["allowed_transitions"] == []
    r = client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                    json={"to_stage": "lead"})
    assert r.status_code == 409  # terminal: revived deal = new lead


def test_expired_proposal_cannot_be_accepted(client):
    p, _ = approved_project(client, "Expiry Co")
    link = client.post(f"/api/projects/{p['id']}/share-link", json={}).json()
    assert link["valid_until"]  # default validity set on send
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["lifecycle_stage"] == "sent"
    assert out["sent_proposal_version"] == 1 and out["sent_content_hash"]
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    r = client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                    json={"to_stage": "accepted", "valid_until": past})
    assert r.status_code == 409 and "expired" in r.json()["detail"]["message"]
    future = (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()
    r = client.post(f"/api/projects/{p['id']}/lifecycle/transition",
                    json={"to_stage": "accepted", "valid_until": future})
    assert r.status_code == 200, r.text


# ---- hash-bound approval ------------------------------------------------------

def test_edit_invalidates_and_old_link_serves_sent_version(client):
    p, art_id = approved_project(client, "Revision Co",
                                 markdown="# Proposal v1\n\nOriginal scope.")
    link1 = client.post(f"/api/projects/{p['id']}/share-link", json={}).json()
    assert client.get(f"/api/portal/{link1['token']}").json()["version"] == 1

    edited = client.patch(f"/api/artifacts/{art_id}",
                          json={"markdown": "# Proposal v2\n\nChanged scope.",
                                "brand": {}})
    assert edited.status_code == 200 and edited.json()["version"] == 2
    assert edited.json()["status"] == "draft"
    # Revision must be re-approved before export or a new link.
    assert client.post(f"/api/projects/{p['id']}/proposal/export?format=md").status_code == 409
    assert client.post(f"/api/projects/{p['id']}/share-link", json={}).status_code == 409
    # The old link still serves the immutable sent v1, not the draft v2.
    portal = client.get(f"/api/portal/{link1['token']}")
    assert portal.status_code == 200
    assert portal.json()["version"] == 1
    assert "Original scope" in portal.json()["proposal_markdown"]

    v2 = client.get(f"/api/projects/{p['id']}/artifacts?kind=proposal").json()[0]
    assert approve(client, v2["id"]).status_code == 200
    link2 = client.post(f"/api/projects/{p['id']}/share-link", json={}).json()
    assert link2["token"] != link1["token"] and link2["version"] == 2
    assert client.get(f"/api/portal/{link2['token']}").json()["version"] == 2
    # Approving the superseded v1 is refused.
    assert approve(client, art_id).status_code == 409
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["sent_proposal_version"] == 2


def test_in_place_tamper_after_approval_is_caught(client):
    p, art_id = approved_project(client, "Tamper Co")
    from app.db import SessionLocal
    from app.models import Artifact

    with SessionLocal() as s:
        art = s.get(Artifact, art_id)
        art.payload = {**art.payload, "markdown": "# Proposal\n\nPrice: 0."}
        s.commit()
    r = client.post(f"/api/projects/{p['id']}/proposal/export?format=md")
    assert r.status_code == 409 and "hash" in r.json()["detail"]


def test_unverified_claim_gate(client):
    claims = [{"text": "Competitor charges half", "verified": False,
               "section": "Market"},
              {"text": "Assumed 100 users", "verified": False,
               "section": "Assumptions"}]
    p = make_project(client, "Claims Co")
    art_id = seed_proposal(p["id"], claims=claims)
    r = approve(client, art_id)
    assert r.status_code == 409 and "unverified" in r.json()["detail"]
    r = approve(client, art_id, acknowledge_unverified=True)
    assert r.status_code == 200, r.text


# ---- share-link tokens ----------------------------------------------------------

def test_token_hashed_at_rest_scoped_expiring_revocable(client, monkeypatch):
    p, _ = approved_project(client, "Token Co")
    link = client.post(f"/api/projects/{p['id']}/share-link",
                       json={"expires_in_days": 7}).json()
    token = link["token"]
    assert len(token) >= 43  # token_urlsafe(32): 256 bits

    from app import governance
    from app.db import SessionLocal
    from app.models import Project, ShareLink

    with SessionLocal() as s:
        row = s.query(ShareLink).filter_by(project_id=p["id"]).one()
        assert row.token_hash == governance.token_hash(token)
        assert token not in row.token_hash
        assert s.get(Project, p["id"]).share_token is None  # no plaintext
    out = client.get(f"/api/projects/{p['id']}").json()
    assert out["share_token"] is None and out["share_link_active"] is True
    listed = client.get(f"/api/projects/{p['id']}/share-links").json()
    assert listed[0]["active"] is True and "token" not in str(listed).lower().replace("token_hash", "")

    portal = client.get(f"/api/portal/{token}")
    assert portal.status_code == 200
    assert portal.headers["x-robots-tag"].startswith("noindex")
    assert portal.headers["referrer-policy"] == "no-referrer"

    # The portal token is not a staff credential: with an API key configured
    # it authorizes no staff route, while the portal itself still works.
    monkeypatch.setenv("CIP_API_KEY", "staff-secret")
    assert client.get("/api/projects", headers={"X-API-Key": token}).status_code == 401
    assert client.get("/api/projects",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get(f"/api/portal/{token}").status_code == 200
    monkeypatch.delenv("CIP_API_KEY")

    # Expiry: backdate and the link dies.
    with SessionLocal() as s:
        row = s.query(ShareLink).filter_by(project_id=p["id"]).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        s.commit()
    assert client.get(f"/api/portal/{token}").status_code == 404

    # Revocation of a fresh link.
    link2 = client.post(f"/api/projects/{p['id']}/share-link", json={}).json()
    assert client.get(f"/api/portal/{link2['token']}").status_code == 200
    r = client.delete(f"/api/projects/{p['id']}/share-links/{link2['link_id']}")
    assert r.status_code == 200
    assert client.get(f"/api/portal/{link2['token']}").status_code == 404


# ---- provider stamp ---------------------------------------------------------------

def test_provider_stamp_survives_exports_and_portal(client):
    p, _ = approved_project(client, "Stamp Co")
    md = client.post(f"/api/projects/{p['id']}/proposal/export?format=md").text
    assert "deterministic offline mock" in md and "not an LLM" in md
    assert "Content SHA-256:" in md and "Proposal version 1" in md
    html = client.post(f"/api/projects/{p['id']}/proposal/export?format=html").text
    assert "deterministic offline mock" in html
    docx = client.post(f"/api/projects/{p['id']}/proposal/export?format=docx")
    assert docx.status_code == 200
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(docx.content)) as z:
        document_xml = z.read("word/document.xml").decode()
    assert "deterministic offline mock" in document_xml
    link = client.post(f"/api/projects/{p['id']}/share-link", json={}).json()
    portal = client.get(f"/api/portal/{link['token']}").json()
    assert "deterministic offline mock" in portal["proposal_markdown"]
    assert portal["generator"]["provider"] == "mock"
    assert portal["content_hash"]
