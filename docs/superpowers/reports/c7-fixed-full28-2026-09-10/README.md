# Fixed C7 full matrix, 10 September 2026

Frozen clean source: `30ccddabaf08f77e12172cd4aab28366e9085254`. Exact commands/config and source state are in compressed matrix.json. Raw cells and server logs are retained losslessly with SHA-256 manifest. Result: **25 OBSERVED, 3 TARGET_NOT_SUSTAINED; capacity remains unqualified**.

One real TCP Chat process, synthetic provider, **in-memory canonical repository** (not PostgreSQL). Targets 25/50/100/200/400/800/1000, idle/heartbeat/stream/mixed, 3-second hold; paced completion 4 per50ms; ramp concurrency4; DB runner16workers/8waiters/.25s. No caps changed. This is a short functional resource matrix, not a production throughput guarantee or controlled numeric comparison with previous runs. Two tiny unit-test invocations occurred during this window; no concurrent heavy fixture was intentionally launched.

Every accepted workload reached READY with one in-memory canonical result. Every cell ended with zero active owners, owner tasks, stream permits, SSEs, retained queue bytes, running/waiting DB calls, and generation leases. The three failures occurred during admission: heartbeat800 at701 (start_generation_attempt), heartbeat1000 at989 (pending_assessment_count), mixed1000 at578 (generation_job_for_message). The minimal harness returned500 because it omits product exception handlers; the actual product maps this bounded pre-submission rejection to429 GENERATION_CAPACITY_EXCEEDED. This status fidelity gap does not invalidate or hide the failed targets. No retry/cap increase was applied to force admission.

Accepted commit/renewal pre-submission contention recovered without the previous false CLIENT_DISCONNECTED terminal. Original failed baseline evidence remains separate. The memory fixture does not establish actual PostgreSQL capacity; earlier targeted product PostgreSQL proofs remain necessary.

| Target | Mode | Result | Sustained | READY | Canonical |
|---:|---|---|---:|---:|---:|
| 25 | heartbeat | OBSERVED | 25 | 25 | 25 |
| 25 | idle | OBSERVED | 25 | 25 | 25 |
| 25 | mixed | OBSERVED | 25 | 25 | 25 |
| 25 | stream | OBSERVED | 25 | 25 | 25 |
| 50 | heartbeat | OBSERVED | 50 | 50 | 50 |
| 50 | idle | OBSERVED | 50 | 50 | 50 |
| 50 | mixed | OBSERVED | 50 | 50 | 50 |
| 50 | stream | OBSERVED | 50 | 50 | 50 |
| 100 | heartbeat | OBSERVED | 100 | 100 | 100 |
| 100 | idle | OBSERVED | 100 | 100 | 100 |
| 100 | mixed | OBSERVED | 100 | 100 | 100 |
| 100 | stream | OBSERVED | 100 | 100 | 100 |
| 200 | heartbeat | OBSERVED | 200 | 200 | 200 |
| 200 | idle | OBSERVED | 200 | 200 | 200 |
| 200 | mixed | OBSERVED | 200 | 200 | 200 |
| 200 | stream | OBSERVED | 200 | 200 | 200 |
| 400 | heartbeat | OBSERVED | 400 | 400 | 400 |
| 400 | idle | OBSERVED | 400 | 400 | 400 |
| 400 | mixed | OBSERVED | 400 | 400 | 400 |
| 400 | stream | OBSERVED | 400 | 400 | 400 |
| 800 | heartbeat | TARGET_NOT_SUSTAINED | 701 | 701 | 701 |
| 800 | idle | OBSERVED | 800 | 800 | 800 |
| 800 | mixed | OBSERVED | 800 | 800 | 800 |
| 800 | stream | OBSERVED | 800 | 800 | 800 |
| 1000 | heartbeat | TARGET_NOT_SUSTAINED | 989 | 989 | 989 |
| 1000 | idle | OBSERVED | 1000 | 1000 | 1000 |
| 1000 | mixed | TARGET_NOT_SUSTAINED | 578 | 578 | 578 |
| 1000 | stream | OBSERVED | 1000 | 1000 | 1000 |
