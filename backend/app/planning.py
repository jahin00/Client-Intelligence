"""Solution design, feature scoping, estimation, and proposal rendering.

Two effort sources, never mixed (anti-double-count rule, docs/SCOPEIQ_CONTRACT.md):
  * ``cip_band`` (standalone/indicative): S/M/L/XL band hours per role, priced
    with the admin's rate card, lo/working/hi range, plus a gap-driven
    contingency line item (10% + 5% per distinct unresolved gap, capped 35%).
    Past the cap the estimate is flagged range-only / discovery-first.
  * ``scopeiq`` (imported): ScopeIQ owns effort uncertainty (three-point /
    Monte Carlo P50-P80, contingency already derived inside it). CIP takes
    expected/low/high exactly, applies NO band lookup and NO gap contingency,
    and adds only commercial layers: rate, discount, validity, and a recorded
    human quote-point choice on the range.
Band hours and range factors are planning defaults, not benchmarks: no
historical actuals calibrate them. Every estimate carries an input snapshot
so a later rate-card edit cannot change a sent proposal version.
Timeline (band mode): front-end+back-end build in two parallel tracks plus
QA, at 30 productive hours per person per week.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape

ROLES = ["pm", "ux", "frontend", "backend", "qa", "devops"]

# Hours per role for each complexity band.
BAND_HOURS: dict[str, dict[str, int]] = {
    "S": {"pm": 2, "ux": 4, "frontend": 8, "backend": 4, "qa": 3, "devops": 1},
    "M": {"pm": 4, "ux": 8, "frontend": 16, "backend": 12, "qa": 6, "devops": 2},
    "L": {"pm": 8, "ux": 16, "frontend": 32, "backend": 24, "qa": 12, "devops": 4},
    "XL": {"pm": 16, "ux": 32, "frontend": 60, "backend": 48, "qa": 24, "devops": 8},
}
DEFAULT_RATES = {"pm": 40.0, "ux": 35.0, "frontend": 30.0, "backend": 32.0, "qa": 22.0, "devops": 36.0}
# Band range policy: working hours are BAND_HOURS; lo/hi scale them. Policy
# defaults, not measured variance (see module docstring).
BAND_LOW_FACTOR = 0.8
BAND_HIGH_FACTOR = 1.3
CONTINGENCY_FLOOR = 0.10
CONTINGENCY_PER_GAP = 0.05
CONTINGENCY_CAP = 0.35
HOURS_PER_WEEK = 30
DISCOVERY_HOURS = {"pm": 12, "ux": 8, "frontend": 0, "backend": 4, "qa": 0, "devops": 2}


@dataclass
class Feature:
    name: str
    description: str
    priority: str  # must | should | could
    band: str  # S | M | L | XL
    solves: str  # problem title it addresses
    acceptance: list[str]

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# Problem keyword -> solution and feature set.
SOLUTION_LIBRARY: list[tuple[str, dict]] = [
    ("seo", {
        "solution": "SEO foundation and content structure",
        "features": [
            Feature("Page metadata manager", "Title, description, and Open Graph fields per page.", "must", "S",
                    "SEO", ["Every page has a unique title and description"]),
            Feature("Heading and sitemap generator", "Enforces one H1 per page and generates sitemap.xml.", "should", "S",
                    "SEO", ["Sitemap validates against the sitemap schema"]),
        ],
    }),
    ("accessibility", {
        "solution": "Accessibility remediation to WCAG 2.2 AA",
        "features": [
            Feature("Image alt-text enforcement", "CMS blocks publishing images without alt text.", "must", "S",
                    "Accessibility", ["No published image lacks alt text"]),
            Feature("Keyboard and contrast audit fixes", "Fix focus order, color contrast, and ARIA labels.", "must", "M",
                    "Accessibility", ["Automated axe scan has zero critical violations"]),
        ],
    }),
    ("mobile", {
        "solution": "Responsive, mobile-first redesign",
        "features": [
            Feature("Responsive layout system", "Design tokens and breakpoints for all core templates.", "must", "L",
                    "Mobile", ["Core pages pass mobile layout checks at 360px width"]),
            Feature("Mobile navigation", "Accessible menu with touch targets of at least 44px.", "must", "S",
                    "Mobile", ["Menu operable by keyboard and touch"]),
        ],
    }),
    ("content", {
        "solution": "Content management and content strategy",
        "features": [
            Feature("Headless CMS integration", "Editors update copy and images without developer help.", "must", "M",
                    "Content", ["An editor can publish a page without a code change"]),
            Feature("Content calendar and ownership map", "Assigns owners and due dates for each page.", "should", "S",
                    "Content", ["Every page has a named owner"]),
        ],
    }),
    ("form", {
        "solution": "Secure, conversion-focused forms",
        "features": [
            Feature("HTTPS-only forms with validation", "Client and server validation; enforced HTTPS endpoints.", "must", "S",
                    "Form security", ["No form submits over HTTP", "Server rejects invalid input"]),
        ],
    }),
    ("compliance", {
        "solution": "Data-protection and consent layer",
        "features": [
            Feature("Consent manager", "Records consent per purpose with timestamps.", "must", "M",
                    "Compliance", ["Consent records are stored and exportable"]),
            Feature("Data retention and deletion", "Configurable retention with deletion requests.", "should", "L",
                    "Compliance", ["A deletion request removes personal data within the configured window"]),
        ],
    }),
]

CORE_FEATURES = [
    Feature("Analytics dashboard", "Traffic, conversion, and goal tracking with privacy-respecting analytics.", "should", "M",
            "Goals", ["Dashboard shows the agreed KPIs from day one"]),
    Feature("Admin and roles", "Admin, editor, and viewer roles with audit log.", "must", "M",
            "Operations", ["Viewers cannot edit content"]),
]


def design_solutions(problem_titles: list[str], gap_keys: list[str]) -> dict:
    """Map detected problems to solution options and a deduplicated, prioritized feature list."""
    solutions = []
    seen_features: set[str] = set()
    features: list[dict] = []

    def add_feature(f: Feature) -> None:
        if f.name in seen_features:
            return
        seen_features.add(f.name)
        features.append(f.as_dict())

    for keyword, entry in SOLUTION_LIBRARY:
        matched = [p for p in problem_titles if keyword in p.lower() or _related(keyword, p)]
        if not matched:
            continue
        solutions.append({"solution": entry["solution"], "addresses": matched})
        for f in entry["features"]:
            add_feature(f)

    # Core features apply to every engagement. Compliance features appear only via a matched problem.
    for f in CORE_FEATURES:
        add_feature(f)

    if not solutions:
        solutions.append({"solution": "Discovery-led redesign (insufficient evidence yet)", "addresses": []})
    return {"solutions": solutions, "features": features}


def _related(keyword: str, problem: str) -> bool:
    synonyms = {
        "accessibility": ["alt", "wcag", "contrast"],
        "mobile": ["viewport", "responsive"],
        "form": ["form"],
        "content": ["content", "copy"],
        "compliance": ["data-protection", "compliance", "privacy"],
        "seo": ["title", "description", "headings"],
    }
    return any(s in problem.lower() for s in synonyms.get(keyword, []))


def estimate(features: list[dict], rates: dict[str, float] | None,
             unresolved_gaps: int | None = None, currency: str = "USD",
             gap_keys: list[str] | None = None, discount_pct: float = 0.0) -> dict:
    """Standalone band estimate (effort_source=cip_band).

    Gaps are counted by distinct key when keys are supplied, so two detectors
    flagging the same missing item cannot inflate contingency twice.
    """
    rates = {**DEFAULT_RATES, **(rates or {})}
    if gap_keys is not None:
        distinct_gaps = sorted({str(k) for k in gap_keys if str(k).strip()})
    else:
        distinct_gaps = [f"gap-{i + 1}" for i in range(max(0, unresolved_gaps or 0))]
    gap_count = len(distinct_gaps)
    discount_pct = min(max(float(discount_pct or 0.0), 0.0), 90.0)

    hours = {r: 0.0 for r in ROLES}
    for role, h in DISCOVERY_HOURS.items():
        hours[role] += h
    included = []
    for f in features:
        if f.get("priority") == "could":
            continue  # "could" items are optional and excluded from the base estimate
        included.append(f)
        for role, h in BAND_HOURS[f["band"]].items():
            hours[role] += h

    def priced(scale: float) -> float:
        return sum(hours[r] * scale * rates[r] for r in ROLES)

    subtotal_low, subtotal_working, subtotal_high = (
        priced(BAND_LOW_FACTOR), priced(1.0), priced(BAND_HIGH_FACTOR))
    uncapped_pct = CONTINGENCY_FLOOR + CONTINGENCY_PER_GAP * gap_count
    contingency_pct = min(uncapped_pct, CONTINGENCY_CAP)
    capped = uncapped_pct > CONTINGENCY_CAP
    contingency_amount = subtotal_working * contingency_pct
    discount_amount = (subtotal_working + contingency_amount) * discount_pct / 100.0
    total_working = subtotal_working + contingency_amount - discount_amount
    keep = 1.0 - discount_pct / 100.0
    cost_low = round(subtotal_low * keep, 2)
    cost_high = round((subtotal_high + subtotal_high * contingency_pct) * keep, 2)

    dev_hours = hours["frontend"] + hours["backend"]
    build_weeks = math.ceil(max(hours["frontend"], hours["backend"]) / HOURS_PER_WEEK) if dev_hours else 0
    qa_weeks = math.ceil(hours["qa"] / HOURS_PER_WEEK) if hours["qa"] else 0
    timeline_weeks = max(1, math.ceil(hours["pm"] / HOURS_PER_WEEK) + build_weeks + qa_weeks)
    total_hours = sum(hours.values())

    snapshot = {
        "effort_source": "cip_band",
        "bands": {b: dict(v) for b, v in BAND_HOURS.items()},
        "band_range_factors": {"low": BAND_LOW_FACTOR, "working": 1.0, "high": BAND_HIGH_FACTOR},
        "discovery_hours": dict(DISCOVERY_HOURS),
        "rates": dict(rates),
        "gap_keys": distinct_gaps,
        "features": [{"name": f.get("name"), "priority": f.get("priority"),
                      "band": f.get("band")} for f in included],
        "params": {"contingency_floor": CONTINGENCY_FLOOR,
                   "contingency_per_gap": CONTINGENCY_PER_GAP,
                   "contingency_cap": CONTINGENCY_CAP,
                   "discount_pct": discount_pct,
                   "hours_per_week": HOURS_PER_WEEK, "currency": currency},
    }
    return {
        "effort_source": "cip_band",
        "currency": currency,
        "hours_by_role": {r: round(h, 1) for r, h in hours.items()},
        "hours_low_by_role": {r: round(h * BAND_LOW_FACTOR, 1) for r, h in hours.items()},
        "hours_high_by_role": {r: round(h * BAND_HIGH_FACTOR, 1) for r, h in hours.items()},
        "hours": {"low": round(total_hours * BAND_LOW_FACTOR, 1),
                  "working": round(total_hours, 1),
                  "high": round(total_hours * BAND_HIGH_FACTOR, 1)},
        "total_hours": round(total_hours, 1),
        "rates": rates,
        "base_cost": round(subtotal_working, 2),
        "subtotal": {"low": round(subtotal_low, 2), "working": round(subtotal_working, 2),
                     "high": round(subtotal_high, 2)},
        "contingency_pct": round(contingency_pct * 100),
        "contingency": {
            "pct": round(contingency_pct * 100, 2),
            "uncapped_pct": round(uncapped_pct * 100, 2),
            "cap_pct": round(CONTINGENCY_CAP * 100, 2),
            "capped": capped,
            "amount": round(contingency_amount, 2),
            "gap_count": gap_count,
            "gap_keys": distinct_gaps,
            "basis": "10% + 5% per distinct unresolved gap, capped at 35% (policy, not calibrated)",
        },
        "discount": {"pct": discount_pct, "amount": round(discount_amount, 2)},
        "line_items": [
            {"label": "Base effort (working)", "amount": round(subtotal_working, 2)},
            {"label": f"Contingency {round(contingency_pct * 100)}%", "amount": round(contingency_amount, 2)},
            {"label": f"Discount {discount_pct:g}%", "amount": round(-discount_amount, 2)},
            {"label": "Total (working)", "amount": round(total_working, 2)},
        ],
        "cost_low": cost_low,
        "cost_working": round(total_working, 2),
        "cost_high": cost_high,
        "range_only": capped,
        "quotable_point": not capped,
        "recommendation": ("Range only — discovery phase first: unresolved gaps exceed the "
                           "contingency cap, so a point quote would hide unquotable scope."
                           if capped else None),
        "timeline_weeks": timeline_weeks,
        "input_snapshot": snapshot,
        "assumptions": [
            "Hours follow the complexity bands S/M/L/XL (planning defaults, not benchmarks) "
            "and are editable by the consultant.",
            "Client provides content, approvals within 2 business days, and hosting access.",
            f"Contingency of {round(contingency_pct * 100)}% reflects {gap_count} distinct "
            f"unresolved gap(s)" + (" and is capped at 35%." if capped else "."),
        ],
        "exclusions": ["Ongoing hosting and maintenance", "Third-party licence fees",
                       "Content writing and photography"],
    }


QUOTE_POINTS = ("low", "expected", "p50", "p80", "high")


def estimate_from_scopeiq(effort: dict, *, hourly_rate: float, currency: str,
                          discount_pct: float = 0.0, quote_point: str = "p50",
                          chosen_by: str = "", chosen_at: str | None = None,
                          rate_source: str = "commercial_rate_card",
                          assumptions: list[str] | None = None,
                          exclusions: list[str] | None = None,
                          timeline_weeks: float | None = None) -> dict:
    """Imported estimate (effort_source=scopeiq).

    ScopeIQ effort is taken exactly; CIP adds no bands and no contingency
    (ScopeIQ already derived contingency inside its P50/P80). Commercial
    layers only: rate, discount, and the recorded human quote-point choice.
    Price at the quote point is exactly hours x rate x (1 - discount).
    """
    if quote_point not in QUOTE_POINTS:
        raise ValueError(f"quote_point must be one of {QUOTE_POINTS}")
    discount_pct = min(max(float(discount_pct or 0.0), 0.0), 90.0)
    hpd = float(effort["hours_per_day"])
    days = {"low": float(effort["low"]), "expected": float(effort["expected"]),
            "p50": float(effort.get("p50", effort["expected"])),
            "p80": float(effort.get("p80", effort["high"])),
            "high": float(effort["high"])}
    hours = {k: round(v * hpd, 2) for k, v in days.items()}
    keep = 1.0 - discount_pct / 100.0

    def price(point: str) -> float:
        return round(hours[point] * float(hourly_rate) * keep, 2)

    base = round(hours[quote_point] * float(hourly_rate), 2)
    discount_amount = round(base * discount_pct / 100.0, 2)
    snapshot = {
        "effort_source": "scopeiq",
        "effort": dict(effort),
        "commercial": {"hourly_rate": float(hourly_rate), "currency": currency,
                       "discount_pct": discount_pct, "rate_source": rate_source,
                       "quote_point": quote_point, "chosen_by": chosen_by,
                       "chosen_at": chosen_at},
    }
    return {
        "effort_source": "scopeiq",
        "currency": currency,
        "hours_by_role": {"blended": hours[quote_point]},
        "hours": {"low": hours["low"], "working": hours[quote_point], "high": hours["high"],
                  "expected": hours["expected"], "p50": hours["p50"], "p80": hours["p80"]},
        "effort_days": days,
        "total_hours": hours[quote_point],
        "rates": {"blended": float(hourly_rate)},
        "rate_source": rate_source,
        "base_cost": base,
        "subtotal": {"low": price("low"), "working": base, "high": price("high")},
        "contingency_pct": 0,
        "contingency": {"pct": 0, "amount": 0.0, "gap_count": 0, "gap_keys": [],
                        "basis": "None added by CIP: ScopeIQ effort already includes its "
                                 "derived contingency (contingency_included="
                                 f"{bool(effort.get('contingency_included'))})."},
        "discount": {"pct": discount_pct, "amount": discount_amount},
        "line_items": [
            {"label": f"Imported effort at {quote_point} ({hours[quote_point]:g} h x "
                      f"{currency} {float(hourly_rate):,.2f})", "amount": base},
            {"label": "Contingency (CIP)", "amount": 0.0},
            {"label": f"Discount {discount_pct:g}%", "amount": round(-discount_amount, 2)},
            {"label": "Total (quote point)", "amount": price(quote_point)},
        ],
        "cost_low": price("low"),
        "cost_working": price(quote_point),
        "cost_high": price("high"),
        "quote_point": quote_point,
        "quote_choice": {"point": quote_point, "chosen_by": chosen_by,
                         "chosen_at": chosen_at,
                         "note": "Human quote-point choice on the imported range; "
                                 "not an automated price."},
        "range_only": False,
        "quotable_point": True,
        "recommendation": None,
        "timeline_weeks": timeline_weeks,
        "input_snapshot": snapshot,
        "assumptions": assumptions or [
            "Effort imported from ScopeIQ (three-point/Monte Carlo range, uncalibrated); "
            "CIP added no band estimate and no contingency."],
        "exclusions": exclusions or ["Ongoing hosting and maintenance",
                                     "Third-party licence fees"],
    }


DEFAULT_TEMPLATE = """# Proposal for {{client_name}}
*Prepared {{date}}*

