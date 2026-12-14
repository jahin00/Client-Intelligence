# Client Intelligence & Proposal Platform

Turns a client's briefs, documents, and websites into a reviewed, scoped proposal with cost and timeline estimates.
Routine analysis is automated. **A person approves every proposal before it can be exported or shared.**

Built as a production-style system and a portfolio project. It has no paid API dependencies: the default LLM
provider is a deterministic offline mock, and an optional local model runs through Ollama.

> **Honesty box — read first.** This is a **single-user localhost desktop app with no sign-in**: identity is
> fixed at admin, so role checks are enforced plumbing, not a security boundary. The default "LLM" is a
> **deterministic offline mock, not a language model**; every export and portal page is stamped with the
> provider that produced it. Estimates are planning heuristics (banded hours × editable rate card, capped
> gap-based contingency), not calibrated forecasts. **Do not host or port-forward it** — see
> [docs/SECURITY_STATE.md](docs/SECURITY_STATE.md). Version 2.0.0; every number claimed here is traced in
> [CLAIMS.md](CLAIMS.md).

## ScopeIQ boundary

ScopeIQ (sibling project) owns requirements, scoping, estimability and effort (PERT P50/P80) and exports a
versioned ProjectModel JSON. This platform owns the commercial layer: rate card, discount, validity,
proposal lifecycle, approval gate, client portal and analytics. Importing a ScopeIQ model
(`POST /api/projects/{id}/scopeiq/import`, or paste/upload in the Deal tab) uses its effort exactly —
**no band lookup and no second contingency on top of ScopeIQ's** — while standalone estimates use
`effort_source: cip_band` with lo/working/hi ranges. The two are never mixed; see
[docs/SCOPEIQ_CONTRACT.md](docs/SCOPEIQ_CONTRACT.md).

## Stack (chosen)

| Layer | Choice | Why |
|---|---|---|
| API | FastAPI + Pydantic | Typed contracts, OpenAPI docs, fast to test |
| Data | SQLAlchemy 2 (SQLite by default, PostgreSQL via `CIP_DATABASE_URL`) | Same code path for dev and production |
| Jobs | In-process worker with persisted job rows, retries, and backoff | No broker needed for one node; swap for Celery/RQ at scale |
| Parsing | pypdf, python-docx, openpyxl, zip-based PPTX reader, BeautifulSoup | Covers the requested formats without external services |
| AI | Pluggable provider: `mock` (default) or `ollama` (local) | No API keys required; the rules engine works without any model |
| Frontend | React 18, TypeScript, Vite, Tailwind, react-three-fiber | Standard, typed, fast builds, 3D lazy-loaded |
| Ops | Docker Compose, nginx, GitHub Actions | One command to run; CI runs tests, typecheck, and build |

## Run it (desktop app, no browser)

| Your system | Do this |
|---|---|
| macOS | Double-click **`Launch.command`** |
| Windows | Double-click **`launch.bat`** |
| Linux | Run **`./launch.sh`** |

The app opens in its own window. Everything runs on your computer: the server listens only on 127.0.0.1 and
data is stored in `backend/data`. There is no sign-in.

First run: installs Python packages and builds the interface (about a minute; needs Python 3.11+ and Node.js 20+).
Later runs open in seconds.

Linux needs a native web view for the window. Install one of: `sudo apt install python3-gi gir1.2-webkit2-4.1`
(GTK) or `sudo apt install python3-pyqt5 python3-pyqt5.qtwebengine` (Qt).

Live web research (optional): open Settings, choose Brave Search or Tavily, and paste your API key. The key stays
on this computer. Then use "Web research" on a project. Off by default.

Local AI model (optional): set `CIP_LLM_PROVIDER=ollama` before launching, with Ollama running on this machine.

## Tests

```bash
cd backend && pytest -q          # 68 tests: parsing, OCR on a scanned PDF, SSRF guard, analysis, estimation, approval, share links, Figma parsing, upgrade of old databases, lifecycle transitions, analytics math, role/API-key guard
cd frontend && npm run typecheck && npm test && npm run build
```

## How the pipeline works

1. **Intake.** Upload a file (PDF, DOCX, PPTX, XLSX, CSV, HTML, TXT, images) or fetch a public URL. Uploads are
   checked for type, size, zip-bomb ratio, and duplicates (SHA-256). URLs are checked against private
   addresses (SSRF) and robots.txt.
2. **Analyze.** Extracts requirements with page or slide references, detects missing information (budget,
   timeline, goals, users, content, integrations, compliance, hosting), audits website HTML (SEO, accessibility,
   mobile readiness, content depth, form security), and turns weak scores into problems with severity.
3. **Research.** Industry profile, market summary, trends, personas, and competitors. Offline mode labels all
   of it as an unverified assumption. Web mode extracts facts only from competitor URLs the consultant supplies.
4. **Design.** Maps problems to solution options and a prioritized feature list (must / should / could), each
   with acceptance criteria.
