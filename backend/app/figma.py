"""Figma connector: reads a Figma file through the REST API and turns it into analyzable text.

Needs a Figma personal access token (Figma > Settings > Security). The token is stored locally
and never returned by the API. The client must share the file with that account.
"""
from __future__ import annotations

import re

import httpx

FIGMA_API = "https://api.figma.com/v1"
_FILE_URL = re.compile(r"figma\.com/(?:file|design|proto)/([A-Za-z0-9]+)")
MAX_TEXT_NODES = 300


class FigmaError(ValueError):
    pass


def parse_file_key(url: str) -> str:
    m = _FILE_URL.search(url or "")
    if not m:
        raise FigmaError("Paste a Figma file link, such as https://www.figma.com/design/<key>/...")
    return m.group(1)


def summarize_document(doc: dict) -> tuple[str, dict]:
    """Walk the Figma document tree. Returns (text for analysis, structured summary). Pure and testable."""
    pages, texts, components = [], [], 0
    frame_count = 0

    def walk(node: dict, page: str, depth: int) -> None:
        nonlocal components, frame_count
        t = node.get("type")
        if t in ("COMPONENT", "COMPONENT_SET"):
            components += 1
        if t == "FRAME" and depth <= 2:
            frame_count += 1
        if t == "TEXT" and node.get("characters") and len(texts) < MAX_TEXT_NODES:
            texts.append(f"[{page}] {node['characters'].strip()}")
        for child in node.get("children", []) or []:
            walk(child, page, depth + 1)

    for page in doc.get("document", {}).get("children", []) or []:
        name = page.get("name", "Untitled page")
        frames = [
            {"name": c.get("name", ""), "size": _size(c)}
            for c in page.get("children", []) or [] if c.get("type") in ("FRAME", "COMPONENT", "SECTION")
        ]
        pages.append({"name": name, "frames": frames[:50]})
        walk(page, name, 0)

    summary = {
        "file_name": doc.get("name", ""),
        "pages": pages,
        "frame_count": frame_count,
        "component_count": components,
        "style_count": len(doc.get("styles", {}) or {}),
        "text_nodes": len(texts),
    }
    lines = [f"Figma file: {summary['file_name']}", f"Frames: {frame_count}, components: {components}"]
    lines += [f"[page {p['name']}] frames: " + ", ".join(f["name"] for f in p["frames"][:20]) for p in pages]
    lines += texts
    return "\n".join(lines), summary


def _size(node: dict) -> str:
    box = node.get("absoluteBoundingBox") or {}
    if not box:
        return ""
    return f"{round(box.get('width', 0))}x{round(box.get('height', 0))}"


def fetch_file(url: str, token: str, client: httpx.Client | None = None) -> dict:
    if not token:
        raise FigmaError("Add your Figma access token in Settings first.")
    key = parse_file_key(url)
    own = client is None
    client = client or httpx.Client(timeout=30)
    try:
        resp = client.get(f"{FIGMA_API}/files/{key}", headers={"X-Figma-Token": token})
    finally:
        if own:
            client.close()
    if resp.status_code in (401, 403):
        raise FigmaError("Figma rejected the token or the file is not shared with that account.")
    if resp.status_code == 404:
        raise FigmaError("Figma file not found.")
    if resp.status_code >= 400:
        raise FigmaError(f"Figma request failed ({resp.status_code}).")
    return resp.json()
