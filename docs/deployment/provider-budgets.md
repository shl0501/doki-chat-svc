# Provider budgets and fleet validation

The adapters enforce one process-wide budget shared by every client instance, model,
generation, assessment, repair and explicit retry. This is a conservative shared
allocation across configured providers, not a distributed semaphore or vendor quota
discovery mechanism. API clip/classification run in a separate service and require
their own allocation. No generation or delivery worker is introduced.

| Environment setting | Default | Meaning |
| --- | ---: | --- |
| `RQC_PROVIDER_MAX_CONCURRENCY` | 4 | Admitted live provider calls/streams per process |
| `RQC_PROVIDER_MAX_WAITERS` | 16 | Maximum additional synchronous and asynchronous waiters together; zero rejects immediately |
| `RQC_PROVIDER_WAIT_TIMEOUT_SECONDS` | 0.25 | Maximum wait to acquire capacity, separate from the pinned request timeout |
| `RQC_PROVIDER_RPM` | 0 | Starts per rolling minute allocated to this process; zero is explicitly unconfigured/observe-only |
| `RQC_PROVIDER_TPM` | 0 | Reserved tokens allocated to this process; zero is explicitly unconfigured/observe-only |

Concurrency always applies. Setting RPM or TPM to zero does not claim protection
against a provider's rate quota. Environment values are validated during runtime
settings loading and snapshotted when the first adapter acquires the process budget.
Restart processes to change limits; do not mutate environment variables in place.
The default values are local resource bounds, not a claim that 100 or 1,000 active
calls can be served. Confirmed provider/account limits and scenario measurements are
still rollout prerequisites.

All OpenAI SDK constructors, injected real OpenAI clients, traced clients, and Gemini
per-request HTTP options disable SDK retries. One explicit attempt therefore makes
one accounted SDK request. Durable retry and repair policies must reacquire capacity;
the existing model configuration and digest remain unchanged. This deliberately
supersedes its `max_retries` setting at the transport boundary. Transient retry
classification is exported through backward-compatible `AuthorClientError` optional
metadata: `retryable`, `retry_after_seconds`, `failure_kind`. Status 408/timeouts,
429, 409/5xx, and transport errors are retryable; 401/403 and remaining request 4xx
are permanent. Retry-After delta seconds or HTTP dates are normalized without
logging headers or exception messages. Existing `AuthorClientError(message)` remains
valid with unknown metadata. Response validation continues to use existing permanent
error classes.

Waiting is FIFO across synchronous and asynchronous roles. A large TPM reservation
at the head can delay smaller requests, but every waiter has a finite deadline. A
cancelled waiter is removed immediately. A caller cancelling `asyncio.to_thread`
does not release the running blocking adapter's permit. Streams hold capacity until
the SDK stream closes, including error and repeated cancellation paths. Cleanup
errors preserve cancellation from the stream body or during cleanup; they cannot
turn a disconnected caller into an ordinary retryable failure. The permit remains
held until the close attempt finishes, even if that close attempt fails. Cleanup
cannot free capacity while the underlying call is still alive. A provider stream
whose close never returns therefore holds its permit; alert on sustained inflight
and use the configured provider timeout/process lifecycle to recover.

TPM admission reserves serialized request messages/schema UTF-8 bytes plus 512 bytes
of envelope allowance plus the pinned `max_output_tokens`. This is an intentionally
conservative **estimate**, not a provider tokenizer or a guaranteed billing ceiling.
It does not alter or truncate prompts or output settings. Vendor tokenization,
reasoning and hidden framing may differ. Actual `total_tokens` (or normalized input
+ output usage) reconciles the reservation. Adapters record known usage before
response validation and user callbacks, so invalid JSON, abnormal finish, callback
failure, cancellation, or close failure cannot discard usage already received.
Missing usage retains the estimate. Underestimated usage creates debt and stops further
admissions until sufficient budget expires; it cannot undo already consumed tokens.
Active reservations do not expire mid-stream. Finished usage is retained for 60–61
seconds after completion in bounded one-second buckets, so long streams and failed
attempts cannot release token budget early. A single estimate larger than the
process TPM allocation fails permanently with `failure_kind=capacity`; it is never
silently truncated. Other capacity rejection is retryable. RPM admission reserves
a pending start slot that does not expire during request preparation. The actual
SDK boundary converts that slot into a timestamp retained for 60 seconds. A permit
released before any SDK start returns its pending RPM and token reservations;
failed preparation therefore cannot create phantom billed usage or expire a
reserved start before it actually occurs.

