"""Phase 4 demo seed: synthetic deals for every board outcome + reset."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-demo-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def demo_rows(client):
    return [r for r in client.get("/api/projects").json() if r["is_demo"]]


def test_demo_deals_cover_board_outcomes(client):
    rows = demo_rows(client)
    assert len(rows) == 4
    stages = {r["lifecycle_stage"] for r in rows}
    assert stages == {"lead", "internal_review", "accepted", "lost"}
    lost = next(r for r in rows if r["lifecycle_stage"] == "lost")
    assert "cheaper vendor" in lost["lost_reason"]
    accepted = next(r for r in rows if r["lifecycle_stage"] == "accepted")
    assert accepted["sent_proposal_version"] == 1
    assert accepted["valid_until"]


def test_internal_review_demo_send_hits_409_gate(client):
    review = next(r for r in demo_rows(client)
                  if r["lifecycle_stage"] == "internal_review")
    assert "sent" in review["allowed_transitions"]
    r = client.post(f"/api/projects/{review['id']}/lifecycle/transition",
                    json={"to_stage": "sent"})
    assert r.status_code == 409, r.text
    # Still in internal review afterwards: the gate changed nothing.
    after = client.get(f"/api/projects/{review['id']}").json()
    assert after["lifecycle_stage"] == "internal_review"


def test_analytics_flags_synthetic_demo_data(client):
    out = client.get("/api/analytics/proposals").json()
    assert out["demo_deals"] == 4
    assert out["synthetic_demo_data"] is True
    # Accepted + lost demo deals make win rate defined: 1/(1+1).
    assert out["metrics"]["win_rate"]["value"] == 0.5


def test_proposal_versions_include_markdown_for_diff(client):
    accepted = next(r for r in demo_rows(client)
                    if r["lifecycle_stage"] == "accepted")
    versions = client.get(
        f"/api/projects/{accepted['id']}/proposal/versions").json()
    assert len(versions) == 1
    assert "Brightpath" in versions[0]["markdown"]


def test_demo_reset_reseeds_and_spares_real_projects(client):
    real = client.post("/api/projects",
                       json={"name": "Real client work", "client_name": "Real Co"})
    assert real.status_code == 201
    r = client.post("/api/demo/reset")
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == 4 and r.json()["seeded"] == 4
    rows = client.get("/api/projects").json()
    assert any(p["id"] == real.json()["id"] and not p["is_demo"] for p in rows)
    assert len([p for p in rows if p["is_demo"]]) == 4
