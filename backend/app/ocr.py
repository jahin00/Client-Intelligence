"""OCR for images and scanned PDFs.

Engine: RapidOCR 3.x (ONNX models bundled in the package, no system Tesseract, no download).
OCR is an optional install (requirements-ocr.txt). If it is missing, the app still runs and flags
scanned files for review instead of reading them.
Scanned PDFs are rendered page by page with pypdfium2 and then OCR'd.
Engine loads lazily once per process; if OCR is unavailable the caller gets a clear reason, not a crash.
"""
from __future__ import annotations

import io
import threading

_engine = None
_lock = threading.Lock()
MAX_OCR_PAGES = 50


class OCRUnavailable(RuntimeError):
    pass


def _get_engine():
    global _engine
    with _lock:
        if _engine is None:
            try:
                from rapidocr import RapidOCR
            except ImportError as exc:  # optional package not installed
                raise OCRUnavailable("OCR is not installed. Run the launcher again or install requirements-ocr.txt.") from exc
            _engine = RapidOCR()
        return _engine


def ocr_image_bytes(data: bytes) -> str:
    from PIL import Image

    engine = _get_engine()
    image = Image.open(io.BytesIO(data)).convert("RGB")
    out = engine(_to_array(image))
    if out is None or not out.txts:
        return ""
    # Keep reading order: top-to-bottom, then left-to-right, using each box's top-left corner.
    items = sorted(zip(out.boxes, out.txts), key=lambda item: (round(item[0][0][1] / 12), item[0][0][0]))
    return "\n".join(text for _, text in items)


def _to_array(image):
    import numpy as np

    return np.asarray(image)


def ocr_pdf_pages(data: bytes) -> tuple[str, int]:
    """Render each page to an image and OCR it. Returns (text, pages_processed)."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    parts: list[str] = []
    n = min(len(doc), MAX_OCR_PAGES)
    for i in range(n):
        page = doc[i]
        bitmap = page.render(scale=3).to_pil()  # about 216 DPI; low-resolution pages are missed by the detector
        buf = io.BytesIO()
        bitmap.save(buf, format="PNG")
        text = ocr_image_bytes(buf.getvalue())
        parts.append(f"[page {i + 1}] {text}")
    return "\n".join(parts), n
