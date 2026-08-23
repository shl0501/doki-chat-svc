# Assessment Lease Fencing Design

Date: 2026-08-24
Status: Approved

## 1. Objective

Prevent an assessment worker whose lease has expired from recording an assessment
or changing an assessment job after another worker has reclaimed the same
`(run_id, turn_no)` job.

The change must preserve:

- current assessment ordering, backoff, and recovery behavior;
- inline assessment writes that do not originate from a claimed worker job;
- in-memory and PostgreSQL adapter parity;
- the current Writer/Assessor model-call topology;
- existing immutable run, content, and settlement contracts.

This work does not add frontend changes, worker metrics, provider fallbacks, or a
general queue framework.

## 2. Confirmed Root Cause

`assessment_jobs` identifies a job only by `(run_id, turn_no)`. A claim changes its
status to `RUNNING` and sets `lease_expires_at`, but it does not create a claim
identity. `AssessmentJob` therefore returns only `run_id`, `turn_no`, and the retry
counter `attempts`.

The worker later calls:

```text
record_assessment(run_id, turn_no, ...)
complete_assessment_job(run_id, turn_no)
fail_assessment_job(run_id, turn_no, ...)
```

None of these calls proves that the caller still owns the current lease.
PostgreSQL `_finish_job` updates only by `(run_id, turn_no)`, and the in-memory
adapter does the same.

The defect was reproduced deterministically against the in-memory adapter:

```text
worker A claims versionless job
-> A lease expires
-> recovery returns the job to PENDING
-> worker B reclaims it
-> stale worker A calls fail_assessment_job(..., retry_delay=0)
-> B's live RUNNING job becomes PENDING
-> worker C claims the same job while B is still processing it
```

Observed diagnostic output:

```text
recovered 1
first and second claims both expose attempts=0
stale_fail_reopened_live_claim [('run_fence_repro', 1, 1)]
```

The same missing identity also permits stale `DONE`, terminal `FAILED`, and stale
assessment persistence. Lease expiration by itself is not fencing: it enables
recovery, but it does not prevent the prior owner from writing afterward.

## 3. Existing Working Pattern

`generation_jobs` already uses claim fencing:

- every claim increments `attempts`;
- the returned `GenerationJob` carries that claim attempt;
- every worker mutation receives `claim_attempt`;
- the adapter verifies active status, matching attempt, and an unexpired lease;
- stale mutations raise `StaleGenerationClaim`.

Assessment jobs cannot reuse `attempts` directly. For assessments, `attempts` is
the failed-attempt/backoff count and increments when a retry is scheduled, not on
every claim. Lease recovery intentionally leaves it unchanged. Reinterpreting it
as claim identity would alter retry limits and operational semantics.

## 4. Approaches Considered

### 4.1 Reuse `attempts`

Rejected. Claim generations and failed processing attempts are different state.
Changing `attempts` on every claim would silently change max-attempt behavior and
historical metrics.

### 4.2 Store an opaque UUID claim token

Viable but not chosen. It adds token generation and per-row SQL complexity without
providing stronger semantics than a monotonic integer for this single-row state
machine.

### 4.3 Add a monotonic `claim_version`

Chosen. Each successful claim atomically increments the job's version. The worker
must present that exact version for every claim-owned write. Recovery does not
increment it; the next claim does. Therefore old and current workers are
distinguishable even when retry `attempts` is unchanged.

## 5. Data Model

Add an additive migration after `0013_binary_chapter_outcome`:

```text
runtime.assessment_jobs.claim_version
INTEGER NOT NULL DEFAULT 0
```

Migration requirements:

- revision: `0014_assessment_lease_fencing`;
- down revision: `0013_binary_chapter_outcome`;
- upgrade is safe with existing rows because version `0` means never claimed under
  the new contract;
- downgrade drops only `claim_version`;
- no reset, reseed, or empty-table precondition;
- SQLAlchemy metadata declares the same default and nullability.

The in-memory `_Job` representation gains `claim_version: int = 0`.

## 6. Port Contract

Add:

```python
class StaleAssessmentClaim(ChapterRepositoryError):
    """An assessment worker no longer owns the current live lease."""
```

Extend the claimed job:

```python
@dataclass(frozen=True, slots=True)
class AssessmentJob:
    run_id: str
    turn_no: int
    attempts: int
    claim_version: int
```

Keep the existing inline method unchanged and add one worker-only atomic method:

```python
def record_assessment(
    run_id: str,
    *,
    turn_no: int,
    before: ChapterSnapshot,
    after: ChapterSnapshot,
) -> None: ...

def record_claimed_assessment(
    run_id: str,
    *,
    turn_no: int,
    before: ChapterSnapshot,
    after: ChapterSnapshot,
    claim_version: int,
) -> None: ...

def fail_assessment_job(
    run_id: str,
    turn_no: int,
    *,
    retry_delay_seconds: float | None,
    claim_version: int,
) -> None: ...
```

`record_assessment(...)` remains the inline path used by synchronous application
logic. It does not inspect or mutate the outbox job. Assessment workers must use
`record_claimed_assessment(...)`; that method validates the claim, persists the
assessment, and marks the job `DONE` in one transaction. Failure remains a
claim-owned transition and always requires the version returned by
`claim_assessment_jobs`.

## 7. Claim Semantics

Both adapters implement:

```text
PENDING eligible row
-> status = RUNNING
-> claim_version = claim_version + 1
-> lease_expires_at = current authoritative clock + lease_seconds
-> return attempts and claim_version
```

