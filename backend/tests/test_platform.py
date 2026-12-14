import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

# Isolated data directory and deterministic providers for every test run.
os.environ.setdefault("CIP_DATA_DIR", tempfile.mkdtemp(prefix="cip-test-"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import analysis, ingestion, planning  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402

NO_AUTH: dict = {}

SAMPLE_HTML = b"""<html><head><title>Riverside Clinic</title></head>
<body><h1>Book appointments</h1><img src="a.jpg"><img src="b.jpg"><img src="c.jpg" alt="Doctor">
<form action="http://insecure.example/submit"></form>
<p>We must support mobile booking. The budget is $20,000 and we want to launch in 12 weeks.
Our goal is more appointments. Patients need HIPAA-aligned privacy.</p></body></html>"""


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def wait_job(client, job_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/jobs/{job_id}", headers=NO_AUTH).json()
        if body["status"] in {"succeeded", "failed"}:
            return body
        time.sleep(0.1)
    raise AssertionError("job did not finish")


# ---- unit tests -------------------------------------------------------------------

def test_csv_and_html_extraction():
    csv_out = ingestion.extract_file("data.csv", b"a,b\n1,2\n")
    assert "1 | 2" in csv_out.text
    html = ingestion.extract_html(SAMPLE_HTML.decode())
    assert html.meta["title"] == "Riverside Clinic"
    assert html.meta["images_missing_alt"] == 2
    assert html.meta["has_insecure_forms"] is True


def test_disallowed_extension_rejected():
    with pytest.raises(ingestion.IngestionError):
        ingestion.check_upload("malware.exe", 10)


def test_oversize_rejected():
    with pytest.raises(ingestion.IngestionError):
        ingestion.check_upload("big.pdf", settings.max_upload_mb * 1024 * 1024 + 1)


def test_ssrf_guard_blocks_private_addresses():
    with pytest.raises(ingestion.IngestionError):
        ingestion.validate_url("http://127.0.0.1/admin")
    with pytest.raises(ingestion.IngestionError):
        ingestion.validate_url("file:///etc/passwd")


def test_requirements_and_gaps():
    text = "[page 3] We must support mobile booking for patients. The budget is unknown so far."
    reqs = analysis.extract_requirements(text, "src1")
    assert reqs and reqs[0].page == "page 3"
    gaps = analysis.detect_gaps("We must launch in 12 weeks.")
    keys = {g.category for g in gaps}
    assert "gap:budget" in keys
    assert "gap:timeline" not in keys  # "weeks" counts as a timeline signal


def test_audit_flags_weak_dimensions():
    meta = analysis.audit_website({"title": "", "meta_description": "", "headings": [], "images": 4,
                                   "images_missing_alt": 4, "has_viewport": False, "word_count": 40,
                                   "has_insecure_forms": True})
    weak = {a.dimension: a.score for a in meta}
    assert weak["Mobile readiness"] < 70
    assert weak["Accessibility (images)"] < 70
    assert weak["SEO basics"] < 70


def test_estimate_widens_with_unresolved_gaps():
    feats = [{"name": "x", "priority": "must", "band": "M"}]
    few = planning.estimate(feats, None, unresolved_gaps=0)
    many = planning.estimate(feats, None, unresolved_gaps=6)
    assert many["contingency_pct"] > few["contingency_pct"]
    assert many["cost_high"] > few["cost_high"]
    assert few["cost_low"] <= few["cost_high"]


def test_could_features_excluded_from_base_estimate():
    must = planning.estimate([{"name": "a", "priority": "must", "band": "L"}], None, 0)
    could = planning.estimate([{"name": "a", "priority": "could", "band": "L"}], None, 0)
    assert could["total_hours"] < must["total_hours"]


def test_html_export_renders_tables():
    md = "# T\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    html = planning.render_proposal_html(md, {})
    assert "<th>A</th>" in html and "<td>1</td>" in html


# ---- end-to-end API ---------------------------------------------------------------

def test_demo_project_is_seeded_once_with_full_output(client):
    from app import demo
    from app.db import SessionLocal

    rows = client.get("/api/projects", headers=NO_AUTH).json()
    demo_rows = [r for r in rows if r["name"] == demo.DEMO_NAME]
    assert len(demo_rows) == 1, "demo project should be seeded exactly once at startup"
    pid = demo_rows[0]["id"]

    sources = client.get(f"/api/projects/{pid}/sources", headers=NO_AUTH).json()
    assert {s["name"] for s in sources} == {"client-brief.txt", "current-website.html"}

    kinds = {a["kind"] for a in client.get(f"/api/projects/{pid}/artifacts", headers=NO_AUTH).json()}
    assert {"finding", "gap", "problem", "feature", "estimate", "proposal"} <= kinds

    # seeding again is a no-op, so restarts never duplicate the demo
    with SessionLocal() as s:
        assert demo.seed_demo_project(s) is None
    rows = client.get("/api/projects", headers=NO_AUTH).json()
    assert len([r for r in rows if r["name"] == demo.DEMO_NAME]) == 1


def test_full_workflow_with_approval_gate(client):
    # 1. create project and upload a site snapshot
    r = client.post("/api/projects", headers=NO_AUTH,
                    json={"name": "Riverside rebuild", "client_name": "Riverside Clinic",
                          "industry": "healthcare", "brief": "We need a booking system. Budget is $30,000."})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    up = client.post(f"/api/projects/{pid}/sources/files", headers=NO_AUTH,
                     files={"file": ("site.html", SAMPLE_HTML, "text/html")})
    assert up.status_code == 201, up.text
    # duplicate content is rejected
    dup = client.post(f"/api/projects/{pid}/sources/files", headers=NO_AUTH,
                      files={"file": ("site-copy.html", SAMPLE_HTML, "text/html")})
    assert dup.status_code == 409

    # a source can be deleted; deleting it again is a 404, and the same
    # content can then be uploaded fresh (no stale duplicate block)
    src_id = up.json()["id"]
    gone = client.delete(f"/api/projects/{pid}/sources/{src_id}", headers=NO_AUTH)
    assert gone.status_code == 200 and gone.json()["deleted"] is True
    assert client.get(f"/api/projects/{pid}/sources", headers=NO_AUTH).json() == []
    assert client.delete(f"/api/projects/{pid}/sources/{src_id}", headers=NO_AUTH).status_code == 404
    up = client.post(f"/api/projects/{pid}/sources/files", headers=NO_AUTH,
                     files={"file": ("site.html", SAMPLE_HTML, "text/html")})
    assert up.status_code == 201, up.text

    # 2. analysis job
    job = wait_job(client, client.post(f"/api/projects/{pid}/jobs/analyze", headers=NO_AUTH).json()["job_id"])
    assert job["status"] == "succeeded", job
    problems = client.get(f"/api/projects/{pid}/artifacts?kind=problem", headers=NO_AUTH).json()
    assert any("Accessibility" in p["payload"]["title"] for p in problems)

    # 3. design + estimate job
    job = wait_job(client, client.post(f"/api/projects/{pid}/jobs/design", headers=NO_AUTH).json()["job_id"])
    assert job["status"] == "succeeded", job
    est = client.get(f"/api/projects/{pid}/artifacts?kind=estimate", headers=NO_AUTH).json()[0]["payload"]
    assert est["cost_high"] >= est["cost_low"] > 0

    # 4. proposal job, export blocked until approved
    job = wait_job(client, client.post(f"/api/projects/{pid}/jobs/propose", headers=NO_AUTH).json()["job_id"])
    assert job["status"] == "succeeded", job
    blocked = client.post(f"/api/projects/{pid}/proposal/export?format=md", headers=NO_AUTH)
    assert blocked.status_code == 409

    client_blocked = client.get(f"/api/portal/projects/{pid}", headers=NO_AUTH)
    assert client_blocked.status_code == 404

    proposal = client.get(f"/api/projects/{pid}/artifacts?kind=proposal", headers=NO_AUTH).json()[0]
    approved = client.post(f"/api/artifacts/{proposal['id']}/approve", headers=NO_AUTH, json={"note": "ok"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    # 5. export and client portal now succeed
    export = client.post(f"/api/projects/{pid}/proposal/export?format=md", headers=NO_AUTH)
    assert export.status_code == 200 and "Proposal for Riverside Clinic" in export.text
    html = client.post(f"/api/projects/{pid}/proposal/export?format=html", headers=NO_AUTH)
    assert html.status_code == 200 and "<h1>" in html.text
    docx = client.post(f"/api/projects/{pid}/proposal/export?format=docx", headers=NO_AUTH)
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    pdf = client.post(f"/api/projects/{pid}/proposal/export?format=pdf", headers=NO_AUTH)
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"

    # share link: works only with a valid token, and stops working when revoked
    link = client.post(f"/api/projects/{pid}/share-link", headers=NO_AUTH).json()
    portal = client.get(f"/api/portal/{link['token']}")
    assert portal.status_code == 200 and "Riverside" in portal.json()["proposal_markdown"]
    assert client.get("/api/portal/not-a-real-token").status_code == 404
    client.delete(f"/api/projects/{pid}/share-link", headers=NO_AUTH)
    assert client.get(f"/api/portal/{link['token']}").status_code == 404


    # 7. audit trail records approval and export
    actions = [e["action"] for e in client.get(f"/api/projects/{pid}/audit", headers=NO_AUTH).json()]
    assert "artifact.approved" in actions and "proposal.exported" in actions


def test_bad_input(client):
    r = client.post("/api/projects", headers=NO_AUTH, json={"name": "x", "client_name": "y"})
    assert r.status_code == 422
    bad = client.post(f"/api/projects/nope/jobs/analyze", headers=NO_AUTH)
    assert bad.status_code == 404


def test_rate_card_update(client):
    ok = client.put("/api/rate-card", headers=NO_AUTH, json={"rates": {"pm": 50}})
    assert ok.status_code == 200 and ok.json()["pm"] == 50


def test_ollama_down_falls_back_without_failing():
    from app.llm import OllamaProvider
    # Port 1 is closed: the provider must return empty text, never raise.
    result = OllamaProvider("http://127.0.0.1:1", "llama3.1:8b", timeout=2).complete("sys", "hi")
    assert result.text == "" and result.tokens == 0


def test_brand_reaudit_and_settings(client):
    r = client.post("/api/projects", headers=NO_AUTH, json={"name": "Brand test", "client_name": "Brand Co"})
    pid = r.json()["id"]
    b = client.put(f"/api/projects/{pid}/brand", headers=NO_AUTH,
                   json={"primary_color": "#0f766e", "company_name": "Us", "footer": "Confidential"})
    assert b.status_code == 200 and b.json()["brand"]["primary_color"] == "#0f766e"
    bad = client.put(f"/api/projects/{pid}/brand", headers=NO_AUTH, json={"primary_color": "red"})
    assert bad.status_code == 422
    # re-audit needs a website
    assert client.put(f"/api/projects/{pid}/reaudit", headers=NO_AUTH, json={"days": 7}).status_code == 422
    # template must keep required placeholders
    t = client.put("/api/settings", headers=NO_AUTH, json={"proposal_template": "# Only a title"})
    assert t.status_code == 422
    ok = client.put("/api/settings", headers=NO_AUTH, json={"proposal_template": "# {{client_name}}\n{{pricing}}"})
    assert ok.status_code == 200 and ok.json()["proposal_template"]
    client.put("/api/settings", headers=NO_AUTH, json={"proposal_template": ""})  # reset to default


def test_figma_summary_and_key_parsing():
    from app import figma
    doc = {"name": "Clinic UI", "styles": {"s1": {}}, "document": {"children": [
        {"name": "Home", "type": "CANVAS", "children": [
            {"name": "Landing", "type": "FRAME", "absoluteBoundingBox": {"width": 1440, "height": 900},
             "children": [{"type": "TEXT", "characters": "Book your visit"},
                          {"type": "COMPONENT", "children": []}]}]}]}}
    text, summary = figma.summarize_document(doc)
    assert "Book your visit" in text
    assert summary["component_count"] == 1 and summary["pages"][0]["frames"][0]["size"] == "1440x900"
    assert figma.parse_file_key("https://www.figma.com/design/AbC123/My-file") == "AbC123"
    import pytest as _pt
    with _pt.raises(figma.FigmaError):
        figma.parse_file_key("https://example.com/not-figma")


def test_pdf_ocr_pipeline_pieces():
    from app.pdf_export import markdown_to_pdf
    pdf = markdown_to_pdf("# T\n\n| A | B |\n|---|---|\n| 1 | 2 |\n- item\n", {"footer": "x"})
    assert pdf.startswith(b"%PDF-")


def test_scheduler_compares_scores():
    from app.scheduler import compare
    prev = {"SEO basics": 90, "Mobile readiness": 80}
    alerts = compare(prev, [{"dimension": "SEO basics", "score": 70},
                            {"dimension": "Mobile readiness", "score": 65}])
    assert any("SEO basics fell 20" in a for a in alerts)
    assert any("Mobile readiness fell 15" in a for a in alerts)
    assert any("Mobile readiness is now below 70" in a for a in alerts)  # crossed the threshold this run


def test_upgrades_old_database_in_place(tmp_path):
    """An existing database from an earlier version must gain new columns instead of failing to start."""
    import sqlite3
    from app import db as dbmod

    old = tmp_path / "old.db"
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, client_name TEXT, industry TEXT, "
                "website_url TEXT, brief TEXT, status TEXT, archived BOOLEAN, tokens_used INTEGER, "
                "created_at TEXT, updated_at TEXT)")
    con.commit()
    con.close()
    from sqlalchemy import create_engine
    eng = create_engine(f"sqlite:///{old}")
    dbmod.Base.metadata.create_all(bind=eng, tables=[])  # no-op; keep the old table as-is
    original = dbmod.engine
    try:
        dbmod.engine = eng
        dbmod._add_missing_columns()
    finally:
        dbmod.engine = original
    cols = {r[1] for r in sqlite3.connect(old).execute("PRAGMA table_info(projects)")}
    assert {"brand", "reaudit_days", "last_audit_at", "share_token"} <= cols


def test_scanned_pdf_is_ocrd(client):
    """A PDF with no text layer (a scan) is read with OCR and its text is stored for analysis."""
    import io as _io
    from PIL import Image, ImageDraw
    from reportlab.pdfgen import canvas as _canvas

    from PIL import ImageFont
    img = Image.new("RGB", (900, 200), "white")
    try:
        font = ImageFont.load_default(size=44)  # Pillow >= 10.1; a readable size, like a real scan
    except TypeError:
        font = None
    ImageDraw.Draw(img).text((30, 60), "Patients must book online", fill="black", font=font)
    img_buf = _io.BytesIO()
    img.save(img_buf, format="PNG")
    img_buf.seek(0)
    pdf_buf = _io.BytesIO()
    c = _canvas.Canvas(pdf_buf)
    from reportlab.lib.utils import ImageReader
    c.drawImage(ImageReader(img_buf), 50, 400, width=500, height=110)
    c.showPage()
    c.save()

    pid = client.post("/api/projects", json={"name": "Scan test", "client_name": "Scan Co"}).json()["id"]
    up = client.post(f"/api/projects/{pid}/sources/files",
                     files={"file": ("scan.pdf", pdf_buf.getvalue(), "application/pdf")})
    assert up.status_code == 201, up.text
    meta = up.json()["meta"]
    assert meta.get("ocr") is True and meta.get("ocr_pages") == 1
    srcs = client.get(f"/api/projects/{pid}/sources").json()
    assert srcs and srcs[0]["meta"].get("ocr") is True
    # the words actually came out of the image, not just a flag
    from app import ingestion as _ing
    text = _ing.extract_file("scan.pdf", pdf_buf.getvalue()).text.lower()
    assert "book" in text and "online" in text


# ---- live web search (provider adapters are tested against their documented request/response shapes) ----

def _mock_client(handler):
    import httpx as _httpx
    return _httpx.Client(transport=_httpx.MockTransport(handler))


def test_brave_request_shape_and_parsing():
    from app import search
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("X-Subscription-Token")
        return httpx_json({"web": {"results": [
            {"title": "Clinic market 2026", "url": "https://example.com/a", "description": "Growing demand."},
            {"title": "Dup", "url": "https://example.com/a", "description": "same url"},
        ]}})

    hits = search.run_queries("brave", "BRAVE-KEY", ["clinic market"], client=_mock_client(handler))
    assert seen["url"].startswith("https://api.search.brave.com/res/v1/web/search?")
    assert "q=clinic+market" in seen["url"] and "count=5" in seen["url"]
    assert seen["key"] == "BRAVE-KEY"
    assert len(hits) == 1 and hits[0].url == "https://example.com/a" and hits[0].provider == "brave"


def test_tavily_request_shape_and_parsing():
    from app import search
    seen = {}

    def handler(request):
        import json as _json
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = _json.loads(request.content)
        return httpx_json({"results": [{"title": "Rival", "url": "https://rival.example", "content": "Competitor page."}]})

    hits = search.run_queries("tavily", "tvly-KEY", ["rival clinic"], client=_mock_client(handler))
    assert seen["url"] == "https://api.tavily.com/search"
    assert seen["auth"] == "Bearer tvly-KEY"
    assert seen["body"]["max_results"] == 5 and "tvly-KEY" not in str(seen["body"])
    assert hits[0].snippet == "Competitor page."


def test_search_errors_are_clear():
    from app import search
    import pytest as _pt
    with _pt.raises(search.SearchError, match="off"):
        search.run_queries("off", "", ["x"])
    with _pt.raises(search.SearchError, match="API key"):
        search.run_queries("brave", "", ["x"])
    for status, text in [(401, "rejected the API key"), (429, "rate limit")]:
        with _pt.raises(search.SearchError, match=text):
            search.run_queries("brave", "k", ["x"], client=_mock_client(lambda r, st=status: httpx_json({}, st)))


def test_search_key_is_never_returned_and_research_is_off_by_default(client):
    assert client.get("/api/settings", headers=NO_AUTH).json()["search_provider"] == "off"
    r = client.put("/api/settings", headers=NO_AUTH, json={"search_provider": "brave", "search_api_key": "SECRET-123"})
    assert r.status_code == 200
    body = r.json()
    assert body["search_key_set"] is True and "SECRET-123" not in r.text
    assert client.put("/api/settings", headers=NO_AUTH, json={"search_provider": "google"}).status_code == 422
    # clean up so later tests run with search off
    client.put("/api/settings", headers=NO_AUTH, json={"search_provider": "off", "search_api_key": ""})


def test_web_research_job_stores_unverified_sourced_results(client, monkeypatch):
    from app import search
    from app.db import SessionLocal
    from app.pipeline import run_web_research
    from app.models import Project
    from app.settings_store import set_setting

    def fake_run(provider, key, queries, client=None):
        return [search.SearchHit(title="Clinic trends", url="https://news.example/trends", snippet="Online booking is rising.",
                                 query=queries[0], provider=provider, retrieved_at="2026-11-27T00:00:00+00:00")]

    monkeypatch.setattr(search, "run_queries", fake_run)
    pid = client.post("/api/projects", headers=NO_AUTH, json={"name": "Web", "client_name": "Acme Clinic", "industry": "healthcare"}).json()["id"]
    with SessionLocal() as s:
        set_setting(s, "search_provider", "brave")
        set_setting(s, "search_api_key", "k")
        s.commit()
        project = s.get(Project, pid)
        result = run_web_research(s, project)
        s.commit()
    assert result["results"] == 1
    arts = client.get(f"/api/projects/{pid}/artifacts?kind=research", headers=NO_AUTH).json()
    web = next(a for a in arts if a["key"] == "web")
    assert web["payload"]["results"][0]["url"] == "https://news.example/trends"
    assert "Not verified" in web["payload"]["warning"] and web["confidence"] <= 0.5
    with SessionLocal() as s:
        set_setting(s, "search_provider", "off")
        set_setting(s, "search_api_key", "")
        s.commit()


def httpx_json(data, status=200):
    import httpx as _httpx
    return _httpx.Response(status, json=data)


def test_get_routes_are_reachable_not_shadowed(client):
    """Regression: a catch-all web route once shadowed later GET API routes (settings, alerts)."""
    assert client.get("/api/settings", headers=NO_AUTH).status_code == 200
    assert client.get("/api/notifications", headers=NO_AUTH).status_code == 200
    assert client.get("/api/rate-card", headers=NO_AUTH).status_code == 200
    assert client.get("/api/nope", headers=NO_AUTH).status_code == 404


def test_web_research_job_fails_clearly_when_off(client):
    pid = client.post("/api/projects", headers=NO_AUTH, json={"name": "Off", "client_name": "Off Co"}).json()["id"]
    job_id = client.post(f"/api/projects/{pid}/jobs/web_research", headers=NO_AUTH).json()["job_id"]
    job = wait_job(client, job_id)
    assert job["status"] == "failed" and "Web search is off" in job["error"]
