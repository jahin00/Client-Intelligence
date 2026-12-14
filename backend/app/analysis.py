"""Analysis: requirement extraction, gap detection, website audit, and problem detection.

Everything here is rules-based and deterministic, so results are reproducible and testable.
Each item carries a confidence score and the source ids that support it. The LLM, when
enabled, only rewrites prose; it never invents findings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---- requirement extraction -----------------------------------------------------

REQUIREMENT_CUES = re.compile(
    r"\b(must|shall|should|need|needs|require|required|want|wants|expect|have to|has to|goal|objective)\b",
    re.IGNORECASE,
)

PAGE_TAG = re.compile(r"\[(page|slide|sheet) ([^\]]+)\]")


@dataclass
class Finding:
    title: str
    detail: str
    category: str
    confidence: float
    source_ids: list[str]
    evidence: str = ""
    page: str | None = None

    def as_dict(self) -> dict:
        return {
            "title": self.title,
            "detail": self.detail,
            "category": self.category,
            "confidence": round(self.confidence, 2),
            "source_ids": self.source_ids,
            "evidence": self.evidence[:300],
            "page": self.page,
        }


def extract_requirements(text: str, source_id: str) -> list[Finding]:
    """Pull sentences that express needs, tagging the page or slide they came from."""
    findings: list[Finding] = []
    current_page = None
    seen: set[str] = set()
    for chunk in re.split(r"(?<=[.!?])\s+|\n+", text):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = PAGE_TAG.search(chunk)
        if m:
            current_page = f"{m.group(1)} {m.group(2)}"
            chunk = PAGE_TAG.sub("", chunk).strip()
            if not chunk:
                continue
        if len(chunk) < 25 or len(chunk) > 400:
            continue
        if REQUIREMENT_CUES.search(chunk):
            key = chunk.lower()
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                Finding(
                    title=chunk[:90].rstrip(" ,;:") + ("…" if len(chunk) > 90 else ""),
                    detail="Requirement stated in the client material.",
                    category="requirement",
                    confidence=0.8,
                    source_ids=[source_id],
                    evidence=chunk,
                    page=current_page,
                )
            )
    return findings


# ---- gap analysis -----------------------------------------------------------------

# Each gap: (key, label, keyword patterns that count as "present", why it matters)
GAP_CHECKS: list[tuple[str, str, list[str], str]] = [
    ("budget", "Budget range", [r"\bbudget\b", r"\$\s?\d", r"\bUSD\b", r"\bBDT\b", r"\bcost\b"],
     "Without a budget, the cost estimate can only be a range; scope trade-offs cannot be made."),
    ("timeline", "Timeline or deadline", [r"\bdeadline\b", r"\btimeline\b", r"\blaunch\b", r"\bby (january|february|march|april|may|june|july|august|september|october|november|december)\b", r"\bweeks?\b", r"\bmonths?\b"],
     "No timeline means milestones and staffing cannot be planned."),
    ("goals", "Business goals / success metrics", [r"\bkpi\b", r"\bmetric", r"\bsuccess\b", r"\bconversion\b", r"\bgoal\b", r"\broi\b"],
     "Without measurable success criteria, acceptance cannot be verified."),
    ("users", "Target users and personas", [r"\busers?\b", r"\bcustomers?\b", r"\bpersona", r"\baudience\b", r"\bpatients?\b", r"\bstaff\b"],
     "User flows and feature priorities depend on who uses the product."),
    ("content", "Content and copy ownership", [r"\bcontent\b", r"\bcopy\b", r"\bphotos?\b", r"\bimages?\b", r"\bwriting\b"],
     "Unowned content is the most common cause of launch delays."),
    ("integrations", "Integrations and systems", [r"\bintegrat", r"\bapi\b", r"\bcrm\b", r"\berp\b", r"\bpayment", r"\bgateway\b", r"\bsso\b"],
     "Unknown integrations are the largest source of estimate overrun."),
    ("compliance", "Compliance and data rules", [r"\bgdpr\b", r"\bhipaa\b", r"\bprivacy\b", r"\bcompliance\b", r"\bpci\b", r"\bdata protection\b", r"\bpdpa\b"],
     "Compliance requirements change architecture and hosting choices."),
    ("hosting", "Hosting and maintenance", [r"\bhosting\b", r"\bmaintenance\b", r"\bsupport\b", r"\bsla\b"],
     "Post-launch ownership affects the proposal's total cost."),
]


def detect_gaps(all_text: str) -> list[Finding]:
    gaps: list[Finding] = []
    for key, label, patterns, why in GAP_CHECKS:
        hits = sum(1 for p in patterns if re.search(p, all_text, re.IGNORECASE))
        if hits == 0:
            gaps.append(
                Finding(
                    title=f"Missing: {label}",
                    detail=why,
                    category=f"gap:{key}",
                    confidence=0.85 if hits == 0 else 0.4,
                    source_ids=[],
                )
            )
    return gaps


# ---- website audit ----------------------------------------------------------------

@dataclass
class AuditScore:
    dimension: str
    score: int  # 0-100
    explanation: str


def audit_website(meta: dict) -> list[AuditScore]:
    """Score a page from its extracted HTML metadata. Scores are heuristics, and the UI says so."""
    scores: list[AuditScore] = []

    # SEO basics
    seo = 100
    notes = []
    if not meta.get("title"):
        seo -= 35
        notes.append("missing <title>")
    if not meta.get("meta_description"):
        seo -= 25
        notes.append("missing meta description")
    if len(meta.get("headings", [])) == 0:
        seo -= 25
        notes.append("no headings")
    scores.append(AuditScore("SEO basics", max(seo, 0), "; ".join(notes) or "Title, description, and headings present."))

    # Accessibility
    images = meta.get("images", 0)
    missing_alt = meta.get("images_missing_alt", 0)
    acc = 100
    if images:
        acc -= int(60 * missing_alt / images)
    acc_note = f"{missing_alt} of {images} images lack alt text." if images else "No images found."
    scores.append(AuditScore("Accessibility (images)", max(acc, 0), acc_note))

    # Mobile readiness
    mobile = 100 if meta.get("has_viewport") else 40
    scores.append(AuditScore("Mobile readiness", mobile,
                             "Viewport meta tag present." if meta.get("has_viewport") else "No viewport meta tag; page likely not mobile-optimized."))

    # Content depth
    words = meta.get("word_count", 0)
    content = 100 if words >= 300 else max(int(words / 3), 10)
    scores.append(AuditScore("Content depth", content, f"About {words} words of visible text."))

    # Security
    sec = 100 if not meta.get("has_insecure_forms") else 50
    scores.append(AuditScore("Form security", sec,
                             "Forms submit over HTTPS." if sec == 100 else "A form posts to plain HTTP."))
    return scores


# ---- problem detection -------------------------------------------------------------

def detect_problems(audit: list[AuditScore], gaps: list[Finding], source_ids: list[str]) -> list[Finding]:
    problems: list[Finding] = []
    for a in audit:
        if a.score < 70:
            severity = "high" if a.score < 50 else "medium"
            problems.append(
                Finding(
                    title=f"{a.dimension} is weak ({a.score}/100)",
                    detail=f"{a.explanation} Severity: {severity}.",
                    category="problem",
                    confidence=0.75,
                    source_ids=source_ids,
                    evidence=a.explanation,
                )
            )
    if any(g.category == "gap:compliance" for g in gaps):
        problems.append(
            Finding(
                title="Data-protection requirements are undefined",
                detail="The brief does not state compliance obligations. Hosting, consent, and data storage choices are blocked until this is answered.",
                category="problem",
                confidence=0.7,
                source_ids=[],
            )
        )
    return problems


@dataclass
class ProjectFindings:
    requirements: list[Finding] = field(default_factory=list)
    gaps: list[Finding] = field(default_factory=list)
    audit: list[AuditScore] = field(default_factory=list)
    problems: list[Finding] = field(default_factory=list)
