# Assessment Lease Fencing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reject every assessment result or failure update made by a worker that no longer owns the current lease.

**Architecture:** Add a monotonic `claim_version` to each assessment job. Keep inline assessment persistence unchanged, while a new worker-only method validates the live claim, records the assessment, and marks the job `DONE` in one lock/transaction; failure updates use the same fence.

**Tech Stack:** Python 3.12, SQLAlchemy, Alembic, PostgreSQL, pytest

**Spec:** `docs/superpowers/specs/2026-08-24-assessment-lease-fencing-design.md`

## Global Constraints

- Do not add frontend work, heartbeats, metrics, provider fallbacks, or a generic queue abstraction.
- Preserve retry `attempts`; only `claim_version` increments on each successful claim.
- Keep `record_assessment(...)` as the unchanged inline API.
- Claimed assessment persistence and `DONE` must commit atomically.
- Use the repository's injected clock in memory and PostgreSQL `now()` in SQL.

---

### Task 1: Persist and expose claim identity

**Files:**
- Create: `migrations/versions/0014_assessment_lease_fencing.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`
- Test: `tests/test_fresh_migration_path.py`
- Test: `tests/test_split_run_repository_contract.py`

**Interfaces:**
- Produces: `StaleAssessmentClaim`, `AssessmentJob.claim_version: int`, `record_claimed_assessment(...)`, and fenced `fail_assessment_job(..., claim_version: int)`.
- Produces: `runtime.assessment_jobs.claim_version INTEGER NOT NULL DEFAULT 0`.

- [ ] **Step 1: Write failing schema and claim-contract tests**

Add a fresh-head assertion that `assessment_jobs.claim_version` is non-null with default `0`. Add a migration round-trip test that inserts an assessment job at revision `0013`, upgrades to `0014`, verifies the row remains with version `0`, then downgrades and verifies only the new column disappears. Extend the lease recovery contract test to assert the first claim has version `1`, the reclaim has version `2`, and both retain `attempts == 0`.

```python
assert claimed[0].claim_version == 1
assert reclaimed[0].claim_version == 2
assert reclaimed[0].attempts == claimed[0].attempts == 0
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `uv run pytest tests/test_split_run_repository_contract.py::test_expired_leases_are_recovered_to_pending tests/test_fresh_migration_path.py -q`

Expected: FAIL because `AssessmentJob` and the head schema have no `claim_version`.

- [ ] **Step 3: Add the migration, metadata, and port contract**

Create revision `0014_assessment_lease_fencing` after `0013_binary_chapter_outcome` with an additive non-null integer column whose server default is `0`; downgrade drops only that column. Add `claim_version` to `AssessmentJob`, export `StaleAssessmentClaim`, remove `complete_assessment_job`, add the required claimed-recording method, and require `claim_version` on failure.

```python
def record_claimed_assessment(
    self,
    run_id: str,
    *,
    turn_no: int,
    before: ChapterSnapshot,
    after: ChapterSnapshot,
    claim_version: int,
) -> None: ...

def fail_assessment_job(
    self,
    run_id: str,
    turn_no: int,
    *,
    retry_delay_seconds: float | None,
    claim_version: int,
) -> None: ...
```

- [ ] **Step 4: Increment and return versions in both claim adapters**

In memory, increment `_Job.claim_version` under `_lock`. In PostgreSQL, add `claim_version = claim_version + 1` to `_CLAIM_SQL` and select the resulting value in the ordered reread.

- [ ] **Step 5: Run focused tests and commit**

Run: `uv run pytest tests/test_split_run_repository_contract.py::test_expired_leases_are_recovered_to_pending tests/test_fresh_migration_path.py -q`

Expected: contract test PASS; PostgreSQL fresh-path tests PASS when configured or SKIP when unavailable.

Commit: `feat: add assessment claim versions`

### Task 2: Fence and atomically finish repository mutations

**Files:**
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `tests/test_split_run_repository_contract.py`
- Modify: `tests/test_split_run_repository_postgres.py`

**Interfaces:**
- Consumes: `AssessmentJob.claim_version` and `StaleAssessmentClaim` from Task 1.
- Produces: adapter-parity implementations of `record_claimed_assessment` and fenced `fail_assessment_job`.

- [ ] **Step 1: Write failing shared contract tests for stale and current owners**

Use an expired first claim followed by a live second claim. Assert stale claimed recording changes neither snapshot nor job, stale retry/terminal failure cannot change the live claim, and the current owner atomically records and removes the job from pending/running work.

```python
with pytest.raises(StaleAssessmentClaim):
    repository.fail_assessment_job(
        stale.run_id,
        stale.turn_no,
        retry_delay_seconds=0.0,
        claim_version=stale.claim_version,
    )

