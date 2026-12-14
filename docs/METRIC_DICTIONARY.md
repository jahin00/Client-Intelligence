# Metric dictionary — proposal analytics

Source of truth in code: `METRIC_DEFINITIONS` in `backend/app/analytics.py`.
The API (`GET /api/analytics/proposals`) returns this dictionary verbatim as
`metric_dictionary`, and every metric object carries `definition_id`,
`definition`, `unit`, `numerator`, `denominator`, `open_excluded` and
`value`, so a percentage never travels without its denominator.

**Unit is the deal (project), never the proposal version.** Re-sends,
revision rounds and repeat portal views count once per deal. Universe is
non-archived deals unless `include_archived=true`.

| definition_id | Numerator | Denominator | Excluded / notes |
|---|---|---|---|
| `win_rate` | Accepted deals | Accepted + lost deals | Open and rejected (reopenable) deals excluded, counted in `open_excluded`. `null` when nothing is decided. |
| `sent_to_accepted` | Accepted deals that were sent | Deals ever sent | Sent deals still open stay in the denominator and are counted in `open_excluded` — recent cohorts therefore read low until they mature. Use cohorts for conversion. |
| `view_rate` | Sent deals whose portal was opened ≥ once | Deals ever sent | Repeat views count once. A view is *portal opened*, not evidence of reading; the owner opening their own link also counts (no sign-in). |
| `revision_rate` | Sent deals that entered `revision` ≥ once | Deals ever sent | Repeat rounds count once per deal; raw rounds are in `revisions.total_revision_rounds`. |
| `proposal_to_sent` | Deals ever sent | Deals with ≥ 1 proposal version | Versions are reported separately as `funnel.proposal_versions`. |
| `stage_conversion` | Deals that reached the later stage | Deals that reached the earlier stage | Reached = lifecycle event, current stage, or milestone timestamp evidence. Intermediate stages are never inferred for legacy deals without events; `coverage.deals_with_lifecycle_events` shows how much history exists. |
| `sent_value` | Sent deals with a sent-version estimate snapshot | Deals ever sent | Amount is the snapshot embedded in the exact proposal version sent (`cost_working`, else low/high midpoint), grouped by currency; a single `total` is reported only when one currency is present. Sent deals without a snapshot are `unvalued_sent_deals`, never priced from a later estimate. |
| `time_in_stage` | Completed visits to the stage | — (median days) | From append-only lifecycle events. Visits still open are counted in `open_visits` and excluded from the median. Legacy deals without events contribute no visits. |
| `time_to_acceptance` | Accepted deals with both timestamps, valid order | — (mean/median days) | First `sent_at` → `accepted_at`. Missing timestamps and invalid date order are counted in the payload, never silently averaged. |

## Cohorts

- `cohorts_by_sent_month`: deals grouped by **first-sent month**. A deal
  sent in January and accepted in February is a January-cohort win; it is
  not divided by February sends. Deals never sent have no sent cohort.
  Sent deals with no recorded send date fall in cohort `unknown`.
- `cohorts_by_lead_month`: deals grouped by lead-created month
  (`created_at`), including deals never sent.
- Each cohort row reports `deals`, `sent`, `accepted`, `lost`, `open`, and
  `win_rate` / `sent_to_accepted` metric objects with their own
  numerators, denominators and `open_excluded`. Pending deals are never
  silently classified as lost.

## Legacy coverage

Deals that reached a stage before lifecycle tracking existed have NULL
timestamps and no events. They count in stage/funnel totals where current
stage proves it, but not in timed medians or cohort dates. The `coverage`
block (`sent_with_sent_at`, `deals_with_lifecycle_events`, …) states how
much of each count is backed by recorded evidence.

## What is not claimed

No benchmark, target or industry comparison is attached to any metric: the
platform has no calibration data. Seeded/demo deals are synthetic and must
never be quoted as results.
