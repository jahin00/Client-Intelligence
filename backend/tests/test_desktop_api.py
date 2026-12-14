import os
import sys
import tempfile
from pathlib import Path

# Use a throwaway data folder before the app is imported, so tests never touch real data.
os.environ["CIP_DATA_DIR"] = tempfile.mkdtemp(prefix="cip-desktop-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import desktop  # noqa: E402


class FakeWindow:
    """Stands in for the native window: returns whatever file paths the test chooses."""

    def __init__(self, open_result=None, save_result=None):
        self.open_result = open_result
        self.save_result = save_result

    def create_file_dialog(self, kind, **kwargs):
        import webview

        return self.open_result if kind == webview.FileDialog.OPEN else self.save_result


def _server():
    server, url = desktop.start_server(desktop.free_port())
    return server, url


def _create_project(url):
    import httpx

    r = httpx.post(f"{url}/api/projects", json={"name": "Desk test", "client_name": "Desk Client", "industry": "healthcare"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_native_upload_adds_files_and_reports_each_result(tmp_path):
    server, url = _server()
    try:
        pid = _create_project(url)
        good = tmp_path / "riverside-clinic-brief.txt"
        good.write_text("We must launch in 12 weeks. Budget is 25,000 USD.", encoding="utf-8")
        bad = tmp_path / "old-format.doc"
        bad.write_bytes(b"not supported")
        api = desktop.Api(url)
        api.window = FakeWindow(open_result=[str(good), str(bad)])
        out = api.pick_and_upload(pid)
        assert out["cancelled"] is False
        by_name = {r["name"]: r for r in out["results"]}
        assert by_name["riverside-clinic-brief.txt"]["ok"] is True
        assert "characters" in by_name["riverside-clinic-brief.txt"]["detail"]
        assert by_name["old-format.doc"]["ok"] is False and ".doc" in by_name["old-format.doc"]["detail"]
    finally:
        server.should_exit = True


def test_cancelled_dialogs_do_nothing(tmp_path):
    server, url = _server()
    try:
        pid = _create_project(url)
        api = desktop.Api(url)
        api.window = FakeWindow(open_result=None)
        assert api.pick_and_upload(pid) == {"cancelled": True, "results": []}
        api.window = FakeWindow(save_result=None)
        assert api.pick_and_save_export(pid, "pdf") == {"cancelled": True}
    finally:
        server.should_exit = True


def test_export_is_refused_until_approved_then_saved(tmp_path):
    import httpx

    server, url = _server()
    try:
        pid = _create_project(url)
        api = desktop.Api(url)
        target = tmp_path / "proposal-out"
        api.window = FakeWindow(save_result=str(target))
        refused = api.pick_and_save_export(pid, "pdf")
        assert refused["ok"] is False and "approved" in refused["detail"].lower()
        # Run the full pipeline through the API, approve the proposal, then export via the native save path.
        import time
        for kind in ("analyze", "design", "propose"):
            job_id = httpx.post(f"{url}/api/projects/{pid}/jobs/{kind}").json()["job_id"]
            for _ in range(300):
                job = httpx.get(f"{url}/api/jobs/{job_id}").json()
                if job["status"] in ("succeeded", "failed"):
                    break
                time.sleep(0.1)
            assert job["status"] == "succeeded", job
        arts = httpx.get(f"{url}/api/projects/{pid}/artifacts?kind=proposal").json()
        prop = arts[0]
        httpx.post(f"{url}/api/artifacts/{prop['id']}/approve", json={"note": ""})
        ok = api.pick_and_save_export(pid, "pdf")
        assert ok["ok"] is True and Path(ok["path"]).suffix == ".pdf"
        assert Path(ok["path"]).read_bytes()[:5] == b"%PDF-"
    finally:
        server.should_exit = True
