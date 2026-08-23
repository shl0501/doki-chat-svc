# Task 1 Report: Persist and expose claim identity

## Status

Implemented and committed. Task 1 is complete for the migration, schema metadata,
repository port contract, and claim-version assignment/return paths.

## Commits

- `9ddbb855375649b3edb4c98daa239c1d126cda5b` — `feat: add assessment claim versions`
- Pending report commit: this report file.

## Files changed

- `migrations/versions/0014_assessment_lease_fencing.py`
- `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- `src/relationship_quest_chat/ports/chapter_run_repository.py`
- `src/relationship_quest_chat/adapters/storage/in_memory.py`
- `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- `tests/test_fresh_migration_path.py`
- `tests/test_split_run_repository_contract.py`

## RED evidence

Ran:

```text
uv run pytest tests/test_split_run_repository_contract.py::test_expired_leases_are_recovered_to_pending tests/test_fresh_migration_path.py -q
```

Result before implementation:

```text
Fssssssss [100%]
1 failed, 8 skipped
AttributeError: 'AssessmentJob' object has no attribute 'claim_version'
```

The failure was the expected missing claim identity in the in-memory claim result.

## GREEN evidence

Ran the mandated focused command after implementation:

```text
1 passed, 8 skipped in 0.20s
```

The PostgreSQL migration cases were skipped because `RQC_DATABASE_URL` was not
configured. The full shared repository contract also passed for available adapters:

```text
52 passed, 47 skipped in 0.33s
```

Additional verification:

```text
uv run ruff check <changed files>
All checks passed!
```

## Self-review

- Added revision `0014_assessment_lease_fencing` after `0013_binary_chapter_outcome`.
- Added non-null `runtime.assessment_jobs.claim_version` with server default `0` and
  downgrade limited to dropping that column.
- Added migration preservation/default/downgrade coverage and fresh-head metadata
  assertions.
- Added `StaleAssessmentClaim`, exposed `AssessmentJob.claim_version`, removed the
  completion method from the port, and added claimed-recording/fenced-failure port
  signatures.
- Incremented and returned claim versions in both in-memory and PostgreSQL claims.
- Confirmed lease recovery leaves `attempts` unchanged while claim versions advance
  from `1` to `2`.

## Concerns

- PostgreSQL migration and adapter execution could not be exercised locally because no
  database URL was configured; those tests are recorded as skipped.
- Worker call sites and full fenced mutation behavior are downstream Task 2/Task 3
  work. Existing worker test doubles still use the pre-Task-1 method signatures until
  those tasks update them.

## Fix-round evidence

Review issue: `_SingleJobRepository` constructed `AssessmentJob` without the required
claim identity. The test fixture now supplies `claim_version=1`, representing its first
claim. No worker production behavior was changed.

RED command:

```text
uv run pytest tests/test_chat_worker.py::test_worker_uses_the_pinned_revisions_not_the_current_pointer -q
```

Before the fix: failed with `TypeError: AssessmentJob.__init__() missing 1 required
positional argument: 'claim_version'`.

GREEN command:

```text
uv run pytest tests/test_chat_worker.py::test_worker_uses_the_pinned_revisions_not_the_current_pointer -q
```

After the fix: `1 passed, 1 warning` (the warning is the existing Starlette/httpx
deprecation warning).

Lint:

```text
uv run ruff check tests/test_chat_worker.py
All checks passed!
```

Fix commit: `e47ec34d12022481e83f23d5a3d487b039e9826b`.