5. **Estimate.** Hours per role from S/M/L/XL complexity bands, priced with the editable rate card. Contingency
   grows with unresolved gaps (10% + 5% per gap, capped at 35%). Timeline uses a two-track build plus QA.
6. **Propose.** Generates a proposal (summary, problems, solution, scope, timeline, pricing, assumptions,
   exclusions, open questions). Every edit creates a new version. The AI original stays in the audit trail.
7. **Review and approve.** Export (Markdown, HTML, DOCX) and the client portal are blocked until a reviewer
   approves the proposal. The API returns 409 otherwise.

## Client lifecycle, versioning, and proposal analytics

Every project carries a client-to-proposal lifecycle stage, separate from the pipeline status:

```
lead → qualified → discovery → proposal_draft → internal_review → sent → viewed
     → revision → internal_review → sent … → accepted → handover
     (rejected is reachable from any open stage; rejected → lead reopens)
```

- **Validated transitions.** `POST /api/projects/{id}/lifecycle/transition` rejects illegal jumps with 409
  and the allowed next stages; moving to `sent` also requires an approved proposal. `GET .../lifecycle`
  returns the current stage, allowed transitions, timestamps, and the full transition history.
- **Automatic advances.** Analysis moves a project to `discovery`, proposal generation to `proposal_draft`,
  approval to `internal_review`, sharing to `sent` (stamping `sent_at`), and the client's first portal open
  to `viewed` (stamping `first_viewed_at`, counting every view). Editing or regenerating a proposal after
  sending starts a `revision` round; during internal review it restarts the review. System actions only
  ever move the stage forward, so a scheduled re-audit never drags a sent or won project backwards.
- **Versioning and approvals.** Proposal versions increment on every regeneration or human edit and are all
  kept (`GET /api/projects/{id}/proposal/versions`). Every internal review decision — approve or reject,
  who, when, which version, note — is recorded (`GET /api/projects/{id}/approvals`,
  `POST /api/artifacts/{id}/reject`).
- **Analytics.** `GET /api/analytics/proposals` reports deal-level metrics (unit is the deal, never the
  proposal version): funnel counts, win rate `accepted/(accepted+lost)` with open/rejected excluded and
  counted, sent→accepted, view and revision rates, stage conversion, median time in stage (completed
  visits; open visits separate), cohorts by first-sent and lead-created month, sent value priced from the
  sent version's estimate snapshot, and open/won/lost pipeline value. Every metric carries numerator,
  denominator, `open_excluded`, `definition_id` and definition text; see
  [docs/METRIC_DICTIONARY.md](docs/METRIC_DICTIONARY.md). Projects that
  reached a stage before lifecycle tracking existed keep NULL timestamps: they count in the funnel but not
  in timed averages, and the payload's `coverage` block says how much of each count is timestamp-backed.
  Nothing is backdated or invented.
- **Old databases** upgrade in place: new columns and tables are added on startup and each existing project
  gets the stage its old status implies (sent → sent, won → accepted, and so on).

The web UI shows this: a **Deal board** (`/deals`, columns by stage, transition buttons rendered only from
the server's allowed transitions, lost-reason modal), a **Deal tab** on each project (blockers panel,
event timeline, approval attestation, version diff vs previous or AI original, estimate basis and frozen
input snapshot, ScopeIQ import), and an **Analytics page** (`/analytics`, every metric with numerator,
denominator, open-excluded count and definition). First run seeds four **synthetic demo deals** (bannered
as synthetic in the UI): a lead, a deal in internal review whose unapproved proposal demonstrably hits the
409 send gate, an accepted deal, and a lost deal with reason. Reset them from the board or
`POST /api/demo/reset`; real projects are untouched. Demo data is never a result.

## Roles

There is no sign-in. The app is for one user on their own machine, and anyone who can reach the API is
effectively admin. Role checks are enforced server-side but identity is fixed at admin, so they are plumbing
for future authentication, not a security boundary. The client portal's per-project share token is the one
real client-facing access control, and an optional `CIP_API_KEY` shared secret can guard the API for
headless use. **Read [docs/SECURITY_STATE.md](docs/SECURITY_STATE.md) before exposing this to any network** —
Docker mode publishes a web port that proxies the unauthenticated API.

## Trust and safety controls

- **Human gate:** no export or share without an approved proposal.
- **Traceability:** each finding has a confidence score and source IDs. Gap and audit findings say they are
  heuristics. The 3D view and the list use the same data.
- **Audit trail:** every AI output, edit, approval, export, and rate change is logged with actor and time.
- **Budget cap:** a per-project AI token budget returns 429 when reached.
- **Share links:** anyone with a share link can read the approved proposal. Revoke a link to stop access.
- **Failure handling:** a down LLM never fails a pipeline (templates are used). Failed jobs retry and show the error.
- **Accessibility:** the 3D view has a full list alternative and respects reduced motion. Keyboard focus is
  visible, and tabs use ARIA roles.
