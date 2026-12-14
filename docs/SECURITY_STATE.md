# Security state — what is actually enforced, and what is not

This document exists so nobody (including a future maintainer, a reviewer, or
the owner demoing this project) claims security that is not there. It describes
the code as it is, not as it is planned to be.

## The short version

This is a **single-user local application with no sign-in**. Anyone who can
reach the API can do everything the owner can do, including reading every
client's data, changing rates and settings (including stored API keys' presence),
approving proposals, and creating share links. It is safe to run the way it is
designed to run — desktop app bound to 127.0.0.1 on the owner's machine — and
**not safe to expose to a network or the internet as-is**.

## What exists today

| Control | Real? | Detail |
|---|---|---|
| Authentication (who are you?) | **No** | No users table, no passwords, no sessions, no tokens for the main API. `current_role()` in `backend/app/main.py` always returns `"admin"`. |
| Role authorisation (may this role do this?) | Plumbing only | `require("admin", ...)` now genuinely checks role membership server-side and returns 403 for a role not listed (tested). But because identity is fixed at `admin`, every real request passes every check. This becomes meaningful only when real authentication supplies the role. |
| Optional shared API key | Yes, opt-in | If `CIP_API_KEY` is set, routes using `require(...)` demand a matching `X-API-Key` header (constant-time comparison, 401 otherwise). It is one shared secret, not per-user identity, and the bundled web UI does not send it — enabling it is for headless/API use and will break the UI until the UI gains a key field. The desktop app does not need it. |
| Client isolation (portal) | Yes, per link | Share links are 256-bit tokens (`secrets.token_urlsafe(32)`) shown once and stored only as SHA-256 hashes, each bound to one immutable approved proposal version, expiring (default 30 days) and revocable. `GET /api/portal/{token}` serves exactly that version read-only (noindex/no-referrer/no-store headers) and 404s for unknown/expired/revoked tokens. Anyone holding a live link can read that one version; there is no per-client account. The token authorizes no staff route. |
| Client isolation (main API) | **No** | There is no per-client or per-user scoping in the main API. All projects are visible to whoever reaches the API. Portal tokens are no longer returned by project responses (hash-only storage), but API access still implies full staff access, including creating new links. |
| Approval gate | Yes | Export, share, share-link, and the lifecycle transition to `sent` all require the current proposal version to be approved on exactly its current content (approval bound to version + SHA-256 payload hash; edits create a new draft version and re-lock the gate; in-place tampering is caught by hash mismatch). Unverified structured claims outside Assumptions block approval unless explicitly acknowledged. This is a workflow control, not an access control: the same unauthenticated caller can approve. |
| Audit trail | Yes, but actor is nominal | Actions are logged with actor strings like `user:admin` / `system:portal`. With no sign-in, `user:admin` means "whoever was at the machine", not a verified person. Approval and lifecycle history tables have the same limit. |
| Transport / binding | Local only by design | Desktop mode binds 127.0.0.1. **Docker mode is network-reachable**: the API binds 0.0.0.0 inside its container (`backend/Dockerfile`) and `docker-compose.yml` publishes the web port (8080), whose nginx proxies `/api/` to the API — so anyone who can reach that port has full unauthenticated admin access (the compose file itself warns about this). CORS only allows localhost:5173 origins, which limits browser-based abuse from other sites but does nothing against direct API calls. |
| Secrets at rest | Plaintext in local DB | Figma token and search API key are stored in the local SQLite database (`app_settings`), never returned by the API (only `*_set` booleans). Anyone with the database file or API access to settings-write can replace them. |
| Upload / URL safety | Yes | Extension/size/zip-bomb checks, SHA-256 dedup, SSRF guard blocking private addresses for URL fetch. Unrelated to identity, listed for completeness. |

## Consequences to state plainly

- **Do not port-forward, tunnel, or deploy this to a shared server** without
  adding authentication first (or, at minimum, setting `CIP_API_KEY` and
  putting TLS in front — and even then it is one shared secret for full admin
  access, with the portal links as bearer credentials).
- Portal "viewed" tracking counts the owner opening their own share link;
  with no sign-in there is no way to tell owner from client.
- `view_count`, approval actors, and lifecycle actors are operational records,
  not evidence of who did what.

## What real multi-user support would require (not built)

1. A users table with hashed passwords (or an external IdP), login, and
   session/token issuance; `current_role()` replaced by the authenticated
   principal.
2. Per-user/per-client ownership on projects and server-side scoping on every
   query (today queries assume one trusted caller).
3. Role assignment (admin/consultant/client) attached to users; the existing
   `require(...)` checks then become real authorisation.
4. Optional per-link passwords. (Share-token expiry/revocation, hash-only
   storage, and removal from project responses are done.)
5. TLS, secret management for stored API keys, and a data-retention policy
   (see `docs/REQUIREMENTS.md`).

Until then, the honest description is: **single-user local app; portal links
are the only client-facing access control; roles are enforced plumbing with
no authenticated identity behind them.**

## Hosting-readiness checklist (all must be checked before any hosting claim)

- [x] Portal tokens hashed, scoped to one immutable version, expiring, revocable
- [x] Approval bound to version + content hash; edits invalidate
- [x] SSRF guard, upload type/size/zip-bomb checks, SHA-256 dedup
- [ ] Real authentication (users, hashed passwords or IdP, sessions)
- [ ] Per-user/per-client scoping on every main-API query
- [ ] TLS, secret management for stored API keys, data-retention policy
- [ ] Rate limiting, CORS lockdown for hosted origins, non-root container audit
- [ ] Dependency audit (pip-audit / npm audit) in CI

Until every box is checked: **localhost single-user only. Decline hosting.**
