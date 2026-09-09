# Durable feed integration evidence

## First paired HTTP run

2026-09-10, disposable loopback API/Chat/PostgreSQL, synthetic provider, no vendor or voice calls. Chat `87fb9f3b`, API `5602814`, profile normal-10 with process-owned generation, durable run events and session heads enabled. Initial attempt failed and remains FAIL.

All 10 call creates returned 201. All 10 opening streams returned HTTP 200 but no public terminal (`MISSING_TERMINAL`), so the driver stopped before paced message load. HTTP success alone is not counted as opening success. Chat persisted pinned opening terminals; API lacked the initial attempt binding when applying the first-terminal receipt. Independent API investigation found deferred `TURN_NOT_BOUND`; the background feed later recovered 8 of the 10 before shutdown, which does not repair the failed observer contract.

The corrective change must bind the validated first pinned terminal to the existing request and apply the receipt in one transaction, with rollback on unsuccessful application. It must not create another generation or require full canonical history reads.

Private artifacts: `/private/tmp/rqc-concurrency-state-smoke-20260910`. Credentials, payloads and database archives are intentionally not copied here. Owned processes exited, owned container removed, database archive succeeded. A new uniquely named run is required after the fix; this failure must not be overwritten.

This run supplies no capacity, latency, iOS or voice qualification.

## Second paired HTTP run

API `cbdfa71` fixes first pinned terminal binding. The next run at `/private/tmp/rqc-concurrency-state-smoke-02-20260910` completed all 10 openings, 12 messages, 10 ends and history reads, with zero scheduled-start misses and zero request failures. Canonical audit passed; functional gate passed. All owned processes and disposable database resources were cleaned up.

The overall result remains FAIL: correlated server-added p95 was **351.601ms**, above the unchanged 250ms gate. Projection p95 was80.652ms and history p95 was58.300ms; downstream gate passed. Other local tests and an iOS compile ran on the same host, so this run cannot isolate the cause of the latency change. It is retained rather than relabeled as a performance PASS. Later comparisons must freeze both source trees and avoid unrelated host load.
