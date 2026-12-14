"""Ingestion: type/size checks, text extraction, URL snapshots, and hashing.

Security notes:
  * Files are accepted only by an allowlisted extension and a size cap.
  * Office/zip formats are checked for zip-bomb ratios before parsing.
  * URL fetches are blocked for private/loopback addresses (SSRF guard) and honor robots.txt.
"""
from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
import re
import socket
import zipfile
from dataclasses import dataclass, field
from urllib import robotparser
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from openpyxl import load_workbook
from pypdf import PdfReader

from .config import settings

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm", ".png", ".jpg", ".jpeg"}
MAX_ZIP_RATIO = 100
USER_AGENT = "ClientIntelligenceBot/1.0 (+contact: admin)"


class IngestionError(ValueError):
    pass


@dataclass
class Extracted:
    text: str
    meta: dict = field(default_factory=dict)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_upload(filename: str, size: int) -> str:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise IngestionError(f"File type '{ext or 'none'}' is not allowed.")
    if size > settings.max_upload_mb * 1024 * 1024:
        raise IngestionError(f"File exceeds {settings.max_upload_mb} MB limit.")
    return ext


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            total = 0
            for info in zf.infolist():
                total += info.file_size
                if info.compress_size and info.file_size / max(info.compress_size, 1) > MAX_ZIP_RATIO:
                    raise IngestionError("Suspicious compression ratio; file rejected.")
            if total > 500 * 1024 * 1024:
                raise IngestionError("Archive expands beyond safe size.")
    except zipfile.BadZipFile as exc:
        raise IngestionError("Corrupt Office file.") from exc


def extract_file(filename: str, data: bytes) -> Extracted:
    ext = check_upload(filename, len(data))
    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "") for p in reader.pages]
        text = "\n".join(f"[page {i + 1}] {t}" for i, t in enumerate(pages))
        needs_ocr = sum(len(t.strip()) for t in pages) < 50
        if needs_ocr:
            from .ocr import OCRUnavailable, ocr_pdf_pages

            try:
                ocr_text, done = ocr_pdf_pages(data)
                return Extracted(ocr_text, {"pages": len(pages), "ocr_pages": done, "ocr": True})
            except OCRUnavailable as exc:
                return Extracted(text, {"pages": len(pages), "needs_ocr": True, "note": str(exc)})
        return Extracted(text, {"pages": len(pages), "needs_ocr": False})
    if ext == ".docx":
        _check_zip(data)
        doc = DocxDocument(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return Extracted("\n".join(parts), {"paragraphs": len(doc.paragraphs), "tables": len(doc.tables)})
    if ext == ".pptx":
        _check_zip(data)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            slides = sorted(n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
            texts = []
            for i, name in enumerate(slides, 1):
                xml = zf.read(name).decode("utf-8", "ignore")
                words = re.findall(r"<a:t>([^<]*)</a:t>", xml)
                texts.append(f"[slide {i}] " + " ".join(words))
        return Extracted("\n".join(texts), {"slides": len(slides)})
    if ext == ".xlsx":
        _check_zip(data)
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines, rows_total = [], 0
        for ws in wb.worksheets:
            lines.append(f"[sheet {ws.title}]")
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(cells):
                    lines.append(" | ".join(cells))
                    rows_total += 1
        return Extracted("\n".join(lines), {"sheets": len(wb.worksheets), "rows": rows_total})
    if ext == ".csv":
        text = data.decode("utf-8", "ignore")
        rows = list(csv.reader(io.StringIO(text)))
        return Extracted("\n".join(" | ".join(r) for r in rows), {"rows": len(rows)})
    if ext in {".html", ".htm"}:
        return extract_html(data.decode("utf-8", "ignore"))
    if ext in {".png", ".jpg", ".jpeg"}:
        from .ocr import OCRUnavailable, ocr_image_bytes

        try:
            return Extracted(ocr_image_bytes(data), {"ocr": True})
        except OCRUnavailable as exc:
            return Extracted("", {"needs_ocr": True, "note": str(exc)})
    return Extracted(data.decode("utf-8", "ignore"), {})


def extract_html(html: str) -> Extracted:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    meta_desc = ""
    m = soup.find("meta", attrs={"name": "description"})
    if m and m.get("content"):
        meta_desc = m["content"].strip()
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    headings = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2", "h3"])][:40]
    links = len(soup.find_all("a"))
    images = soup.find_all("img")
    return Extracted(
        text,
        {
            "title": title,
            "meta_description": meta_desc,
            "headings": headings,
            "links": links,
            "images": len(images),
            "images_missing_alt": sum(1 for i in images if not i.get("alt")),
            "has_viewport": bool(soup.find("meta", attrs={"name": "viewport"})),
            "has_insecure_forms": any(f.get("action", "").startswith("http://") for f in soup.find_all("form")),
            "word_count": len(text.split()),
        },
    )


# ---- URL fetching -------------------------------------------------------------

def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def validate_url(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise IngestionError("Only http(s) URLs are allowed.")
    if not _is_public_host(parsed.hostname):
        raise IngestionError("URL resolves to a private or unreachable address.")
    return parsed.geturl()


def fetch_url(url: str, timeout: float = 15.0) -> tuple[str, dict]:
    """Fetch a public page, respecting robots.txt. Returns (html, fetch_meta)."""
    safe = validate_url(url)
    parsed = urlparse(safe)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = robotparser.RobotFileParser()
    try:
        rr = httpx.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=timeout, follow_redirects=True)
        rp.parse(rr.text.splitlines() if rr.status_code == 200 else [])
    except httpx.HTTPError:
        rp.parse([])
    if not rp.can_fetch(USER_AGENT, safe):
        raise IngestionError("robots.txt disallows fetching this URL.")
    resp = httpx.get(safe, headers={"User-Agent": USER_AGENT}, timeout=timeout, follow_redirects=True)
    resp.raise_for_status()
    if "text/html" not in resp.headers.get("content-type", ""):
        raise IngestionError("URL did not return HTML.")
    return resp.text, {"final_url": str(resp.url), "status": resp.status_code, "bytes": len(resp.content)}
