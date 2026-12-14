# Changelog

## 2.0.0 — 14 Dec 2026 (finishing programme)
- Governance: hash-bound approval, edit invalidates, revision re-approval, sent version recorded
  and immutable, `lost` + required reason, `valid_until` expiry blocks acceptance, viewed as
  portal-opened event, append-only transition events, 144-pair matrix test.
- Portal: 256-bit tokens hashed at rest, bound to one immutable approved version, expiry/revocation,
  noindex headers, token authorizes no staff route; legacy plaintext tokens migrated and cleared.
- Provider/mock stamp in MD/HTML/DOCX/PDF exports and portal; unverified-claim approval gate.
- ScopeIQ contract: `effort_source` scopeiq|cip_band, imported effort exact with no second
  contingency, band lo/working/hi ranges, distinct gap keys, past-cap range-only, frozen input
  snapshots, ProjectModel JSON import (unknown major → 422) with golden fixture.
- Analytics: deal-unit metrics with numerator/denominator/open-excluded/definition; win rate
  corrected to accepted/(accepted+lost); cohorts; sent value from sent-version snapshot.
- UI: deal board, deal detail (blockers, timeline, attestation, diff, estimate basis, ScopeIQ
  import), analytics page, synthetic demo seed (4 deals) with banner and reset.
- Packaging: honesty box + status table in README, CLAIMS/CASE_STUDY/DEMO_SCRIPT/SCREENSHOTS/
  CV_BULLETS, CI now installs OCR dependency its test requires, `.gitignore` keeps shipped
  `industry_profiles.json` while excluding runtime DB.
- Tests: 68 backend; frontend typecheck clean, 8/8, build succeeds (Phase 4).

## 1.x — Nov 2026
Initial platform: intake/analysis/research/design/estimate/proposal pipeline, lifecycle API,
analytics API, role plumbing, SECURITY_STATE.md.