PostgreSQL `_CLAIM_SQL` increments and returns `claim_version` in the same atomic
statement. The ordered reread must include and return the version assigned to each
claimed row.

`recover_expired_leases` continues to change only:

```text
RUNNING expired -> PENDING
lease_expires_at -> NULL
```

It does not change `attempts` or `claim_version`.

## 8. Fenced Mutation Semantics

An active claim satisfies all of:

```text
status = RUNNING
claim_version = supplied claim_version
lease_expires_at IS NOT NULL
lease_expires_at > authoritative current time
```

Otherwise the adapter raises `StaleAssessmentClaim` and changes nothing.

### 8.1 Recording and completing a claimed assessment

`record_claimed_assessment` validates the supplied claim inside the same
transaction or in-memory lock as aggregate CAS, assessment append,
relationship/topic event append, cursor projection, and the final transition to
`DONE`.

PostgreSQL locks the assessment job row with `SELECT ... FOR UPDATE`, validates the
claim, and only then performs the existing assessment transaction and marks the
locked job `DONE`. This prevents recovery or another mutation from crossing the
fence between validation, persistence, and completion.

The existing idempotent same-payload no-op remains valid only after the current
claim has been validated. A stale worker may not use an already-stored payload to
bypass the fence.

The unchanged inline `record_assessment` path preserves existing synchronous
behavior and does not inspect the outbox job.

### 8.2 Failing a job

PostgreSQL failure handling uses one fenced `UPDATE` whose predicate contains run,
turn, status, claim version, and live lease. A zero row count distinguishes:

- missing job: `ChapterRepositoryError`;
- existing but non-current claim: `StaleAssessmentClaim`.

The in-memory adapter checks the same predicates under its lock before mutation.

Retry behavior remains unchanged after a valid fence:

- `retry_delay_seconds=None` -> `FAILED`;
- numeric delay -> `PENDING`, `attempts += 1`, and DB/process-clock-relative
  `next_retry_at` according to adapter authority;
- successful claimed recording -> `DONE` in the recording transaction.

## 9. Worker Behavior

The assessment worker passes `job.claim_version` to claimed recording and all
failure paths. A successful `record_claimed_assessment` call finishes the job, so
the worker does not make a separate completion call.

`StaleAssessmentClaim` means another worker owns or may own the job. The stale
worker must:

- stop processing that job;
- log at informational or warning level with run, turn, and claim version;
- not schedule backoff;
- not mark terminal failure;
- not retry a repository mutation with the same claim.

Because recording and completion are atomic, there is no interval in which an
assessment is committed but its job remains `RUNNING`. A rolled-back transaction
leaves both the assessment and job unchanged; a committed transaction contains
both the assessment and `DONE` state.

No lease-renewal heartbeat is introduced in this scope. A legitimately slow worker
may lose its lease and have its result rejected; the queue's recovery path then
reprocesses the job. Heartbeats are a separate latency/efficiency enhancement, not
required for correctness fencing.

## 10. Verification Strategy

### 10.1 Shared adapter contract tests

Add tests proving for both adapters:

- every reclaim returns a strictly larger `claim_version`;
- recovery itself does not change retry `attempts`;
- stale retry cannot reopen the new claim as `PENDING`;
- stale terminal failure cannot mark the new claim `FAILED`;
- stale claimed recording cannot persist assessment, move the aggregate cursor,
  or mark the job `DONE`;
- current claimed recording atomically persists and completes the job;
- current retry and terminal failure still work;
- inline `record_assessment(...)` remains valid.

### 10.2 PostgreSQL concurrency tests

Use two repository instances/connections to prove:

- worker A's lease expires and worker B reclaims with a new version;
- A's fenced record/fail operations raise `StaleAssessmentClaim`;
- B remains `RUNNING` until its own valid mutation;
- no stale append or aggregate movement survives the rejected transaction.

### 10.3 Worker tests

Prove:

- the worker forwards the returned claim version to claimed recording;
- every backoff/terminal-fail path forwards it to `fail_assessment_job`;
- `StaleAssessmentClaim` during claimed record or fail is swallowed as lease
  loss and does not trigger another state mutation;
- unrelated provider, validation, and conflict handling remains unchanged.

### 10.4 Migration and schema tests

Prove:

- head schema contains non-null `claim_version` with default `0`;
- upgrade preserves a pre-existing assessment job row;
- the preserved row reads version `0`;
- downgrade removes only the new column;
- migration chain still reaches head.

## 11. Rollout and Compatibility

Deployment order remains migration before code. The additive default lets old code
continue operating during a short rolling window, but old assessment workers do
not provide fencing. Operational rollout should therefore restart or drain all old
assessment workers immediately after the new code is live; mixed worker versions
must not be treated as fenced.

Rollback of code alone restores the old unfenced behavior but does not corrupt the
new column. Full downgrade may drop the column only after new workers have stopped.

## 12. Non-Goals

- Frontend API or CI work.
- Generation-job changes.
- Assessment lease renewal or heartbeat.
- Queue backlog and worker-progress metrics.
- Changes to retry limits or backoff calculation.
- Changes to assessment content, LLM prompts, or model configuration.
- Data-preserving redesign of migration `0013`.
- Generalization to arbitrary queue/job types.

## 13. Success Definition

The work succeeds when a deterministically reproduced stale assessment worker can
no longer persist an assessment or change job state after a reclaim, while the
current owner and inline assessment paths retain existing behavior in both
adapters, all migration and worker tests pass, and no unrelated deployment scope is
introduced.
