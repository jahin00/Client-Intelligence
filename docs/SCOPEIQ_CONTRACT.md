# ScopeIQ ↔ CIP contract

Boundary: **ScopeIQ owns requirements, scope and effort uncertainty. CIP owns
the commercial proposal** (rate, discount, validity, lifecycle, portal).
JSON-only handoff; no shared DB, no code import either way. CIP depends on
ScopeIQ's schema, never the reverse.

## Anti-double-count rule

One owner of effort uncertainty. Every estimate carries
`effort_source: "scopeiq" | "cip_band"`, never both:

- `scopeiq` (imported): expected/low/high (P50/P80) taken exactly. ScopeIQ
  already derived contingency inside its range, so CIP applies **no band
  lookup and no gap contingency**. Commercial layers only: hourly rate,
  discount, validity, and a recorded human quote-point choice
  (`low|expected|p50|p80|high`, with who/when). Price at the quote point is
  exactly `hours × rate × (1 − discount)`.
- `cip_band` (standalone/indicative): S/M/L/XL band hours (planning defaults,
  not benchmarks), lo/working/hi range, contingency as its own line item
  (10% + 5% per **distinct** gap key, capped 35%, cap shown). Past the cap
  the estimate is flagged `range_only` — discovery first, not a point quote.
- Once ScopeIQ effort is attached, the CIP band estimator refuses to run for
  that project; scope changes go back to ScopeIQ and arrive by re-import.

## Import

`POST /api/projects/{id}/scopeiq/import`

```json
{"project_model": { "...": ".scopeiq.json contents" },
 "commercial": {"hourly_rate": 1000, "currency": "BDT", "discount_pct": 0,
                "quote_point": "p50", "valid_days": 30, "hours_per_day": 8}}
```

- Pydantic-validated envelope; required sections: completeness,
  elicitation_register, features, scope, acd_log, estimate, artefacts.
- `schema_version` major must be 1; unknown major → **422**.
- Duplicate traceability ids (OBJ/BR/FR/NFR/AC/TC/GAP) or feature keys → 422.
  CIP does not silently reconcile ids; fix in ScopeIQ and re-export.
- Effort block normalised to `{unit: person_days, hours_per_day, low,
  expected, high, p50, p80, method, contingency_included, assumptions}`.
  `hours_per_day` (default 8) is a CIP conversion assumption, overridable.
- Rate: `commercial.hourly_rate`, else ScopeIQ `estimate.cost.day_rate /
  hours_per_day` (labelled `scopeiq_day_rate`), else 422 — no invented rate.
- Traceability ids, feature keys, MoSCoW and acceptance criteria are preserved
  on feature artifacts; elicitation register becomes gap artifacts/open
  questions. Provenance on estimate+proposal: schema version + SHA-256 of the
  canonical model JSON.
- Re-import creates new estimate and proposal versions and returns a diff
  (added/removed features, effort before/after, quote before/after, hashes).
  Approval gates apply as usual; nothing is auto-sent or auto-priced beyond
  the recorded quote-point choice.

## Snapshots

Every estimate carries `input_snapshot` (bands/rates/gap keys/params, or the
imported effort + commercial terms), and every proposal version embeds its
`estimate_snapshot`. Editing the rate card later cannot change a sent version.

Golden fixture: `backend/tests/fixtures/scopeiq_project_model_v3_sample.json`
(ScopeIQ v3.0.0, schema_version 1, sample brief: P50 113.92 / P80 121.19
person-days).
