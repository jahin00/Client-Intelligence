"""Render the proposal (Markdown) to a branded, print-ready PDF with ReportLab."""
from __future__ import annotations

import io
import re

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"\*(.+?)\*")


def _inline(text: str) -> str:
    from html import escape

    text = escape(text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    return _ITAL.sub(r"<i>\1</i>", text)


def markdown_to_pdf(markdown: str, brand: dict | None = None) -> bytes:
    brand = brand or {}
    accent = colors.HexColor(brand.get("primary_color", "#1f4e79"))
    base = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=base["Heading1"], textColor=accent, spaceAfter=8)
    h2 = ParagraphStyle("h2", parent=base["Heading2"], textColor=accent, spaceBefore=12, spaceAfter=4)
    body = ParagraphStyle("body", parent=base["BodyText"], leading=14, spaceAfter=4)
    cell = ParagraphStyle("cell", parent=body, fontSize=8.5, leading=11)

    story: list = []
    bullets: list[str] = []
    table_rows: list[list[str]] = []

    def flush_bullets():
        if bullets:
            story.append(ListFlowable([ListItem(Paragraph(_inline(b), body)) for b in bullets], bulletType="bullet"))
            bullets.clear()

    def flush_table():
        if table_rows:
            data = [[Paragraph(_inline(c), cell) for c in row] for row in table_rows]
            t = Table(data, repeatRows=1, colWidths=None)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story.append(t)
            story.append(Spacer(1, 6))
            table_rows.clear()

    for line in markdown.splitlines():
        if line.startswith("|"):
            if set(line.replace("|", "").strip()) <= {"-", " ", ":"}:
                continue  # separator row
            table_rows.append([c.strip() for c in line.strip().strip("|").split("|")])
            continue
        flush_table()
        if line.startswith("- "):
            bullets.append(line[2:])
            continue
        flush_bullets()
        if line.startswith("# "):
            story.append(Paragraph(_inline(line[2:]), h1))
        elif line.startswith("## "):
            story.append(Paragraph(_inline(line[3:]), h2))
        elif line.strip():
            story.append(Paragraph(_inline(line), body))
    flush_bullets()
    flush_table()

    buf = io.BytesIO()
    footer = brand.get("footer", "")

    def _footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#64748b"))
        canvas.drawString(20 * mm, 12 * mm, footer)
        canvas.drawRightString(A4[0] - 20 * mm, 12 * mm, f"Page {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=20 * mm, bottomMargin=20 * mm, title="Proposal").build(
        story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()