## Metrics

Existing redacted operational JSON events now separate:

- `provider.admitted`: queue wait, reservation size, admitted inflight and whether
  RPM/TPM enforcement is configured.
- `provider.call_started`: emitted immediately before the actual SDK invocation,
  with actual provider inflight. Count events to measure actual attempts, including
  explicit repair/retry; rejected/invalid requests do not emit this event.
- `provider.call_finished`: actual invocation/stream lifetime through cleanup,
  provider inflight, known usage flag and token count when available. Unknown usage
  is not reported as zero. Errors also finish the actual-call lifetime.
- `provider.budget_rejected`: saturation, finite wait timeout or oversized token
  request, with bounded queue/inflight and retryability.
- `db.pool_checkout`: connection acquisition duration and PASS/FAIL. This includes
  connection establishment and pre-ping as well as pool waiting; it excludes query
  execution. It is not a claim to isolate pure queue wait from connection setup.

The existing assessment load/persist, projection lag and lease/retry events remain
the source for storage/projection health. Oldest FAILED/projection-gap age requires
the companion recovery/audit lane; a registered event field alone is not a metric.
Provider metrics
contain no prompt text, output text, API keys, raw headers or exception messages.
Join them with process/service labels supplied by the logging collector. Successful
SDK execution and completed settlement are different metrics; these events do not
hide FAILED assessment gaps or authorize settlement success.

## Offline fleet gate

Run the arithmetic validator using the serving Python environment:

```sh
python -m relationship_quest_chat.operations.provider_fleet_budget \
  docs/deployment/provider-budget-validation-profile.json
python -m relationship_quest_chat.operations.provider_fleet_budget \
  /path/to/confirmed-provider-allocation.json --require-confirmed
```

The bundled profile is a synthetic conservative validation fixture, not an approved
production allowance or a 100/1,000-user load target. It deliberately has
`confirmed: false`; the second command rejects it. Its two independent groups reserve 12 chat processes / 48 concurrent calls /
240 RPM / 240,000 TPM and 8 API processes / 32 concurrent calls / 160 RPM /
160,000 TPM. No provider request is made.

Each allocation is nested under an explicit, nonsecret quota-group `id`. Bind
deployment roles to the account quota they actually consume; model names and
service names alone do not determine quota ownership. Never include API keys in
this file. The validator checks each group independently, so unused API quota
cannot cover an overallocated chat group. Overall role coverage is checked across
groups. A compact single-group profile with `quota`/`allocations` is also accepted
for a fleet reviewed to share one account.

For each allocation the validator multiplies the per-process budget by
`processes_per_replica × (max_replicas + surge_replicas + draining_replicas)`, then
sums allocations within each group and rejects any quota excess. All three per-process limits
must be positive for this fleet gate. Production validation also requires every
allocation to explicitly declare `rate_mode: "enforce"`; positive numbers beside
an API shadow mode do not pass enforcement validation. Generation, assessment, repair, API clip and
API classification roles must all be represented. Shared role budgets appear once
in a single allocation (as clip/classification do in the fixture); distinct processes
appear as separate allocations. Include every additional consumer of the same
provider/account quota in the reviewed allocation. Review the actual grouping against provider account/key ownership; different
model names under one account can share a quota group.

