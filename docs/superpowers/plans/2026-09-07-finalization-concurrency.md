# Finalization Concurrency Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the existing synchronous finalize command safe to retry from a durable api-svc owner after races or inline-process failure.

**Architecture:** api-svc owns durable orchestration; chat-svc keeps its deterministic command. A transactional close guard, scoped expired-inline recovery, and request-local finalize state preserve the existing HTTP contract.

**Tech Stack:** Python 3.12, SQLAlchemy, PostgreSQL, existing in-memory repository, pytest.

**Spec:** ../specs/2026-09-07-durable-finalization-design.md

## Global Constraints

- Preserve finalized `200`, existing response fields, and retryable error semantics; no public `202`.
- Generation remains inline; do not add a generation or finalization worker.
- No DB transaction or run lock spans a provider call or assessment wait.
- Preserve existing committed turns, assessments, pinned content, attempt fencing, and terminal outbox.
- Finalize must not introduce run → job row locking against existing job → run writers.
- READY and nonretryable FAILED replay remain available after closure.
- Keep changes in the isolated worktree; no remote mutation, deployment, or unrelated audit fixes.

### Task 1: Make Finalize Safely Retryable Across Admission and Process Failure

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_close.py`.
- Modify: `src/relationship_quest_chat/application/run_handle.py` if a detached persisted-record helper is necessary.
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`.
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`.
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`.
- Test: `tests/test_application_services.py`, `tests/test_turn_output_repository_contract.py`, and the existing PostgreSQL repository/integration test module.

**Interfaces:**
- Consume unchanged `begin_final(run_id, expected_state_version, before, after)` and existing attempt claim tokens.
- Produce `recover_expired_inline_generation_leases(run_id: str) -> int` on the repository port and both adapters, with the existing lease-expiry failure/event semantics.
- Keep `ChapterClose.finalize(...) -> dict[str, Any]` and HTTP route shape unchanged.
- Return an independent persisted RunRecord for each finalize and refresh it from repository state during its barrier wait; do not mutate another request's snapshot/version pair.

- [ ] **Step 1: Add and run regression tests before implementation.**

Use the real existing repository fixtures and `_racing_services` helper. Force a second finalize to finish while the first is entering its assessment barrier on the same service instance. Both calls must return `chapter.status == "COMPLETED"`, one settlement must exist, and no provider call may occur. The current failure is `RuntimeUseCaseError: completion requires a RESOLVING chapter`.

Force a generation admission between the application-level active-job read and `begin_final`. Closing must raise `GenerationInProgress` without persisting RESOLVING. In the opposite ordering, after successful close, both a new ID and retryable failed generation must be rejected before model work. Check READY replay remains readable.

For scoped recovery, expire an inline attempt in run A and an attempt in run B. Recovery for A must return 1, leave B untouched, create A's existing failure terminal event, and reject writes using A's stale claim. Include a text-committed case that proves the dialogue and assessment remain in the finalization cutoff. A worker-mode attempt is not recovered by this method.

Run: `PYTHONPATH=src /private/tmp/chat-svc-audit-venv-20260907/bin/python -m pytest -q -m 'not pg' tests/test_application_services.py tests/test_turn_output_repository_contract.py`.

- [ ] **Step 2: Implement scoped recovery and the repository guard.**

The PostgreSQL close transaction follows this order:

```python
with engine.begin() as connection:
    new_version = cas_run_transition(connection, run_id, expected_state_version)
    if has_active_generation(connection, run_id):  # ordinary SELECT, no FOR UPDATE
        raise GenerationInProgress(run_id)  # rolls back the CAS
    append_transition(connection, before, after)
return new_version
```

Use the repository's actual `_cas` and `_append` helpers and apply the guard only to the relevant begin-final transition. Existing generation admission must read status together with current_turn_no from its already-locked run and require ACTIVE only when starting an attempt. Separate scoped recovery reuses existing failure/event creation and DB-time expiry checks.

- [ ] **Step 3: Implement request-local finalization and replay.**

Load persisted request-local state, recover expired inline leases before checking activity, and refresh request-local state after repository reads in the barrier. After settlement resume, if another caller has already completed, return the stored replay DTO. Keep the existing bounded CAS convergence and existing corrupt-state validation. Do not use a global mutex or a per-user in-memory lock as the cross-process correctness mechanism.

- [ ] **Step 4: Verify PostgreSQL races and existing consumers.**

Add a two-connection barrier-controlled test of admission versus close and scoped recovery. Use a dedicated disposable PostgreSQL database; do not use any shared/local application database. Run the existing PostgreSQL gate with its disposable-database setup. Run targeted application, repository, opening, and HTTP contract suites plus Ruff. Preserve and report skipped tests and the reason for any unavailable environment.

- [ ] **Step 5: Review and commit the scoped change.**

Self-review the diff, run `git diff --check`, and commit only this task's source/tests/docs. Record exact test commands/results and any remaining limitations in the task report. Parent dispatches an independent task review before moving to the api-svc implementation plan.
