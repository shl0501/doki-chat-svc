# Completion progress implementation plan

> Agent: execute using superpowers:subagent-driven-development; task interfaces below are fixed. User has authorized implementation and final measurement. Do not pause for a second design approval.

**Goal:** Remove avoidable terminal-state and ACK waits while retaining synchronous final settlement, fencing, and restart recovery.

**Architecture:** Exact optional terminal event bundled with completion, durable API inbox using existing run leases, separate fixed ACK loops, commit-triggered wake and bounded drain.

**Tech stack:** Python, FastAPI, PostgreSQL, SQLAlchemy async, psycopg, pytest.

**Spec:** `docs/superpowers/specs/2026-09-12-completion-progress-design.md`.

## Global constraints

- Chat workspace: current linked worktree, branch `codex/completion-progress-20260912`; preserve unrelated dirty files.
- API workspace: `/private/tmp/rqc-completion-progress-api-20260912`, branch `codex/completion-progress-api-20260912`, base d7dc32f.
- No deployment, push, process/replica increase, new rejection cap, or asynchronous `/end` contract.
- Correctness tests during implementation; performance probes only after all implementation and review fixes.
- The optional envelope field is `runState`, containing the exact existing RUN_STATE wire event. Existing result payload/digest remain unchanged.
- Keep DB sessions out of network calls, batch limits finite, event tasks fixed, identity checks and commit-before-ACK intact.

## Task 1: Chat terminal event and drain

Files: `src/relationship_quest_chat/adapters/storage/postgres/lifecycle.py`, existing HTTP app and focused lifecycle tests.

- [x] Add failing tests for exact terminal snapshot in completion, legacy omission after event ACK, unchanged result digest, and response byte bound.
- [x] Add optional `run_state` to LifecycleCompletion and serialize as `runState` only when present; retrieve persisted terminal event inside completion claim transaction.
- [x] Add failing wake/drain tests; signal accepted commands and local readiness where available; retain cross-process fallback scan. Drain ready batches without spinning on future work.
- [x] Run targeted tests, inspect diff, commit only owned files.

## Task 2: API ACK isolation

Files: `app/services/conversation/run_event_consumer.py`, `app/services/character/chat_svc_events.py`, `app/services/conversation/finalization_worker.py`, related config/capacity tests. Other implementers own finalization_lifecycle.py.

- [x] Add failing tests proving receive loop makes no ACK request and partial batch ACK preserves unconfirmed references.
- [x] Adapt prior implementation in `/private/tmp/api-t3-t7-20260910`: real batch transport, one transaction to record proven ACKs, fixed event ACK worker.
- [x] Register a fixed lifecycle ACK loop from finalization_lifecycle.consume_completion_acks(session_factory, poll_seconds=...). Completion consumers no longer flush ACKs.
- [x] Keep existing execution budget semantics; update fixed-loop capacity validation and shutdown tests without increasing service/assessment process counts.
- [x] Run focused tests and commit owned files.

## Task 3: API durable completion inbox and state application

Files: `app/services/character/chat_svc_lifecycle.py`, `app/models/chatting/chat_run_finalization.py`, next Alembic migration, `app/services/conversation/finalization_lifecycle.py`, event application/recovery commit wake sites, new inbox tests.

- [x] Validate optional runState using existing RunEventV1 parser, exact identity and coherent terminal fields. Test malformed, conflicting, and old envelopes.
- [x] Add nullable completion payload and received-at columns plus due index, with upgrade/downgrade migration test.
- [x] Persist only exact registered operations; immutable result conflicts cannot overwrite inbox. Redelivery can refresh remote ACK token but cannot steal an active local lease.
- [x] Claim local due inbox rows with existing fencing. Replay inbox after restart and rollback. Apply bundled state through existing receipt/projection path before readiness checks.
- [x] Keep received result locally when prerequisites are incomplete; no release/reclaim for normal local delay. Persist retry due, release local lease, wake after committed dependencies.
- [x] Record each completion attempt's metrics, not only the last in a batch. Export consume_completion_acks fixed loop for Task 2.
- [x] Test duplicate settlement, concurrent token fencing, pending turns/cursor, receipt conflicts, crash/retry, and ACK failure. Commit owned files.

## Task 4: Integration and review

- [x] Review each task for spec and correctness; fix findings before performance measurement.
- [x] Run Chat focused and full applicable suites; API pytest plus required `python scripts/llmwiki validate` and `python scripts/sync-agent-skills --check`.
- [x] Apply migration to disposable test PostgreSQL and exercise actual completion/state/ACK integration, including old envelope compatibility.
- [x] Record source commits, dependency versions, worker counts and exact measurement commands in a final artifact. Correct existing probe millisecond labeling and percentile calculation where necessary.

## Task 5: Final measurement

- [x] After Tasks 1–4 are complete, run 100-end probe and normal-1000 workload using the existing documented profile and worker counts.
- [x] Validate request counts, errors, actual topology and time units against raw records; extract completion→state→settlement phase timing from database evidence.
- [x] Write comparison against preserved 2026-09-12 measurements, including caveats on baseline revisions and environment. Report failures honestly and link plan/results.

## Execution outcome

Implementation and requested measurement are complete. Performance verdict is **FAIL**: end100 p95 improved from 11.577s to 7.306s but missed 3s; normal1000 successful-message p95 increased from 1.230s to 8.319s and 339/4295 message requests failed. Final data/history audits and pending-work drain passed. No unproven post-measurement behavior changes were added.

Detailed results and measurement limits: [report](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-12-completion-progress-results.md), [sanitized aggregates](/Users/johnhuh619/.codex/worktrees/160d/relationship-quest-chat/docs/reports/2026-09-12-completion-progress-results.json). Measured revisions were Chat cddfe56e and API 3e6249a; only documentation was added afterward. Keep the two local branches for review; deployment and integration were not requested.
