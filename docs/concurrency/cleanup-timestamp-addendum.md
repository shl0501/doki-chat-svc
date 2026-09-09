# Cleanup timestamp decomposition: archive-only addendum

This qualifies the [polling hypothesis](cleanup-polling-hypothesis.md). Both
matched workloads still **FAIL** their deadline. Reading the SQL dump as text
provided additional evidence without restoring a database or running services.
[Sanitized evidence and input hashes](cleanup-timestamp-evidence.json) preserve
counts, missingness, distributions and exact raw paths.

## Join and cohort

Join each recorded cleanup `expected_call_id` to API `call_finalization_intent`,
then its `run_id` to `chat_run_finalization`, then the exact
`lifecycle_operation_id` to Chat `lifecycle_commands`. Exclude every call ID that
had a paced end attempt. Collapse repeated cleanup attempts by call ID; the
cohort is not one row per HTTP attempt.

This yields 595 OFF and 596 ON calls with finished cleanup attempts. All have
matching intent/run/operation rows and the four persisted timestamps used below.
The archives contain 998/1,000 non-paced calls respectively, so 403/404 calls are
outside this recorded-cleanup cohort. The counts do not classify those excluded
calls as failed or completed. In-flight attempts absent from the request ledger
remain unobserved.

## Stored timestamp intervals, not transaction commit intervals

| Interval | OFF median / mean / p95 seconds | ON median / mean / p95 seconds |
|---|---:|---:|
| API end-request timestamp → Chat completion timestamp | 0.665 / 0.677 / 1.141 | 0.700 / 0.679 / 1.128 |
| Chat completion timestamp → API lifecycle-application timestamp | 1.959 / 3.186 / 5.424 | 1.282 / 3.191 / 4.484 |
| API lifecycle-application timestamp → API intent-completed timestamp | 0.0088 / 0.0090 / 0.0122 | 0.0080 / 0.0081 / 0.0116 |

The middle interval uses the same disposable PostgreSQL cluster clock across
its two databases. Its maximum is 59.948 seconds OFF and 61.309 seconds ON.
There are no negative intervals in these cohorts. The unchanged approximately
3.19-second mean despite the lower ON median identifies a remaining tail between
Chat's completion record and API's application record. It does **not** identify
whether completion claim scheduling, shared execution, a lease, remote transport,
readiness deferral, or database work caused that tail.

Exact writer semantics in frozen API
`e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2` and Chat
`723d8a8e7f240fea6c3aeaf5f1e37e680b42d8bc`:

- API `app/services/conversation/service.py:564` passes a host
  `datetime.now(timezone.utc)` to end acceptance, and commits afterward.
  `finalization.py:367` persists that value as `end_requested_at`. The first
  interval therefore crosses API-host and PostgreSQL clocks; synchronization
  uncertainty is not independently calibrated.
- Chat `adapters/storage/postgres/lifecycle.py:742` assigns
  `completed_at=clock_timestamp()` during the terminal UPDATE, before commit.
- API `finalization.py:520` refreshes the fenced application's time through
  `database_now`; `finalization.py:42` uses PostgreSQL `clock_timestamp()`.
  `finalization_lifecycle.py:225` stores this as `lifecycle_applied_at`, while
  `:483` commits afterward. `finalization.py:463` stores intent completion.

These values are **precommit samples**, not actual commit timestamps. Their
difference is not a guaranteed upper or lower bound on commit-to-commit latency:
it includes the source transaction's remaining work and excludes the destination
transaction's later work. The fixture row-clock triggers do not instrument
lifecycle/intent commits; they cannot supply the missing commit instants.

## HTTP observation: only an illustrative estimate

There is no recorded first successful end response for 11 OFF and 13 ON cohort
calls, even though their archived intent-completed timestamps exist. A further
30/29 first successes fall outside the observer's measured interval. Only 554
calls per arm remain for an in-window estimate.

Using the median API `observed_at` minus observer request-start monotonic offset
produces intent-completed-to-first-200 estimates of approximately 0.54/0.51-second
medians and 0.99/1.00-second p95. **These are not validated observation latencies.**
The API timestamp is sampled after the observer's request starts; its request
budget is two seconds, and PostgreSQL-to-API wall-clock offset was not separately
calibrated. Observed offset ranges were 1.984 seconds OFF and 0.036 seconds ON.
The saved anchors therefore do not prove a precise half-second observation floor.
Both arms exclude the post-observer cleanup tail from this estimate.

## Implication

The archive strengthens the case for investigating the Chat-completion-to-API-
application stage before changing polling. It weakens any claim that HTTP
observation alone explains the remaining cleanup throughput. Exact commit and
observation timing is still missing. A bounded, per-call timestamp decomposition
of those stages should precede any 250ms polling experiment. No new experiment,
configuration change, implementation, or rollout recommendation is made here.