- **Local only:** the desktop app binds to 127.0.0.1 and is not reachable from the network.

## Status against the requirements

| Area | Status |
|---|---|
| Projects, versioning, audit trail | Done |
| Ingestion: PDF, DOCX, PPTX, XLSX, CSV, HTML, URL, images, dedup, upload checks | Done |
| OCR for images and scanned PDFs (RapidOCR, runs locally, no key) | Done. First OCR use downloads the models once. |
| Requirement extraction with page or slide references | Done (rules-based) |
| Gap detection and missing-information report | Done |
| Website audit and problem detection | Done (heuristic scores, labeled as such) |
| Figma import (file link → analyzed text, frames, components) | Done. Needs your Figma token in Settings and the file shared with that account. Tested with recorded API responses; not yet tested against a live Figma file. |
| Scheduled re-audits with score-drop alerts | Done. Runs while the app is open. Closed app = no re-audit. |
| Alerts page and unread count | Done |
| Solutions, features, user-flow descriptions | Done as structured lists. Diagrams are not generated. |
| Estimation with editable rate card and timeline | Done. Band mode gives lo/working/hi ranges with contingency as its own line; ScopeIQ import mode adds no second contingency. Input snapshot frozen per proposal version. |
| Proposal templates (editable layout in Settings) | Done |
| Branding (accent color, company name, footer) | Done |
| Proposal export: PDF, DOCX, HTML, Markdown | Done |
| Approval gate and read-only share links | Done. Approval bound to version + content hash; share links are 256-bit tokens stored hashed, bound to one immutable approved version, expiring and revocable. |
| 3D overview with 2D list alternative | Done (basic radial scene) |
| Desktop app window (no browser) | Done. Verified headless; the window itself has not been opened on a screen in testing. |
| Live web research (Brave Search or Tavily, your key) | Done. Off by default. Three queries per run. Results are stored as unverified snippets with their source links and are not used in proposals unless a reviewer copies them in. Tested against the providers' documented request and response formats, with mocked responses. Not yet tested with a live key. |
| Client lifecycle (lead → handover, plus lost) | Done (API + UI). Validated transitions (full 144-pair matrix tested), hash-bound approval, valid_until expiry, revision re-approval, event timeline, deal board. |
| Proposal analytics | Done (API + UI). Deal-unit metrics with numerator/denominator/definition, win rate accepted/(accepted+lost), cohorts, sent value from sent-version snapshot. See docs/METRIC_DICTIONARY.md. |
| Versioning and approval history | Done. Versions increment on edit/regeneration; every approve/reject decision recorded with actor, time, version, note. |
| Sign-in and roles | **Removed** by request. Single-user on your machine; role checks enforced server-side but identity fixed at admin. Optional `CIP_API_KEY` shared-secret guard for headless use. See docs/SECURITY_STATE.md. |
| Multi-tenant isolation | Not built. Portal share tokens isolate one approved proposal per link; the main API has no per-client scoping. Not needed for a single-user desktop app; required before any networked deployment. |


## Status: tested / untested / not built / declared out

| Implemented and tested | Implemented, untested live | Not built | Declared out |
|---|---|---|---|
| 68 backend tests: ingestion, SSRF guard, analysis, estimation, hash-bound approval, share-link scope/expiry/revoke, lifecycle matrix, analytics fixture, ScopeIQ import, demo seed | Live Ollama run; live Brave/Tavily key; live Figma file; desktop window on a real screen; Postgres (SQLite tested) | Sign-in/users; per-client scoping in main API; e-signature; email sending | Hosting/multi-tenant SaaS; CRM depth; CPQ/tax/multi-currency; auto-send; pricing sign-off; lead scoring/forecasting; merging with ScopeIQ |

## NOT list

No hosting claim, no e-signature (accepted = recorded by staff), no CRM/CPQ, no multi-tenant auth, no
auto-send or scheduled send, no automated pricing/discount sign-off, no promoting unverified research to
fact, no accuracy/win-rate-uplift claims. The system drafts, calculates and blocks; a human approves,
sends and commits.

## Known limits

- Estimates are only as good as the rate card and complexity bands. Calibrate them with past project data.
- Heuristic audit scores are indicators, not measurements. Use them to prioritize, not to report to clients as facts.
- The in-process job worker is per process. Run one API worker, or move jobs to a broker before scaling out.
- Model output is labeled as draft. Human review is required before anything reaches a client.

## Layout

```
backend/app/      API (main), models, pipeline, lifecycle, analytics, analysis, research, planning, ingestion, llm, jobs, audit
backend/data/     industry profiles (editable JSON)
backend/tests/    unit and end-to-end API tests
frontend/src/     pages (projects, workspace, portal), components (3D scene, status), typed API client
docs/             requirements and decisions
```

Release zip note: `frontend/dist/` is **not** shipped (build artifact, gitignored); launchers and
`npm run build` regenerate it from the shipped source. `backend/data/industry_profiles.json` (shipped
templates) is included; runtime databases are not.
