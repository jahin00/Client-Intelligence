# Claims ledger — every number, traced (v2.0.0, 14 Dec 2026)

| Claim | Source |
|---|---|
| 68 backend tests pass | `backend/tests/` (27 platform + 11 lifecycle/analytics + 9 ScopeIQ estimate + 8 governance + 5 analytics definitions + 5 demo + 3 desktop); fresh-unzip run at packaging |
| Frontend typecheck clean, 8/8 tests, production build succeeds | fresh-unzip run at packaging: npm ci, typecheck clean, 8/8, build succeeds |
| Lifecycle transition matrix 144 pairs tested | `backend/tests/test_governance.py` |
| Share tokens 256-bit, SHA-256 hashed at rest, default 30-day expiry, bound to one immutable approved version | `backend/app/governance.py`, governance tests |
| Approval bound to version + SHA-256 content hash; edit invalidates; tamper → 409 | governance tests |
| ScopeIQ sample import exact: P50 113.92 person-days → 911.36 h → BDT 911,360 at 1,000/h, contingency 0 | `backend/tests/test_scopeiq_estimate.py`, golden fixture `backend/tests/fixtures/scopeiq_project_model_v3_sample.json` |
| Analytics hand fixture: win 3/5=0.6, sent→accepted 3/6, view 4/6, revision 2/6, sent value USD 37,000 | `backend/tests/test_analytics_definitions.py` (8 synthetic deals; fixture, not performance) |
| Demo seed: 4 synthetic deals, win 1/2 in demo analytics | `backend/tests/test_demo_deals.py` (synthetic; never quoted as a result) |
| Contingency 10% + 5%/distinct gap, cap 35%, past-cap range-only | estimate code + ScopeIQ/band tests; policy defaults, **not calibrated** |
| Band range factors 0.8×/1.0×/1.3× | labelled planning defaults in code, **not benchmarks** |

Not claimed: estimation accuracy, win-rate uplift, time saved, production/hosting security,
live Ollama/Brave/Tavily/Figma behaviour, Postgres behaviour, desktop-window visual behaviour.
