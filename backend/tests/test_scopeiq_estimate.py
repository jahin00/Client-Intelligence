"""Phase 2: effort_source anti-double-count, band ranges/snapshot, ScopeIQ
ProjectModel import contract (golden fixture from ScopeIQ v3 sample)."""
import copy
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-scopeiq-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import planning  # noqa: E402
from app.main import app  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "scopeiq_project_model_v3_sample.json"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def golden():
    return json.loads(FIXTURE.read_text())


def make_project(client, name):
    r = client.post("/api/projects", json={"name": name, "client_name": name})
    assert r.status_code == 201, r.text
    return r.json()


def import_model(client, pid, model, commercial=None):
    return client.post(f"/api/projects/{pid}/scopeiq/import",
                       json={"project_model": model,
                             "commercial": commercial or {}})


# ---- band mode ---------------------------------------------------------------

def test_band_ranges_distinct_gaps_and_line_items_sum():
    feats = [{"name": "a", "priority": "must", "band": "M"},
             {"name": "b", "priority": "could", "band": "XL"}]
    est = planning.estimate(feats, None, gap_keys=["budget", "budget", "timeline"])
    assert est["effort_source"] == "cip_band"
    assert est["contingency"]["gap_count"] == 2  # duplicate key counted once
    assert est["contingency_pct"] == 20
    assert est["hours"]["low"] < est["hours"]["working"] < est["hours"]["high"]
    assert est["cost_low"] <= est["cost_working"] <= est["cost_high"]
    items = est["line_items"]
    assert abs(sum(i["amount"] for i in items[:-1]) - items[-1]["amount"]) < 0.01
    assert est["range_only"] is False and est["quotable_point"] is True
    snap = est["input_snapshot"]
    assert snap["gap_keys"] == ["budget", "timeline"]
    assert snap["bands"]["M"]["backend"] == planning.BAND_HOURS["M"]["backend"]
    assert snap["rates"] == est["rates"]


def test_band_past_cap_is_range_only():
    est = planning.estimate([{"name": "a", "priority": "must", "band": "S"}],
                            None, gap_keys=[f"g{i}" for i in range(6)])
    assert est["contingency"]["uncapped_pct"] == 40
    assert est["contingency_pct"] == 35 and est["contingency"]["capped"] is True
    assert est["range_only"] is True and est["quotable_point"] is False
    assert "discovery" in est["recommendation"].lower()
    md = planning.render_proposal_markdown(ctx={
        "client_name": "X", "problems": [], "solutions": [], "features": [],
        "estimate": est, "open_questions": []})
    assert "Range only" in md


# ---- imported mode -----------------------------------------------------------

def test_import_golden_exact_hours_price_no_contingency(client):
    p = make_project(client, "ScopeIQ Golden Co")
    r = import_model(client, p["id"], golden(),
                     {"hourly_rate": 1000, "currency": "BDT",
                      "quote_point": "p50", "valid_days": 30})
    assert r.status_code == 201, r.text
    out = r.json()
    est = out["estimate"]
    assert est["effort_source"] == "scopeiq"
    # ScopeIQ v3 sample: P50 113.92 / P80 121.19 person-days, exact.
    assert est["effort_days"]["p50"] == 113.92
    assert est["effort_days"]["p80"] == 121.19
    assert est["total_hours"] == round(113.92 * 8, 2)
    assert est["cost_working"] == round(113.92 * 8 * 1000, 2)  # hours x rate
    assert est["contingency_pct"] == 0
    assert est["contingency"]["amount"] == 0.0
    assert est["quote_choice"]["point"] == "p50"
    assert est["quote_choice"]["chosen_by"] == "user:admin"
    assert out["valid_until"]
    assert out["traceability"]["features"] == 11
    assert out["traceability"]["ids_preserved"] > 100
    assert out["diff"]["first_import"] is True
    # Proposal is a new draft version carrying the snapshot; export still gated.
    assert client.post(f"/api/projects/{p['id']}/proposal/export").status_code == 409
    proposal = client.get(f"/api/projects/{p['id']}/artifacts?kind=proposal").json()[0]
    assert proposal["payload"]["effort_source"] == "scopeiq"
    assert proposal["payload"]["estimate_snapshot"]["cost_working"] == est["cost_working"]
    assert "no CIP contingency" in proposal["payload"]["markdown"]
    # Traceability preserved on features.
    feats = client.get(f"/api/projects/{p['id']}/artifacts?kind=feature").json()
    assert any(f["payload"].get("traceability_id", "").startswith("FR-") for f in feats)


def test_import_discount_and_p80_quote_point(client):
    p = make_project(client, "ScopeIQ P80 Co")
    r = import_model(client, p["id"], golden(),
                     {"hourly_rate": 500, "currency": "BDT",
                      "quote_point": "p80", "discount_pct": 10})
    assert r.status_code == 201, r.text
    est = r.json()["estimate"]
    assert est["total_hours"] == round(121.19 * 8, 2)
    assert est["cost_working"] == round(121.19 * 8 * 500 * 0.9, 2)
    assert est["discount"]["amount"] == round(121.19 * 8 * 500 * 0.1, 2)


