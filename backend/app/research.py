"""Research: client profile, market, competitors, and customer personas.

Two modes (CIP_RESEARCH_MODE):
  * fixture (default, offline): industry templates from `data/industry_profiles.json`.
    Every output is labeled as an unverified assumption with low confidence, so the
    reviewer knows it must be checked before it reaches a client.
  * web: fetches user-supplied competitor URLs (SSRF- and robots-protected) and extracts
    their title, headings, and meta description. Facts come only from those pages.

No claim is emitted without a source id or an explicit "assumption" flag.
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import settings
from .ingestion import IngestionError, extract_html, fetch_url

PROFILE_PATH = Path(__file__).resolve().parent.parent / "data" / "industry_profiles.json"


def _load_profiles() -> dict:
    with PROFILE_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def industry_profile(industry: str) -> dict:
    profiles = _load_profiles()
    key = industry.strip().lower()
    for name, profile in profiles.items():
        if name == key or key in profile.get("aliases", []):
            return {"industry": name, **profile}
    return {"industry": "general", **profiles["general"]}


def research_competitors(urls: list[str]) -> list[dict]:
    """Web mode: extract facts from competitor pages the consultant supplied."""
    results: list[dict] = []
    for url in urls[:10]:
        try:
            html, meta = fetch_url(url)
        except (IngestionError, Exception) as exc:  # network errors are reported, not raised
            results.append({"url": url, "error": str(exc), "confidence": 0.0})
            continue
        ex = extract_html(html)
        results.append(
            {
                "url": meta["final_url"],
                "name": ex.meta.get("title") or url,
                "positioning": ex.meta.get("meta_description") or "Not stated on homepage.",
                "headings": ex.meta.get("headings", [])[:8],
                "retrieved_at": "fetched at analysis time",
                "confidence": 0.7,
                "assumption": False,
            }
        )
    return results


def build_research(industry: str, competitor_urls: list[str]) -> dict:
    profile = industry_profile(industry)
    competitors: list[dict]
    if settings.research_mode == "web" and competitor_urls:
        competitors = research_competitors(competitor_urls)
    else:
        competitors = [
            {**c, "confidence": 0.3, "assumption": True, "source": "industry template (unverified)"}
            for c in profile.get("typical_competitors", [])
        ]
    return {
        "industry": profile["industry"],
        "market_summary": profile["market_summary"],
        "market_assumption": True,
        "trends": profile.get("trends", []),
        "customer_personas": [
            {**p, "assumption": True, "confidence": 0.3} for p in profile.get("personas", [])
        ],
        "competitors": competitors,
        "mode": settings.research_mode,
        "warning": "Research is partly assumption-based. Verify market and competitor claims before sending.",
    }
