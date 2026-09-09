# Actual API process fault observations

The fixed-budget 8-call fixture passed HTTP process kill recovery with 1, 2,
and 4 HTTP processes. Corrected graceful drain passed with 2 HTTP processes:
the original process completed its real application lifespan, exited through
Uvicorn's SIGTERM re-raise (-15), and required no forced kill. Exact original
turn/run/job/attempt identity and canonical/history audits passed.

The 2-HTTP control-claim kill case **failed** and remains failure evidence.
The exact source claim was killed before API turn materialization. After its
natural 120-second lease expired, the replacement control process applied and
ACKed the same receipt. Original-turn GET reconnect then returned 409
`CALL_FINALIZATION_IN_PROGRESS`: the fixture had already requested end while
control was unavailable. The API replay context currently invokes new-call
admission and rejects this pending-end state. Receipt recovery succeeded, but
this does not satisfy the complete reconnect contract.

All five recorded runs archived their databases and removed every owned
process/container. The earlier raw drain PASS is excluded as a harness false
positive; its original artifact and separate rejecting adjudication remain.
The adjacent JSON records exact artifact paths, source revisions, signal
proof, audit booleans, and cleanup results without user payloads or credentials.

Only one target message was in flight at the fault boundary. The other seven
messages run after recovery. These are functional recovery observations, not
residual availability, N-1 capacity, or a completed fault matrix. One- and
four-HTTP drain/control-claim cases remain untested.