For API integration, map `API_PROVIDER_MAX_CONCURRENT` and the configured API RPM/TPM
to its per-process allocation. API uses `API_PROVIDER_CAPACITY_MODE=shadow` when
quotas are unconfirmed; a production enforce gate must use confirmed RPM/TPM and its
required output reserve. Chat's pinned output maximum already supplies its output
reservation. API HTTP pool lanes/finalization concurrency are separate resources
and must not be added to provider call totals as if they made model calls.

Before live expansion, verify actual replica/process/surge/draining maxima against
this reviewed profile and provider quota evidence. A static gate cannot prevent an
operator from starting extra processes or another service from sharing the key.
Use deployment caps to preserve the arithmetic invariant. At 100 and then 1,000
active-call tests, record request arrival rate, actual model attempts, token usage,
queue rejections, provider 429s, assessment gap age and settlement outcomes; user
concurrency alone is not provider request concurrency.

Roll back or reduce admission if provider 429s persist, token estimates materially
underreserve, accepted work grows without bound, lease/FAILED gaps increase, or the
settlement contract regresses. Rate limits can return to observe-only only together
with reduced admission that fits the last confirmed allocation; disabling rate
enforcement alone is not a safe scale-up. Concurrency enforcement remains enabled.
No migration or persisted content/prompt change is part of this provider change.

## Generation replica arithmetic

`python -m relationship_quest_chat.operations.generation_replica_budget PROFILE.json`
checks declared Chat execution, observer, DB, provider and queue allocations at
steady state and at `replicas + surge + draining_replicas`. Draining processes
remain allocated until actual exit; readiness changes do not release budgets.
Other services and administration must be included through reserved DB/provider/
queue values. This is an offline deployment check; it does not infer deployment
manifests or enforce a runtime observer limit.

The profile has `plan` fields `replicas`, `workers_per_replica`, `surge`,
`draining_replicas`, `execution_slots`, `observer_slots`, `db_pool`, `db_overflow`,
`provider_slots`, `queue_bytes`, and `limits` fields `db_connections`,
`provider_slots`, `queue_bytes`, optionally `reserved_db_connections`,
`reserved_provider_slots`, `reserved_queue_bytes`. Resource over-allocation exits
nonzero. Counts refer to one process except replica/worker topology and limits.

Optional `evidence` requires `workers_per_replica`,
`operating_connections_per_replica`, and `worst_to_mean`. The worker topology must
match: multiplying a one-worker capacity result by four does not validate a
four-worker replica. The one-replica-loss necessary condition uses
`floor((replicas - 1) * operating_connections_per_replica / worst_to_mean)` against
optional `target_connections`. These are operator-supplied measurements, not a
live test performed by this command. `capacity_validated` remains false.

C8 still requires measured process/replica RSS, CPU, FD, transport concurrency,
reconnect/drain and provider lifetime. Configured observer slots cannot be used as
C_validated or a 1,000-call release approval. The existing provider quota-group
validator remains necessary for full generation/assessment/repair/clip budgets.

### Startup allocation check

`RQC_GENERATION_FLEET_BUDGET_PATH`를 지정하면 HTTP 서버가 요청을 받기 전에 위 JSON 예산을 검사한다. 파일은 최대 64KiB이며 `RQC_PROCESS_OWNED_GENERATION_ENABLED=true`가 필요하다. 선언된 execution 슬롯·공유 observer payload bytes·DB pool/overflow·provider 슬롯이 현재 프로세스의 실제 설정과 일치해야 한다. replica·worker·surge·draining 총량이 예산을 넘으면 시작에 실패한다. 경로를 지정하지 않는 기존 실행은 그대로 유지한다.

replica 수와 다른 서비스가 예약한 자원은 배포자가 정확히 선언해야 한다. 이 검사는 클러스터의 실제 replica 수를 자동 조회하지 않으며, 선언된 observer 슬롯을 별도의 전역 observer admission 제한으로 만들지 않는다. 대기 프레임 이외의 Python 객체·네트워크 버퍼·전체 대화 문맥 메모리는 RSS 실측으로 검증해야 한다. 검사를 통과해도 `capacity_validated`는 false다.