repository.record_claimed_assessment(
    current.run_id,
    turn_no=current.turn_no,
    before=before,
    after=after,
    claim_version=current.claim_version,
)
```

- [ ] **Step 2: Run shared tests and verify RED**

Run: `uv run pytest tests/test_split_run_repository_contract.py -k 'claim_version or stale_assessment or claimed_assessment' -q`

Expected: FAIL because claimed recording and fenced failure are not implemented.

- [ ] **Step 3: Implement the in-memory fence with one locked recording path**

Extract the existing recording body into a private helper called while `_lock` is held. `record_assessment` calls it directly. `record_claimed_assessment` first validates `RUNNING`, matching version, and unexpired lease, then calls the helper and sets `DONE` before releasing the same lock. A same-payload no-op still validates and then sets `DONE`. Fenced failure performs the same validation before changing state.

- [ ] **Step 4: Run shared in-memory tests and verify GREEN**

Run: `uv run pytest tests/test_split_run_repository_contract.py -k 'assessment' -q`

Expected: PASS for the in-memory adapter; PostgreSQL cases may still fail.

- [ ] **Step 5: Implement the PostgreSQL fence in one transaction**

Extract the existing recording transaction body into a helper accepting a connection. `record_claimed_assessment` locks the job row with `SELECT ... FOR UPDATE`, validates `RUNNING`, matching version, and `lease_expires_at > now()`, invokes the helper, and updates the locked job to `DONE` before commit. Fenced failure uses a single conditional `UPDATE`; if no row changes, distinguish unknown job from stale ownership.

- [ ] **Step 6: Add one PostgreSQL two-connection regression test**

Expire A, reclaim as B, then assert A's claimed record/failure raises `StaleAssessmentClaim`, leaves B `RUNNING`, and persists no stale assessment. Complete with B and assert assessment plus `DONE` commit together.

- [ ] **Step 7: Run repository suites and commit**

Run: `uv run pytest tests/test_split_run_repository_contract.py tests/test_split_run_repository_postgres.py -q`

Expected: PASS; tests marked `pg` may SKIP when PostgreSQL is unavailable.

Commit: `fix: fence assessment job mutations`

### Task 3: Make the worker use only the atomic claimed path

**Files:**
- Modify: `src/relationship_quest_chat/assessment_worker/loop.py`
- Modify: `tests/test_chat_worker.py`

**Interfaces:**
- Consumes: `record_claimed_assessment(..., claim_version)` and fenced `fail_assessment_job(..., claim_version)`.
- Produces: worker behavior that treats `StaleAssessmentClaim` as lease loss and performs no further mutation.

- [ ] **Step 1: Write failing worker tests**

Update repository doubles to expose `claim_version`. Assert the worker forwards that value to claimed recording and every failure path. Add a double that raises `StaleAssessmentClaim` during recording and assert the worker neither retries nor calls failure afterward.

```python
assert repository.recorded_claim_versions == [job.claim_version]
assert repository.failed_claim_versions == [job.claim_version]
assert repository.failure_calls_after_stale == []
```

- [ ] **Step 2: Run worker tests and verify RED**

Run: `uv run pytest tests/test_chat_worker.py -q`

Expected: FAIL because the worker still calls inline record plus separate completion and does not forward the token.

- [ ] **Step 3: Switch the worker to atomic claimed recording**

Pass `job.claim_version` into every job-owned repository mutation. Replace the record-plus-complete sequence with `record_claimed_assessment`; when a fresh reload shows the assessment already exists, call the same claimed method with an idempotent before/after payload so the validated claim can atomically reach `DONE`. Catch `StaleAssessmentClaim` separately, log lease loss, and return without `_fail`.

- [ ] **Step 4: Run worker and repository regression suites**

Run: `uv run pytest tests/test_chat_worker.py tests/test_split_run_repository_contract.py tests/test_split_run_repository_postgres.py -q`

Expected: PASS except configured PostgreSQL skips.

- [ ] **Step 5: Run migration and static quality checks**

Run: `uv run pytest tests/test_fresh_migration_path.py tests/test_chat_schema_migration.py -q`

Run: `uv run ruff check src/relationship_quest_chat migrations/versions/0014_assessment_lease_fencing.py tests/test_chat_worker.py tests/test_split_run_repository_contract.py tests/test_split_run_repository_postgres.py tests/test_fresh_migration_path.py`

Expected: PASS with no new warnings.

- [ ] **Step 6: Commit**

Commit: `fix: fence assessment worker writes`

### Task 4: Align deployment checks with migration head

**Files:**
- Modify: `src/relationship_quest_chat/admin/canary_reset.py`
- Modify: `tests/test_canary_reset.py`
- Modify: `tests/test_chat_svc_contract_docs.py`
- Modify: deployment documentation files named by the failing contract-doc tests

**Interfaces:**
- Consumes: Alembic head `0014_assessment_lease_fencing`.
- Produces: canary and operator documentation that require the actual application head.

- [ ] **Step 1: Run the head-sensitive tests and verify RED**

Run: `uv run pytest tests/test_canary_reset.py::test_expected_migration_revision_tracks_the_current_alembic_head tests/test_chat_svc_contract_docs.py -q`

Expected: FAIL where checked constants or docs still identify `0013_binary_chapter_outcome` as head.

- [ ] **Step 2: Replace only stale head literals**

Change expected migration-head literals from `0013_binary_chapter_outcome` to `0014_assessment_lease_fencing`. Do not alter canary sequencing, reset behavior, deployment topology, or frontend files.

- [ ] **Step 3: Run focused tests and lint**

Run: `uv run pytest tests/test_canary_reset.py tests/test_chat_svc_contract_docs.py -q`

Run: `uv run ruff check src/relationship_quest_chat/admin/canary_reset.py tests/test_canary_reset.py tests/test_chat_svc_contract_docs.py`

Expected: PASS with no new warnings.

- [ ] **Step 4: Commit**

Commit: `docs: advance deployment migration head`
