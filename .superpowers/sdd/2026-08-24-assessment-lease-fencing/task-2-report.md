# Task 2 Report: Fence and Atomically Finish Repository Mutations

## Status

Complete for the approved Task 2 repository scope.

Both adapters now reject stale assessment record/failure mutations, and a current claimed
record persists the assessment and marks its job `DONE` under the same lock or transaction.
The inline `record_assessment(...)` behavior remains unchanged. No worker production,
heartbeat, metrics, frontend, migration, or generic queue-abstraction changes were made.

## Commits

- `b831d8c` — `fix: fence assessment job mutations`
- Report follow-up commit — `docs: add assessment lease fencing task 2 report`

## Files

- `src/relationship_quest_chat/adapters/storage/in_memory.py`
  - Extracted the existing recording body into a lock-owned private helper.
  - Added active assessment-claim validation for `RUNNING`, matching `claim_version`, and a
    live lease.
  - Added atomic `record_claimed_assessment(...)` completion under `_lock`.
  - Fenced retry and terminal failure before any state mutation.
- `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
  - Extracted the existing recording transaction body into a connection-owned helper.
  - Added `SELECT ... FOR UPDATE` claim validation using the database clock.
  - Added assessment persistence plus `DONE` in one transaction.
  - Added one conditional fenced failure `UPDATE`, followed by missing-vs-stale distinction
    when no row changes.
- `tests/test_split_run_repository_contract.py`
  - Added shared stale/current-owner recording coverage.
  - Added shared stale retry and stale terminal-failure coverage.
  - Updated existing valid failure calls to pass the claim version returned by claim.
- `tests/test_split_run_repository_postgres.py`
  - Added the required two-repository stale-A/reclaimed-B transaction regression.
- `.superpowers/sdd/2026-08-24-assessment-lease-fencing/task-2-report.md`
  - This report.

## RED Evidence

Before either adapter production file was edited:

```text
uv run pytest tests/test_split_run_repository_contract.py \
  -k 'claim_version or stale_assessment or claimed_assessment' -q

3 failed, 3 skipped, 99 deselected in 0.21s
```

The in-memory failures were the intended missing behavior:

- `record_claimed_assessment` did not exist;
- `fail_assessment_job` did not accept `claim_version`.

The PostgreSQL-specific regression was also added before PostgreSQL production edits. Its
targeted run skipped because no PostgreSQL test database was available:

```text
uv run pytest tests/test_split_run_repository_postgres.py \
  -k 'stale_assessment_claim' -q

1 skipped, 6 deselected in 0.12s
```

## GREEN Evidence

After the minimal in-memory implementation:

```text
uv run pytest tests/test_split_run_repository_contract.py \
  -k 'claim_version or stale_assessment or claimed_assessment' -q

3 passed, 3 skipped, 99 deselected in 0.15s
```

The broader in-memory assessment slice then passed after adapting existing valid failure calls
to the Task 1 interface:

```text
uv run pytest tests/test_split_run_repository_contract.py -k 'assessment' -q

10 passed, 10 skipped, 85 deselected in 0.18s
```

Fresh final Task 2 verification:

```text
uv run pytest tests/test_split_run_repository_contract.py \
  tests/test_split_run_repository_postgres.py -q

55 passed, 57 skipped in 0.27s
```

Static and whitespace verification:

```text
uv run ruff check \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  tests/test_split_run_repository_contract.py \
  tests/test_split_run_repository_postgres.py

All checks passed!

git diff --check

exit 0
```

## PostgreSQL Skip Status

All PostgreSQL-marked contract and adapter-specific cases skipped because PostgreSQL was not
available in this environment. The final repository result therefore contains 57 skips,
including the new two-repository fencing regression. PostgreSQL runtime behavior was not
executed locally; SQL construction, lint, import, and collection paths were exercised.

## Self-Review

- Claim validation occurs before the same-payload early return in both adapters, so an
  idempotent payload cannot bypass the fence.
- In-memory validation, aggregate/event mutation, and `DONE` transition all occur while the
  same `_lock` is held.
- PostgreSQL locks the job row, validates status/version/lease using `now()`, records through
  the existing transaction body, and sets `DONE` before the transaction commits.
- PostgreSQL failure uses one state-changing statement with all fence predicates. A zero-row
  result raises `ChapterRepositoryError` only for a missing job and `StaleAssessmentClaim` for
  any existing non-current claim.
- Retry `attempts` and backoff behavior are unchanged after a valid fence.
- The inline recording method still enters the same original recording logic without reading
  or mutating an assessment job.
- Contract tests cover stale recording, stale retry, stale terminal failure, preservation of
  the live claim, current-owner recording, and completion visibility.
- The PostgreSQL regression directly checks that stale operations leave B `RUNNING` with no
  assessment, then checks that B's assessment and `DONE` become visible together.
- Diff review found no worker production, heartbeat, metrics, frontend, migration, generic
  abstraction, or unrelated file changes.

## Concerns

- PostgreSQL was unavailable, so the new PostgreSQL transaction regression is present but
  skipped locally. It should be run in a PostgreSQL-enabled environment before integration.
- The full suite currently reports `4 failed, 1138 passed, 173 skipped`. Three failures are the
  expected worker/signature incompatibilities deferred to the worker task by the explicit
  Task 2 scope; one is the pre-existing canary migration-head constant still pointing at
  revision `0013` after Task 1 added revision `0014`.
- `ruff format --check` reports existing formatting drift in unchanged portions of
  `tests/test_split_run_repository_contract.py` and `tests/test_split_run_repository_postgres.py`.
  Changed lines were kept formatter-compatible, and `ruff check` plus `git diff --check` pass.
