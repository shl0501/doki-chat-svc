# Task 3 Report: Fence Assessment Worker Writes

## Status

Complete for the approved Task 3 worker scope.

The assessment worker now uses only `record_claimed_assessment(...)` for claimed-job
recording, forwards `job.claim_version` to every claim-owned record/failure mutation, and no
longer completes a job in a separate repository call. `StaleAssessmentClaim` during recording
or failure is treated as lease loss: the worker logs the loss and performs no subsequent
mutation for that job.

The inline `record_assessment(...)` path outside the worker remains unchanged. No migration
head/canary, heartbeat, metrics, frontend, provider topology, or generic abstraction changes
were made.

## Commits

- `715f55b` — `fix: fence assessment worker writes`
- Report follow-up commit — `docs: add assessment lease fencing task 3 report`

## Files

- `src/relationship_quest_chat/assessment_worker/loop.py`
  - Replaced inline worker recording with `record_claimed_assessment(...)`.
  - Passed `job.claim_version` to claimed recording and all failure transitions.
  - Used the same claimed atomic method with identical before/after snapshots when a fresh
    load finds the assessment already stored.
  - Removed the separate `complete_assessment_job(...)` call.
  - Added explicit `StaleAssessmentClaim` handling for record and failure paths.
- `tests/test_chat_worker.py`
  - Updated direct repository calls and doubles for the fenced signatures.
  - Added claim-version observations for normal recording, idempotent recording, CAS retry,
    conflict failure, exponential-backoff retry, and terminal failure.
  - Added deterministic stale-record and stale-failure worker regressions.
- `.superpowers/sdd/2026-08-24-assessment-lease-fencing/task-3-report.md`
  - This report.

## TDD Evidence

### Baseline

Before test or production edits, the worker suite exposed the expected Task 2/Task 3 boundary:

```text
uv run pytest tests/test_chat_worker.py -q

3 failed, 19 passed, 5 skipped, 1 warning in 3.33s
```

The failures were missing `claim_version` on existing worker/double failure calls.

### RED

After adding the Task 3 tests and updating test doubles, but before changing worker production
code:

```text
uv run pytest tests/test_chat_worker.py -q

7 failed, 17 passed, 5 skipped, 1 warning in 3.40s
```

The failures demonstrated the intended missing behavior:

- the worker did not call `record_claimed_assessment(...)`;
- claimed recording did not forward `claim_version`;
- retry and terminal failure did not forward `claim_version`;
- the already-stored path bypassed the claimed atomic method;
- stale recording was not observed because the worker used the inline method;
- stale failure raised from the worker instead of being swallowed as lease loss;
- the old separate completion flow remained in use.

### GREEN

After the minimal worker implementation:

```text
uv run pytest tests/test_chat_worker.py -q

24 passed, 5 skipped, 1 warning in 3.14s
```

## Final Verification

Fresh worker and repository regression verification before the implementation commit:

```text
uv run pytest tests/test_chat_worker.py \
  tests/test_split_run_repository_contract.py \
  tests/test_split_run_repository_postgres.py -q

79 passed, 62 skipped, 1 warning in 3.33s
```

Migration and schema verification:

```text
uv run pytest tests/test_fresh_migration_path.py \
  tests/test_chat_schema_migration.py -q

15 skipped in 0.12s
```

Static quality verification:

```text
uv run ruff check src/relationship_quest_chat \
  migrations/versions/0014_assessment_lease_fencing.py \
  tests/test_chat_worker.py \
  tests/test_split_run_repository_contract.py \
  tests/test_split_run_repository_postgres.py \
  tests/test_fresh_migration_path.py

All checks passed!
```

Whitespace verification:

```text
git diff --check

exit 0
```

The post-commit full-suite finishing check found one out-of-scope Task 4 failure:

```text
uv run pytest -q

1 failed, 1143 passed, 173 skipped, 1 warning in 7.52s
```

The sole failure is
`tests/test_canary_reset.py::test_expected_migration_revision_tracks_the_current_alembic_head`:
the canary constant still names `0013_binary_chapter_outcome` while Alembic head is
`0014_assessment_lease_fencing`. The Task 3 brief explicitly assigns that reference to Task 4,
so it was reported and left unchanged.

## Self-Review

- Every worker-owned persistence mutation receives the exact `claim_version` returned on the
  claimed `AssessmentJob`.
- Successful recording and `DONE` now occur only through the repository's atomic claimed
  operation; the worker has no separate completion call.
- The already-stored branch still validates the current lease because it invokes claimed
  recording with the current snapshot as both before and after.
- `ConcurrentRunUpdate` retries preserve the same claim token and do not re-call the provider.
- A stale record exits before conflict, runtime, unknown-run, or generic recording handlers can
  schedule a failure mutation.
- A stale failure transition is swallowed inside the single `_fail` mutation boundary, so all
  retry and terminal-failure callers inherit the same lease-loss behavior.
- Existing conflict, backoff, terminal failure, out-of-order projection, and pinned-content
  behavior remains covered and green.
- Mutation review confirms that replacing claimed recording with inline recording, dropping a
  record/fail token, restoring separate completion, or removing either stale catch breaks a
  focused worker test.
- Diff review found no migration-head/canary, heartbeat, metrics, frontend, provider, or
  abstraction changes.

## Concerns

- PostgreSQL was unavailable in this environment, so 62 PostgreSQL-marked repository cases
  skipped in the combined regression command. The worker tests and in-memory shared contract
  cases passed; PostgreSQL runtime coverage should execute in a PostgreSQL-enabled integration
  environment.
- The migration/schema command also skipped all 15 cases because its PostgreSQL test database
  was unavailable. No migration or migration-head/canary files were changed by Task 3.
- The full suite has one known out-of-scope failure because the canary expected-migration
  constant still points to `0013`; Task 4 owns that update. All 1143 other executed tests passed.
- The worker suite emits one pre-existing Starlette/httpx deprecation warning; Task 3 adds no
  warnings.
