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
- [x] Verify real PostgreSQL and service integration; never treat an accepted command as a completed settlement.

## Task 4: API command delivery and completion application

- [x] Reuse durable call/session intent and replace blocking finalize execution behind an explicit rollout setting.
- [x] Deliver immutable commands, validate exact result identity and apply effects atomically with replay deduplication.
- [x] Preserve end-before-bind, end-after-dispatch, FREE close, stale-request fencing, next-call dependency and public end200 completion semantics.
- [x] Test unknown delivery outcome, duplicate/out-of-order completion, process loss, business effect deduplication and migrations with real PostgreSQL.

## Task 5: Integration, review and release evidence

- [x] Run independent spec/code reviews and fix material findings.
- [x] Run appropriate Chat/API regressions, migrations, wiki/skill validation and same-budget workload qualification.
- [x] Enable new paths explicitly in disposable capacity harness; preserve old failure evidence and RSS v2 criteria.
- [x] Run FREE, faults, overload, reconciliation and 1,000-call normal probe as the required release checks. Do not increase database/provider/replica budgets to pass.
- [x] Record implementation completion, verification completion and unresolved risks separately. Remote rollout remains pending one user confirmation.

## Final local evidence checkpoint

Task 5 checkboxes record completed implementation, execution and reporting; they do **not** mean the 1,000-call release qualification passed. Product pins are Chat `675e56d` and API `4873632`. See the [final results and retained failures](../../durable-lifecycle-results-20260909.md).

- API: 1,047 passed with disposable PostgreSQL and migrations.
- Chat: 2,858 non-PG tests passed at the final product pin. The complete real-PG suite passed 459 tests with no skips at `b9dc7ef`, including the separated-role canary. Subsequent product changes affect HTTP drain cadence, not storage or migrations; new cadence regression tests and final real-PG live workloads cover that change.
- Capacity tooling: 383 tests passed; the combined checkpoint log contains 389 including 6 operations snapshot tests that overlap the general suite. Do not add overlapping counts.
- Chat lint and diff checks pass; API documentation/wiki/skill validation passes. API whole-tree lint has preexisting violations, while changed Python files pass the relevant checks.
- FREE 12/100 and overload passed on Chat `55aa130` / API `4873632`. Final backlog, faults and high100 passed on Chat `675e56d` / API `4873632`. Flags explicitly selected the new paths; synthetic provider quotas were not marked externally confirmed.
- `high100-02`: 100 active calls, 6.67 TPS, 120 seconds; 800/800 scheduled turns started, no request failures or missed starts; server-added p95 196.216 ms and end p95 2,120.986 ms.
- `normal1000-03`: **FAIL**. 1,000 logical calls, 300 actors, 15 TPS, 300 seconds; 4,468/4,500 scheduled turns started, 32 missed starts, 292 failed request attempts (145 opening, 14 message, 133 end); server-added p95 1,301.429 ms and end p95 17,027.803 ms. Canonical results, retry consistency, history, inventory, limits and final quiescence passed.
- Independent PG17 restoration of the final four archives checked 1,501 lifecycle commands. Cross-service identity/digest mismatches, duplicate effects, pending/unacknowledged work and retained material payloads after ACK were zero. Audit containers were removed.

The initial full-suite failures, earlier workload failures and original RSS v1 judgments remain recorded. Corrections cover real defects, migration fixtures, separated test environment setup, telemetry schema validation, a stricter final ACK boundary, and a catalog index-eligibility assertion that permits equivalent exact-identity membership indexes. Runtime budgets, normal-load error/missed-start acceptance and latency limits were not relaxed. Short RSS growth remains warning/tracking evidence under the approved v2 criteria, with no matching long-run repeat claimed.

Remote rollout has not run and still requires the final user review. Real iOS/WebRTC usage, external provider quotas/latency, multi-replica failure, SIGKILL/PostgreSQL outage injection, long-run RSS and legacy payload-size compatibility remain unverified. The next performance work is API lifecycle queue interference and repeated check/reconciliation work, plus request-aligned generation timing; it is not claimed complete here.
