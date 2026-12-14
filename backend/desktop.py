"""Desktop entry point: runs the platform locally and shows it in a native window (no browser needed).

The API and the built interface run in one process, bound to 127.0.0.1 only, so nothing is exposed
to your network. Data is stored in backend/data on this machine. Errors are written to backend/data/app.log.

Uploads and proposal exports use native Open/Save dialogs through the Api class below. The window's
built-in file input and downloads are not relied on, because they are not dependable in every
desktop web-view engine.

  python desktop.py               open the app window
  python desktop.py --self-test   start the server, check it responds, exit (used for verification)
"""
from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "backend" / "data"
os.environ.setdefault("CIP_DATA_DIR", str(DATA_DIR))
os.environ.setdefault("CIP_WEB_DIR", str(ROOT / "frontend" / "dist"))
os.environ.setdefault("CIP_LLM_PROVIDER", "mock")
os.environ.setdefault("CIP_RESEARCH_MODE", "fixture")
sys.path.insert(0, str(ROOT / "backend"))

LOG_FILE = DATA_DIR / "app.log"
ALLOWED_UPLOADS = [".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm", ".png", ".jpg", ".jpeg"]
EXPORT_TYPES = {"pdf": "PDF (*.pdf)", "docx": "Word (*.docx)", "html": "HTML (*.html)", "md": "Markdown (*.md)"}
MIME = {".pdf": "application/pdf", ".csv": "text/csv", ".html": "text/html", ".htm": "text/html",
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".md": "text/markdown", ".txt": "text/plain",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
log = logging.getLogger("cip.desktop")


def _setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
    )


class Api:
    """Methods the window can call (window.pywebview.api.*). They run on the Python side."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.window = None  # set after the window is created

    def _dialog(self, kind, **kwargs):
        import webview

        if self.window is None:
            raise RuntimeError("The window is not ready yet. Try again in a moment.")
        return self.window.create_file_dialog(kind, **kwargs)

    def pick_and_upload(self, project_id: str) -> dict:
        """Ask for one or more files, upload each to the project, and report the result per file."""
        import httpx
        import webview

        picked = self._dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
            file_types=(f"Project files ({';'.join('*' + e for e in ALLOWED_UPLOADS)})",),
        )
        if not picked:
            return {"cancelled": True, "results": []}
        results = []
        with httpx.Client(timeout=180) as client:
            for path_str in picked:
                path = Path(path_str)
                name = path.name
                try:
                    with path.open("rb") as fh:
                        mime = MIME.get(path.suffix.lower(), "application/octet-stream")
                        resp = client.post(f"{self.base}/api/projects/{project_id}/sources/files",
                                           files={"file": (name, fh, mime)})
                    body = resp.json()
                    if resp.status_code == 201:
                        meta = body.get("meta", {})
                        results.append({"name": name, "ok": True,
                                        "detail": _summary(meta, body.get("chars", 0))})
                    else:
                        results.append({"name": name, "ok": False, "detail": str(body.get("detail", resp.status_code))})
                except Exception as exc:  # report and continue with the next file
                    log.exception("upload failed for %s", name)
                    results.append({"name": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})
        return {"cancelled": False, "results": results}

    def pick_and_save_export(self, project_id: str, fmt: str) -> dict:
        """Ask where to save the approved proposal, then write the file there."""
        import httpx
        import webview

        if fmt not in EXPORT_TYPES:
            return {"ok": False, "detail": "Unknown export format."}
        chosen = self._dialog(webview.FileDialog.SAVE, save_filename=f"proposal.{fmt}",
                              file_types=(EXPORT_TYPES[fmt],))
        if not chosen:
            return {"cancelled": True}
        target = Path(chosen[0] if isinstance(chosen, (list, tuple)) else chosen)
        if target.suffix.lower() != f".{fmt}":
            target = target.with_suffix(f".{fmt}")
        resp = httpx.post(f"{self.base}/api/projects/{project_id}/proposal/export?format={fmt}", timeout=180)
        if resp.status_code >= 400:
            return {"ok": False, "detail": _detail(resp)}
        target.write_bytes(resp.content)
        log.info("exported %s to %s", fmt, target)
        return {"ok": True, "path": str(target)}


def _summary(meta: dict, chars: int) -> str:
    parts = []
    if meta.get("pages"):
        parts.append(f"{meta['pages']} pages")
    if meta.get("word_count"):
        parts.append(f"{meta['word_count']} words")
    if meta.get("ocr"):
        parts.append("read with OCR")
    if meta.get("needs_ocr"):
        parts.append("no text found; OCR needed or not installed")
    parts.append(f"{chars} characters")
    return ", ".join(parts)


def _detail(resp) -> str:
    try:
        return str(resp.json().get("detail", resp.status_code))
    except ValueError:
        return f"Request failed ({resp.status_code})."


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int):
    import uvicorn

    from app.main import app

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, name="cip-api", daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            with urllib.request.urlopen(f"{url}/healthz", timeout=1) as r:
                if r.status == 200:
                    return server, url
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("The local server did not start. See backend/data/app.log.")


def main() -> int:
    _setup_logging()
    self_test = "--self-test" in sys.argv
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        log.error("The interface is not built (frontend/dist missing).")
        print("The interface is not built. Run the launcher once to build it.", file=sys.stderr)
        return 1
    try:
        server, url = start_server(free_port())
    except Exception:
        log.exception("server failed to start")
        print(f"The app could not start. Details are in {LOG_FILE}", file=sys.stderr)
        return 1
    log.info("server running at %s", url)
    if self_test:
        with urllib.request.urlopen(url + "/", timeout=5) as r:
            page = r.read().decode()
        ok = "<title>Client Intelligence Platform</title>" in page
        print(f"self-test: server {url} responded, interface {'OK' if ok else 'MISSING'}")
        server.should_exit = True
        return 0 if ok else 1
    try:
        import webview
    except ImportError:
        log.exception("desktop window library missing")
        print("Desktop window library missing. Re-run the launcher to install it.", file=sys.stderr)
        return 1
    api = Api(url)
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window("Client Intelligence Platform", url, js_api=api,
                                       width=1400, height=900, min_size=(960, 640))
        api.window = window
        webview.start()  # blocks until the window is closed
    except Exception:
        log.exception("the window failed")
        print(f"The window could not open. Details are in {LOG_FILE}", file=sys.stderr)
        server.should_exit = True
        return 1
    log.info("window closed")
    server.should_exit = True
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
