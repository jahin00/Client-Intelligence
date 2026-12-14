# Case study — Client Intelligence & Proposal Platform

**Problem.** Client briefs arrive as messy documents and websites. Turning them into a scoped,
priced proposal usually means copy-paste, unstated assumptions, and a price nobody can trace.

**Boundary decision.** ScopeIQ owns requirements/scoping/effort; this platform owns the commercial
layer (rate card, lifecycle, approval, portal, analytics). They connect by one versioned JSON
contract, never by merging codebases — and imported ScopeIQ effort gets no second contingency,
because PERT already priced the uncertainty.

**Design.** Controlled intake (upload/URL guards) → requirements with page references and
missing-information detection → research labelled unverified unless sourced → banded or imported
estimate with frozen input snapshot → versioned proposal → hash-bound human approval gate (409
before approval) → scoped, expiring, revocable portal link bound to the exact sent version →
deal-level analytics where every metric shows numerator, denominator and definition.

**Honesty mechanisms.** Deterministic offline mock by default, stamped on every export ("not an
LLM"); unverified claims block approval unless acknowledged; win rate is accepted/(accepted+lost)
with open deals excluded and counted; sent value is priced from the sent version's snapshot, never
a later estimate; SECURITY_STATE.md states plainly that there is no sign-in and it must not be hosted.

**What went wrong / was fixed in finishing.** Approval was not hash-bound (in-place tamper
undetectable); share tokens were plaintext in API responses and served the latest version instead
of the sent one; win rate counted reopenable `rejected` as decided-against; CI never installed the
OCR dependency its own test needs. All fixed and regression-tested (68 backend tests).

**Limits.** Single-user localhost; estimates are uncalibrated planning heuristics; live
Ollama/search/Figma paths are interface-tested with mocks/recorded responses only.
