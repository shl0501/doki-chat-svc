# Owned terminal commit admission under burst pressure

The original synchronized 25-stream fixture retained all 25 SSE/owner slots but
finished with 24 READY and one FAILED `CLIENT_DISCONNECTED`. The rejecting
operation was `commit_generation_text`, before submission to the executor, with
16 running calls and 8 waiters. This was not a client disconnect or evidence of a
24-SSE capacity limit. Original failing probe artifacts remain unchanged. The
separate paced heartbeat-400 fixture also found pre-submission renewal rejection;
its failures remain evidence rather than being relabeled as successful capacity.

## Change

`BoundedCallCapacityExceeded` is now an application-visible pre-submission
admission error, re-exported under its existing adapter import. Each already
counted process-owned execution retains its existing one commit task and immutable
payload/attempt while retrying only this exception. Scheduling uses 10–50ms
backoff and a default 5-second window; the existing runner's current bounded
admission attempt may finish beyond that scheduling window. No executor workers,
permit totals or unbounded queue are added. Once a DB operation is submitted, its
write errors are never retried by this mechanism: ambiguous writes still join the
owned task and reconcile the exact terminal as before.

After provider SDK close is confirmed, the provider timeout stops governing the
owned terminal commit; commit admission has its separate finite scheduling
window. The original independent renewal task remains active during that wait.
Renewal also retries only pre-submission rejection, with a scheduling budget of
`min(1 second, lease_seconds / 3)` and the same bounded runner. The exact database
attempt/lease fence remains authoritative; exhaustion retains the existing
`GENERATION_LEASE_RENEWAL_FAILED` outcome rather than assuming lease ownership.

Commit admission exhaustion produces retryable
`GENERATION_STORAGE_CAPACITY_EXCEEDED`. Unexpected owned execution errors default
to `GENERATION_EXECUTION_FAILED`, never an invented client disconnect. Legacy
request-owned mode retains its prior no-retry/cleanup behavior, including opening
failure classification. Cleanup still confirms canonical outcome before releasing
capacity. Provider output is not regenerated to handle transient queue pressure.

## Evidence and limits

Two new preservation regressions failed before the fix (both normal and generated
opening returned FAILED). Eight focused tests now cover those paths, real executor
saturation with one worker and zero waiters, finite commit exhaustion, no retry of
unknown write errors, legacy behavior, provider-deadline separation, renewal
pressure recovery and renewal exhaustion. The broader non-PG command passed 52
tests before the last renewal-exhaustion case was added; the final focused command
passed all 8 tests. Existing process-owned/lease reconciliation/connection-loss
PostgreSQL suites passed 18 tests against owned loopback port 55441 in 12.80s.
These PG tests may overlap the separate capacity matrix and are functional
regression evidence, not isolated performance measurements.

The synchronized 25-stream and heartbeat-400 product TCP reruns are pending the
matrix's quiet window and a frozen integration commit. This report does not claim
they pass, 1,000-call qualification, or any increased capacity threshold. A
sustained backend outage can still exhaust the finite admission/lease budgets;
that must remain a truthful failure with retained exact ownership until cleanup.
