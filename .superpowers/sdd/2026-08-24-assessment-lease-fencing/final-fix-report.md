# Assessment Lease Fencing Final-Fix Report

## Status

Complete. The single final-review round is implemented in commit `d687d08` without
frontend, persona, heartbeat, metrics, model, prompt, generation topology, or generic
abstraction changes.

## Fixes

- Removed `complete_assessment_job` from both concrete adapters and deleted PostgreSQL
  `_finish_job`. Shared tests and worker comments no longer use or describe the legacy
  completion path. A shared contract assertion requires that method to be unavailable.
- Kept `DONE` reachable only inside `record_claimed_assessment`, after live-claim validation
  and assessment persistence.
- Added shared stale same-payload coverage: an inline payload is pre-stored, the first claim
  expires and is reclaimed, the stale same-payload record is rejected, and the current claim
  remains usable and completes the job.
- Added PostgreSQL-only transactional evidence with a test trigger that raises on the final
  `RUNNING -> DONE` update. The test proves the prior assessment/aggregate writes roll back
  with DONE, then proves the unchanged claim can complete after the trigger is removed.
- Added PostgreSQL-only lock evidence with a trigger and advisory-lock barrier. The test
  observes claimed recording blocked after taking the job-row lock, waits for the lease to
  expire according to the database clock, observes recovery waiting on a transaction lock,
  and proves recording commits DONE before recovery can proceed or reclaim the job.
- Updated deploy and rollback ordering so all workers of the outgoing assessment version
  stop claiming, drain in-flight work, exit, and reach zero replicas before any worker of the
  incoming version starts. The runbook explicitly states mixed assessment worker versions
  are not fenced. API and generation rollout behavior is preserved.

## RED / GREEN

Tests were changed before production code.

After correcting the new test's initial placement, the pre-production RED command was:

```text
uv run pytest \
  tests/test_split_run_repository_contract.py::test_legacy_unfenced_assessment_completion_is_unavailable \
  tests/test_split_run_repository_contract.py::test_stale_same_payload_recording_is_rejected_before_idempotency \
  -q

1 failed, 1 passed, 2 skipped
```

The expected failure showed the in-memory concrete adapter still exposed
`complete_assessment_job`. The same-payload test already passed because the existing claimed
recording order validates the claim before entering idempotency handling; this round adds the
missing regression evidence rather than changing that production order.

After removing the legacy methods and updating helpers/comments:

```text
uv run pytest tests/test_split_run_repository_contract.py \
  -k 'jobs_are_claimed or legacy_unfenced or stale_same_payload or stale_assessment_recording or pending_assessment_stats' \
  -q

5 passed, 5 skipped
```

The PostgreSQL evidence tests required no production hook or transaction change. They were
added against the existing minimal transaction and passed on real PostgreSQL through the
official isolated gate.

## PostgreSQL Status

An initial direct run without `RQC_DATABASE_URL` collected the PostgreSQL-only file and
reported 9 explicit skips. The repository's official gate was then run against the already
available local PostgreSQL service. It created a disposable database, migrated to head,
published and verified content, ran the complete `pg` lane with skips forbidden, and removed
the database:

```text
scripts/gate_postgres.sh

180 passed, 1143 deselected, 1 warning
postgres gate: OK (temporary database removed)
```

Final PostgreSQL skip status: **0 skips in the authoritative PostgreSQL gate**.

## Verification

Focused repository, worker, docs, and migration command:

```text
98 passed, 81 skipped, 1 warning
```

Those skips came from the unconfigured direct process; the separate PostgreSQL gate above
executed the PostgreSQL lane with zero skips.

Full suite:

```text
uv run pytest -q
1146 passed, 177 skipped, 1 warning in 7.72s
```

Static and whitespace checks:

```text
uv run ruff check .
All checks passed!

git diff --check
exit 0
```

## Concerns

- No unresolved fencing or rollout concern remains in this review scope.
- The ordinary full-suite process did not export a PostgreSQL DSN, so its environment-marked
  PostgreSQL tests appear as skips; the official disposable-database gate independently ran
  all 180 PostgreSQL tests with zero skips.
- Test runs emit one pre-existing Starlette/httpx deprecation warning from the virtual
  environment. This round adds no warning.

## Commits

- `d687d08` — `fix: close assessment lease fencing review gaps`
- Report follow-up commit — this file.
