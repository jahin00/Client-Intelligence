"""Proposal governance primitives: content hashing, provider stamp,
unverified-claim gate, and share-link token handling.

Approval is bound to one artifact version AND the SHA-256 of its canonical
payload. Editing creates a new draft version (pipeline.save_artifact), so an
approval can never silently carry over to changed content; mutating an
approved payload in place is detected because the recomputed hash no longer
matches the approved hash.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

# Share links: 32 random bytes = 256 bits, shown once, stored only as hash.
TOKEN_BYTES = 32
DEFAULT_SHARE_LINK_DAYS = 30
DEFAULT_VALID_DAYS = 30


def canonical_payload_hash(payload: dict) -> str:
    blob = json.dumps(payload or {}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_share_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_expired(dt: datetime | None, now: datetime | None = None) -> bool:
    dt = aware(dt)
    return bool(dt and dt < (now or datetime.now(timezone.utc)))


def expiry(days: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) + timedelta(days=days)


def generator_of(artifact) -> dict:
    gen = (artifact.payload or {}).get("generator") or {}
    if isinstance(gen, dict) and gen.get("provider"):
        return gen
    # Legacy / hand-edited proposals carry no generator record: say so.
    return {"provider": "unknown", "model": None}


def stamp_text(artifact) -> str:
    gen = generator_of(artifact)
    provider = gen.get("provider") or "unknown"
    if provider == "mock":
        who = "deterministic offline mock (rule-based template, not an LLM)"
    elif provider == "ollama":
        who = f"local Ollama model {gen.get('model') or 'unspecified'} (output unverified)"
    elif provider == "unknown":
        who = "unknown (no generator recorded; legacy or hand-edited version)"
    else:
        who = str(provider)
    digest = artifact.approved_content_hash or artifact.content_hash or canonical_payload_hash(artifact.payload)
    return (f"Generated with provider: {who}. Proposal version {artifact.version}. "
            f"Content SHA-256: {digest}.")


def stamp_markdown(markdown: str, artifact) -> str:
    """Append the provider/version/hash stamp unless already present, so it
    survives MD/HTML/DOCX/PDF export and the client portal even after a
    human edit replaced the markdown body."""
    stamp = stamp_text(artifact)
    if stamp in markdown:
        return markdown
    return markdown.rstrip() + "\n\n---\n\n_" + stamp + "_\n"


def unverified_claims(payload: dict) -> list[dict]:
    """Structured claims in a proposal payload that are unverified and sit
    outside an Assumptions section. Claim data only exists when a payload
    carries a `claims` list (research artifacts label assumptions in their
    own payload and are not embedded in proposal markdown)."""
    out = []
    for claim in (payload or {}).get("claims") or []:
        if not isinstance(claim, dict):
            continue
        verified = claim.get("verified")
        status = str(claim.get("status") or "").lower()
        if verified is True or status in ("verified", "sourced", "extracted"):
            continue
        section = str(claim.get("section") or "").lower()
        if "assumption" in section:
            continue
        out.append(claim)
    return out
