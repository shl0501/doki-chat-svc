# Durable feed integration evidence

## First paired HTTP run

2026-09-10, disposable loopback API/Chat/PostgreSQL, synthetic provider, no vendor or voice calls. Chat `87fb9f3b`, API `5602814`, profile normal-10 with process-owned generation, durable run events and session heads enabled. Initial attempt failed and remains FAIL.

All 10 call creates returned 201. All 10 opening streams returned HTTP 200 but no public terminal (`MISSING_TERMINAL`), so the driver stopped before paced message load. HTTP success alone is not counted as opening success. Chat persisted pinned opening terminals; API lacked the initial attempt binding when applying the first-terminal receipt. Independent API investigation found deferred `TURN_NOT_BOUND`; the background feed later recovered 8 of the 10 before shutdown, which does not repair the failed observer contract.

The corrective change must bind the validated first pinned terminal to the existing request and apply the receipt in one transaction, with rollback on unsuccessful application. It must not create another generation or require full canonical history reads.

Private artifacts: `/private/tmp/rqc-concurrency-state-smoke-20260910`. Credentials, payloads and database archives are intentionally not copied here. Owned processes exited, owned container removed, database archive succeeded. A new uniquely named run is required after the fix; this failure must not be overwritten.

This run supplies no capacity, latency, iOS or voice qualification.
