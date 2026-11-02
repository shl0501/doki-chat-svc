# Assessment failures and explicit recovery

Assessment failures retain the missing turn in the ordered projection cursor. They
never complete a finalization barrier by substituting an assessment. The accepted
finalization request, content snapshot, model/prompt revisions, raw results, and
canonical assessment history remain unchanged by recovery.

## Automatic policy

The assessment worker records `retry_started_at` on the first claim. Queue time
before that claim does not consume the retry epoch. Subsequent claims use database
elapsed time, including worker downtime and retry delays. The worker checks that
budget before starting inference and includes processing time when scheduling a
retry. A call already executing keeps the existing provider timeout and lease
renewal behavior; the epoch does not forcibly cancel a blocking SDK call.

| Failure | Action |
| --- | --- |
| Timeout, HTTP 429, HTTP 5xx, transport | Retry with typed provider metadata |
| Authentication or invalid-request HTTP 4xx | Terminal `FAILED`; repair the cause before explicit recovery. With `RQC_ASSESSMENT_INVALID_REQUEST_RETRY_ENABLED=true`, an `invalid_request` is retried once after 60 s and becomes `FAILED` only when the next attempt fails with `invalid_request` again |
| Pinned content/input mismatch | Terminal `FAILED`; never silently change the pins |
| Response validation after existing repair | Bounded retry, recorded as `response_validation` |
| Storage failure | Retry the same validated object up to three times; then `FAILED` with `persistence`, requiring explicit recovery |
| Projection failure | Retain durable projection work and retry only projection; emit `projection` failure kind |

Legacy provider exceptions without metadata retain bounded `unknown` retries.
Known 4xx errors must be mapped to the typed provider error at the adapter boundary.
No new prompt or repair behavior is introduced here.

`RQC_WORKER_MAX_ATTEMPTS` remains the count limit (default 3), and
`RQC_WORKER_BACKOFF_BASE_SECONDS` remains the base (default 2). The new controls are:

- `RQC_ASSESSMENT_RETRY_BUDGET_SECONDS=300`: maximum elapsed retry epoch.
- `RQC_ASSESSMENT_BACKOFF_MAX_SECONDS=60`: cap on exponential backoff, before
  jitter in the range 80–100% of that delay.

A provider `Retry-After` is a minimum delay. It can exceed the exponential cap,
but must fit strictly inside the remaining epoch. Otherwise the job becomes
`FAILED`; it never sends a request earlier than the provider requested. All waits
are durable retry timestamps, so a sleeping retry holds no inference slot.

Projection of a later saved result waits while an earlier turn is missing. Each such gap
increments `assessment_projection_jobs.gap_streak` and keeps the first `gap_since`. With
`RQC_ASSESSMENT_PROJECTION_GAP_BACKOFF_ENABLED=true` the next projection attempt waits 1, 2, 4 … 60 s
instead of the poll interval, `assessment.projected` is logged only on progress, on the first gap and
every 60th gap, and `assessment.projection_gap_stuck` (`gapStreak`, `gapSeconds`) is logged once per
hour per run after 30 minutes of gap.

The first provider input fingerprint is saved under the live claim before sending
the request. Every later attempt must match it. Migration
`0012_assessment_recovery` adds the retry/pin/failure columns and recovery audit.
Previously claimed jobs conservatively start their epoch at their original enqueue
time; unclaimed jobs start when first claimed. Pre-migration failures acquire a
fingerprint from their existing immutable pins during explicit recovery.

## Operator command

Use operator database access on the intended environment. The command never
constructs a provider client and does not need provider credentials. Its default
operation only reads state:

```sh
python -m relationship_quest_chat.operations.assessment_recovery \
  --run-id RUN_ID --turn-no 1
```

The output includes the current claim version, attempts, last failure kind,
original input fingerprint, retry epoch, and recovery history. It also measures
`oldest_blocked_lane_seconds` for this run: the age since enqueue of the first
unapplied turn when that turn is `FAILED` or a saved unprojected result proves a
blocked projection. The value is capped at one year and is null for an unblocked
or abandoned run. This is an actual per-run database observation, not a global
worker metric or a provider latency estimate.

After repairing the cause, submit a concrete request using the observed version:

```sh
python -m relationship_quest_chat.operations.assessment_recovery \
  --run-id RUN_ID --turn-no 1 --recover \
  --user-id RUN_OWNER --expected-claim-version 3 \
  --actor oncall-operator --reason 'Provider credentials repaired' \
  --recovery-id INCIDENT_UNIQUE_REQUEST_ID
```

The authenticated shell/database role is the authorization boundary; `--actor`
is mandatory attribution, not an impersonation-proof authentication claim. This
command is intentionally not exposed as a public HTTP recovery route.

The repository transaction verifies run ownership, status, claim version, and
input fingerprint, then writes `runtime.assessment_recovery_audit` with the actor,
reason, request id, original claim, prior failure count/kind, action, fingerprint,
and database timestamp. It chooses one action:

- `PROJECT_SAVED_RESULT`: verify the immutable saved result and request projection.
  It never requeues inference or edits the raw result or accepted claim version.
- `REQUEUE_INFERENCE`: only an inactive `FAILED` job without raw data can receive a
  fresh retry epoch. The original input fingerprint is retained, and the claim
  version advances so previous workers remain fenced.

Always reuse the same `--recovery-id` and exact request after a timeout or an
uncertain response. It returns the existing receipt without resetting another
attempt. Rebinding an id to different attribution or input is rejected. A new
incident requires a new id and a fresh inspection. Active `RUNNING` jobs, including
expired claims, are rejected; lease recovery belongs to the existing sweeper.
`PENDING`, abandoned, and completed runs cannot be newly reset. Exact receipts
remain idempotently readable after projection or completion.

Abandoned runs are excluded from new inference claims and pending/failed worker
backlog statistics. Their existing records remain available for inspection.
Already-running inference may commit raw results, while the projector retires
abandoned work without applying relationship evidence. FREE_CHAT still has no
assessment job or recovery path.

## Expired inline acceptance

The active assessment worker also reconciles expired inline generation leases.
This covers an HTTP request cancelled while shielded database acceptance is still
running, or an API process that exits after acceptance without returning a session.
Cleanup does not depend on the client making another request.

Each assessment poll schedules at most one reconciliation task on the existing
control executor, even when inference slots are full or no assessment is queued.
It scans at most `RQC_ASSESSMENT_BATCH_SIZE` candidates per pass and handles only
`inline` jobs in `GENERATING_TEXT`, `TEXT_COMMITTED`, or `PREPARING_TURN_OUTPUT`
whose non-null lease has expired according to database time. It does not perform
generation or start a generation worker. Existing per-run recovery calls remain
supported; repository callers can pass `batch` to bound recovery (default 100).

The candidate scan holds no row locks. Each candidate then has a separate
transaction with `FOR UPDATE SKIP LOCKED`, rechecking its current attempt and
expiry before recording `FAILED`, `INLINE_LEASE_EXPIRED`, and the failed event.
A renewed lease, completed job, or newer attempt is left alone. The admission
failure trigger releases an applicable `RESERVED` credit in that same transaction;
an event-write failure rolls back the failure and credit transition together.
The transaction never moves on to another run while holding the policy lock.
Committed dialogue, transferred assessment work, and saved raw results remain
intact. Successful cleanup emits `generation.lease_recovered` with
`executionMode=inline` and a bounded count. A temporary database error leaves work
for a later poll.
