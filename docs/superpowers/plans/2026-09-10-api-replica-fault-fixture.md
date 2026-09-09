# Owned API HTTP replica and control fault fixture

Status: concrete implementation proposal, not executed or capacity-qualified.
Prerequisite: stable API A4/A5/A6 commit and its accepted fleet manifest contract.
No remote services, existing stacks, arbitrary PID termination or vendor calls.

## Existing pieces and required changes

Reuse `scripts/capacity/runtime.py` ownership, isolated PG creation/migrations,
synthetic seed, content publication, process inventory and finite cleanup. It
currently hard-codes one `api` process and one `API_URL`; worker fallback dispatch
would incorrectly launch `chat_worker` for an `api-http-0` name. Replace this with
an explicit allowlisted process descriptor containing role, source, module, runtime
path, port and generation number. Never infer a module from an unknown label.

Extend `api_server.py`'s capacity-setting allowlist for the finalized process role,
DB pool and fleet manifest settings. It currently rejects API_PROCESS_ROLE. Write
one private runtime JSON per API process; share the same DB, Chat URL, credentials
and seeded business identities but use unique loopback ports. The current wrapper
adds synthetic fixture routes; install these only on HTTP roles and keep control
health-only, matching product startup. Start one uvicorn process per descriptor.

Start 1, 2 and 4 HTTP processes plus exactly one control process. Keep Chat,
assessment worker and synthetic provider process counts/slots fixed. Use actual
HTTP roles, never combined. Give the driver a deterministic endpoint list rather
than a single API_URL. Initial calls distribute round-robin; a fault retry moves
to a surviving endpoint with exactly the original member/call/clientMessageId,
body and last durable event cursor. Direct routing provides verified attribution;
this is not a load-balancer fairness test.

A6 validates the same declared fleet before launch and against each process's
actual settings. Divide fixed HTTP request, SSE socket, relay byte and DB budgets
across 1/2/4 replicas; choose totals divisible by four. Maintain control execution
and completion/ACK reservation totals. Record process baseline overhead separately.
If current minimum pools prevent equal division, change the fixture or reject the
fixed-budget comparison; do not label a larger pool fleet as equal resources.
Include one replacement/draining process in peak/surge accounting before allowing
overlap. No unbudgeted overlapping replacement is allowed.

## Bounded stages

1. Per topology, run 8 distinct synthetic calls and verify all HTTP listeners,
   zero HTTP durable pollers, one control's configured consumers and identical
   canonical results/history/end semantics. Sample every owned PID's RSS, CPU,
   open FDs, task/queue/observer counts, DB/HTTP pool and event-loop lag. Existing
   telemetry supplies timing pieces; add missing role/consumer/queue measurements
   explicitly instead of filling unknown values with zero.
2. Run three separately named fault cases with 8 calls each and a 90-second case
   deadline: kill one HTTP process after its accepted frame; SIGTERM one HTTP
   process mid-draft with a finite drain window; kill the control process after a
   claimed receipt is visible but before ACK, then start its budgeted replacement.
   For the claim crash, use a harness-only deterministic barrier around the exact
   apply/ACK boundary. Report NOT_EXERCISED if the barrier was not reached.
3. Only signal a Popen instance from this run's inventory, after matching its
   recorded generation. SIGTERM gets 10 seconds before SIGKILL; no name/port based
   kill and no process outside the inventory. HTTP loss must not stop Chat's
   process-owned generation. Control loss must preserve exact receipt identity
   through lease expiry/redelivery and idempotent reapplication.
4. Retry/reconnect through the surviving HTTP list, or restart the same endpoint
   for the 1-HTTP topology. While control is down, HTTP create/end observations
   must stay bounded and return their documented pending/deadline response, never
   fabricated completion. Restore control within the case deadline and verify
   accepted work finishes. Separate all first failures from recovery attempts.
5. Stop after any semantic/resource failure. Preserve each report exclusively;
   collect owned process cleanup, DB archive and all failed checks. Only after
   these 9 topology/fault cases pass consider 25/50/100 concurrent actual SSE
   stages with fixed budgets. Do not jump to 1,000 or infer that capacity from
   successful fault recovery.

## Mandatory joins and report fields

For each original operation join API member/call/turn to Chat run/job/attempt,
immutable accepted and terminal event, receipt version/digest, canonical dialogue,
API applied marker/history cursor, lifecycle completion and exact ACK. Require one
canonical committed dialogue, no duplicate client operation, complete history,
unchanged source identity, no end 200 before committed content and completion,
no stranded generation lease, and eventual ACK after control restoration. FAILED
with committed content must retain history and forbid a consumed-turn retry.

Capture pre-fault barrier time, affected PID/generation, signal, exit time,
replacement readiness, every wire attempt and outcome, canonical result, control
lag/ACK age, and post-idle resource baseline. Keep payloads/tokens private; committed
reports contain anonymous labels, counts, durations, hashes and booleans. Use
existing `faults.py` identity checks and `final_history.py` assertions where valid,
but adapt old retry-attempt expectations to process-owned generation (disconnect
alone does not create a new attempt). `connection_capacity` replica flags are
currently declarations only and cannot replace this actual process inventory.

The first implementation should expose one CLI with `--http-replicas 1|2|4`,
`--fault http-kill|http-drain|control-claim-kill`, an exclusive output directory and
an explicit fixed-budget manifest. Wall time is bounded to readiness 45 seconds,
case 90 seconds and cleanup 30 seconds plus owned kill joins. Three repeats per
case are a later stability gate, not evidence already obtained by this plan.
