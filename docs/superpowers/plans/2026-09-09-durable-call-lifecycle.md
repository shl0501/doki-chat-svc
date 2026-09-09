# Durable Call Lifecycle and Bounded History Implementation Plan

**Goal:** Keep the public iOS call contract while removing assessment waiting from API execution and reducing history/readiness resource amplification.

**Bases:** Initial Chat `3fe9414`; API `0009a06`. Refetched during integration: Chat `f66f545`, API `e06f867`; both test-stability-only main changes incorporated without changing product scope. Existing isolated linked worktrees use `codex/durable-call-lifecycle-20260909`. The dirty detached checkout under the user's Codex workspace is preserved.

**Authorization:** The user approved implementation after the lifecycle responsibility and problem-coverage discussion. Public end/settlement separation is not authorized; remote final push/CI/deployment requires one final review.

**Architecture:** API owns call identity, authorization, durable session/end intent and business result application. Chat owns run admission, generation/assessment progress and deterministic completion. An explicit durable lifecycle command authorizes completion. Waiting is persisted state, with finite bounded execution and crash recovery. Completion is replayable and idempotently applied. Existing creation intent and idempotent session creation remain reusable.

**Invariant:** Accepted generation cannot be omitted from the immutable settlement cutoff. Only contiguous projected assessments through that cutoff permit settlement. No terminal-dialogue/generation worker is revived. FREE closes without assessment. Completed Python tasks/futures are released; durable operational payload retention is bounded without allowing a replay to duplicate business effects.

**Deferred:** Public 202/end contract, eager session preparation and independent worker deployment. Elaborate weighted claim/HTTP schedulers are superseded by measured short execution and durable waiting.

## Task 1: Chat bounded canonical history

- [x] Implement Tasks 1–3 in [history batch plan](2026-09-09-history-batch-read.md).
- [x] Validate full reference identity, owner, exact latest READY terminal, all-or-nothing results, SQL snapshot, serialized sizes, finite queue, cancellation and shutdown ownership.
- [x] Run focused tests with dedicated real PostgreSQL, without skips.

## Task 2: API first bundle

- [x] Implement history batch Task 4 and [capacity plan](2026-09-09-call-lifecycle-capacity.md) Task 1 metrics and Task 4 preparation/stream lifetime separation.
- [x] Preserve cursor, detached plaintext ownership, reconciliation, public contracts and bounded resource totals.
- [x] Test atomic owner promotion, cancellation, late bind, retry and page failures with no fallback.

## Task 3: Chat durable lifecycle progression

- [x] Pin command/result transport, schemas, lock order and compatibility in the linked design before changing product behavior.
- [x] Test idempotent authorization, generation admission/cutoff races, assessment gaps, completion atomicity, lost response, lease takeover, restart and bounded retention before implementation.
- [x] Implement durable command acceptance and finite ready-work execution with bounded recovery. Preserve synchronous legacy endpoints for compatibility.
- [ ] Verify real PostgreSQL and service integration; never treat an accepted command as a completed settlement.

## Task 4: API command delivery and completion application

- [x] Reuse durable call/session intent and replace blocking finalize execution behind an explicit rollout setting.
- [x] Deliver immutable commands, validate exact result identity and apply effects atomically with replay deduplication.
- [x] Preserve end-before-bind, end-after-dispatch, FREE close, stale-request fencing, next-call dependency and public end200 completion semantics.
- [x] Test unknown delivery outcome, duplicate/out-of-order completion, process loss, business effect deduplication and migrations with real PostgreSQL.

## Task 5: Integration, review and release evidence

- [x] Run independent spec/code reviews and fix material findings.
- [ ] Run appropriate Chat/API regressions, migrations, wiki/skill validation and same-budget workload qualification.
- [ ] Enable new paths explicitly in disposable capacity harness; preserve old failure evidence and RSS v2 criteria.
- [ ] Run FREE, faults, overload, reconciliation and 1,000-call normal probe as the required release checks. Do not increase database/provider/replica budgets to pass.
- [ ] Record implementation completion, verification completion and unresolved risks separately. Remote rollout remains pending one user confirmation.

## Candidate regression checkpoint

API candidate on main e06f867: 1,034 tests passed with the disposable PostgreSQL and migration configuration. Chat candidate on main f66f545: 2,842 non-PG tests passed, 453 PG tests passed; the two separated-role canary tests initially skipped by the main PG invocation were then run with the owned admin endpoint and both passed. Capacity tooling plus operations snapshot tests: 389 passed (operations tests overlap the general suite). Lint and diff checks pass. Same-budget live qualification follows these checks and is not implied by them.

The initial full-suite failures are retained in private logs. Corrections cover real defects, current migration fixtures, separated test environment setup, and a catalog index-eligibility assertion that now permits equivalent exact-identity membership indexes. Runtime query configuration and load acceptance thresholds were not relaxed.