## 1. Executive summary
{{executive_summary}}

## 2. Problems identified
{{problems}}

## 3. Proposed solution
{{solutions}}

## 4. Scope
{{scope}}

## 5. Timeline
{{timeline}}

## 6. Pricing
{{pricing}}

## 7. Assumptions
{{assumptions}}

## 8. Exclusions
{{exclusions}}

## 9. Open questions
{{open_questions}}
"""

PLACEHOLDERS = [
    "client_name", "date", "executive_summary", "problems", "solutions", "scope", "timeline",
    "pricing", "assumptions", "exclusions", "open_questions",
]


def _pricing_text(e: dict) -> str:
    lines = [f"- Estimated range: **{e['currency']} {e['cost_low']:,.2f} – {e['cost_high']:,.2f}**"]
    if e.get("effort_source") == "scopeiq":
        lines.append(f"- Quote point: {e.get('quote_point', 'p50')} "
                     f"({e['currency']} {e.get('cost_working', 0):,.2f}); effort imported from "
                     "ScopeIQ, no CIP contingency added. "
                     f"Total effort at quote point: {e['total_hours']} hours.")
    else:
        lines.append(f"- Includes {e['contingency_pct']}% contingency as a separate line item. "
                     f"Total effort (working): {e['total_hours']} hours.")
        if e.get("range_only"):
            lines.append("- **Range only — discovery phase first.** Unresolved gaps exceed the "
                         "contingency cap; this is not a point quote.")
    return "\n".join(lines)


def render_proposal_markdown(ctx: dict, template: str | None = None) -> str:
    """Render a proposal from approved artifacts. `template` lets the consultant customize the layout.

    Placeholders such as {{pricing}} are filled from the estimate. Unknown placeholders are left as written,
    so a typo is visible in the output rather than silently dropped.
    """
    e = ctx["estimate"]
    sections = {
        "client_name": ctx["client_name"],
        "date": datetime.now(timezone.utc).strftime("%d %B %Y"),
        "executive_summary": ctx.get("executive_summary")
        or f"This proposal addresses {len(ctx['problems'])} identified issue(s) and sets out a phased plan to resolve them.",
        "problems": "\n".join(f"- **{p['title']}** — {p['detail']}" for p in ctx["problems"]) or "- None identified.",
        "solutions": "\n".join(
            f"- **{x['solution']}**" + (f" (addresses: {', '.join(x['addresses'])})" if x["addresses"] else "")
            for x in ctx["solutions"]),
        "scope": "\n".join(
            ["| Feature | Priority | Size | Acceptance |", "|---|---|---|---|"]
            + [f"| {f['name']} | {f['priority']} | {f.get('band') or f.get('traceability_id') or '—'} | {'; '.join(f.get('acceptance') or [])} |" for f in ctx["features"]]),
        "timeline": (f"Estimated duration: **{e['timeline_weeks']} weeks** including discovery, build, and QA."
                     if e.get("timeline_weeks") else "Estimated duration: to be confirmed in discovery."),
        "pricing": _pricing_text(e),
        "assumptions": "\n".join(f"- {a}" for a in e["assumptions"]),
        "exclusions": "\n".join(f"- {x}" for x in e["exclusions"]),
        "open_questions": "\n".join(f"- {q}" for q in ctx.get("open_questions", [])) or "- None.",
    }
    out = template or DEFAULT_TEMPLATE
    for key, value in sections.items():
        out = out.replace("{{" + key + "}}", str(value))
    return out.rstrip() + "\n"


def render_proposal_html(markdown: str, brand: dict) -> str:
    """Minimal, accessible HTML export. Brand colors come from project settings."""
    color = escape(brand.get("primary_color", "#1f4e79"))
    body_parts: list[str] = []
    in_table = False
    header_done = False
    for line in markdown.splitlines():
        if line.startswith("|"):
            if "---" in line:
                header_done = True
                continue
            if not in_table:
                body_parts.append("<table>")
                in_table, header_done = True, False
            cells = [c.strip() for c in line.strip("|").split("|")]
            tag = "td" if header_done else "th"
            body_parts.append("<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c in cells) + "</tr>")
            continue
        if in_table:
            body_parts.append("</table>")
            in_table = False
        if line.startswith("# "):
            body_parts.append(f"<h1>{escape(line[2:])}</h1>")
        elif line.startswith("## "):
            body_parts.append(f"<h2>{escape(line[3:])}</h2>")
        elif line.startswith("- "):
            body_parts.append(f"<li>{escape(line[2:])}</li>")
        elif line.strip():
            body_parts.append(f"<p>{escape(line)}</p>")
    if in_table:
        body_parts.append("</table>")
    html_body = "\n".join(body_parts)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Proposal</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;line-height:1.55;color:#1d1d1f}}
h1,h2{{color:{color}}} table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #ccc;padding:.4rem;text-align:left}}
</style></head><body>
<main>{html_body}</main></body></html>"""