def test_reimport_new_version_with_diff(client):
    p = make_project(client, "ScopeIQ Reimport Co")
    first = import_model(client, p["id"], golden(), {"hourly_rate": 1000})
    assert first.status_code == 201, first.text
    model = golden()
    model["estimate"]["p50_days"] = 120.0
    model["estimate"]["p80_days"] = 130.0
    model["features"] = model["features"][:-1]  # one feature removed
    second = import_model(client, p["id"], model, {"hourly_rate": 1000})
    assert second.status_code == 201, second.text
    out = second.json()
    assert out["estimate_version"] == first.json()["estimate_version"] + 1
    assert out["proposal_version"] == first.json()["proposal_version"] + 1
    assert out["diff"]["first_import"] is False
    assert len(out["diff"]["removed_features"]) == 1
    assert out["diff"]["effort_days_before"]["p50"] == 113.92
    assert out["diff"]["effort_days_after"]["p50"] == 120.0
    assert out["diff"]["identical_model"] is False


def test_unknown_major_and_duplicate_ids_rejected_422(client):
    p = make_project(client, "ScopeIQ Bad Co")
    model = golden()
    model["schema_version"] = 2
    r = import_model(client, p["id"], model, {"hourly_rate": 1000})
    assert r.status_code == 422 and "major 2" in r.json()["detail"]

    model = golden()
    model["traceability_graph"]["requirements"][1]["id"] = \
        model["traceability_graph"]["requirements"][0]["id"]
    r = import_model(client, p["id"], model, {"hourly_rate": 1000})
    assert r.status_code == 422 and "Duplicate traceability" in r.json()["detail"]

    model = golden()
    del model["estimate"]
    r = import_model(client, p["id"], model, {"hourly_rate": 1000})
    assert r.status_code == 422


def test_band_estimator_disabled_after_import(client):
    p = make_project(client, "ScopeIQ Guard Co")
    assert import_model(client, p["id"], golden(),
                        {"hourly_rate": 1000}).status_code == 201
    from app import pipeline
    from app.db import SessionLocal
    from app.models import Project
    with SessionLocal() as s:
        project = s.get(Project, p["id"])
        with pytest.raises(pipeline.GateError, match="double-counting"):
            pipeline.run_design(s, project, None)


def test_snapshot_immutability_rate_edit_does_not_change_sent_version(client):
    p = make_project(client, "Snapshot Co")
    r = import_model(client, p["id"], golden(),
                     {"hourly_rate": 1000, "currency": "BDT"})
    assert r.status_code == 201, r.text
    proposal = client.get(f"/api/projects/{p['id']}/artifacts?kind=proposal").json()[0]
    assert client.post(f"/api/artifacts/{proposal['id']}/approve",
                       json={}).status_code == 200
    before = client.post(f"/api/projects/{p['id']}/proposal/export?format=md").text
    # Rate card changes after approval/send must not move the quoted version.
    rates = client.get("/api/rate-card").json()
    client.put("/api/rate-card", json={"rates": {k: v * 3 for k, v in rates.items()}})
    try:
        after = client.post(f"/api/projects/{p['id']}/proposal/export?format=md").text
        assert after == before
        snap = client.get(f"/api/projects/{p['id']}/artifacts?kind=proposal").json()[0]
        assert snap["payload"]["estimate_snapshot"]["rates"]["blended"] == 1000
        assert snap["payload"]["estimate_snapshot"]["input_snapshot"]["commercial"]["hourly_rate"] == 1000
    finally:
        client.put("/api/rate-card", json={"rates": rates})


def test_band_snapshot_frozen_in_proposal(client):
    """Band-mode proposal embeds its estimate snapshot (bands/rates/gaps)."""
    from app import pipeline
    from app.db import SessionLocal
    from app.models import ArtifactKind, Project
    p = make_project(client, "Band Snapshot Co")
    with SessionLocal() as s:
        project = s.get(Project, p["id"])
        pipeline.save_artifact(s, project, ArtifactKind.feature,
                               {"name": "Site", "priority": "must", "band": "M",
                                "acceptance": ["loads"]}, key="Site")
        est = planning.estimate(
            [{"name": "Site", "priority": "must", "band": "M"}],
            {"backend": 99.0}, gap_keys=["budget"])
        pipeline.save_artifact(s, project, ArtifactKind.estimate, est)
        art = pipeline.run_proposal(s, project)
        s.commit()
        snap = art.payload["estimate_snapshot"]
        assert art.payload["effort_source"] == "cip_band"
        assert snap["input_snapshot"]["rates"]["backend"] == 99.0
        assert snap["input_snapshot"]["gap_keys"] == ["budget"]
