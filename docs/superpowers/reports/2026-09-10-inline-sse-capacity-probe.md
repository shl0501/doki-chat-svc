# Single-process actual TCP SSE matrix harness

This is a short synthetic observation harness, not validated production capacity.
No operating limit, utilization percentage, or 70% capacity recommendation is
derived from its results. The default three-second window is a smoke check only.

`scripts/probe_inline_sse_capacity.py` starts a separate uvicorn Chat process for
each cell, using the product InlineGenerationService(process_owned=True), execution
owner, and InlineStreamingResponse. Its narrow test routes use an in-memory
repository and synthetic provider. It is not the full authenticated public API,
a PostgreSQL capacity benchmark, or a real vendor/model test. The load generator
is a separate process and is not included in the Chat CPU/RSS/FD metrics.

The concrete fixture `scripts/capacity/inline-single-process-matrix.json` contains
25/50/100/200/400/800/1000 actual concurrent SSE targets in four modes: idle,
heartbeat, stream, and mixed. Every SSE has its own distinct accepted generation;
shared-job subscribers are not counted as additional generations. The owner and
capacity limit is target+1, with one explicitly reserved normal-request probe slot.
The process uses default uvicorn transport buffers, unlike the separate no-read
backpressure test. Product configuration defaults remain unchanged.

Idle providers await release with a 30-second heartbeat interval; heartbeat mode
emits keepalives at 0.5 seconds; stream mode produces 256-byte drafts at 5 Hz; mixed
mode splits providers between idle and stream with 0.5-second keepalives. All
providers commit a small final dialogue after the observation window. The probe
checks final READY count, one canonical dialogue per workload run, and owner/task/
capacity/queue release. It also sends and times a normal request while the cohort
remains active.

The report records client accepted/open counts, server live SSE counts, generation
owner counts, and exact client acceptance/close times to verify the continuous
cohort. Owner/SSE/queue peaks are observed at their lifecycle transitions; CPU and
FD figures are sampled, and RSS is the operating system's process peak. Resource
thresholds are 1 GiB server RSS, 4096 server FDs, or three consecutive samples above
95% of one CPU core. A threshold stops escalation, releases/drains the current
synthetic cell, and leaves remaining cells unexecuted. These are harness stop
thresholds, not enforced production limits. Each child has a bounded shutdown.

Successful cells say OBSERVED and validated_capacity=false, never product PASS.
The unit cases reject peak-only attainment, shared-owner inflation, resource
stops, missing canonical writes, and retained ownership. Four unit tests pass.
An actual two-SSE smoke passed all four modes before the final instrumentation
refinement; the final stream smoke sustained two accepted SSEs and two generation
owners for 3.02 seconds, observed three owners including the normal probe, used
about 102 MB peak RSS/12 sampled FDs, and timed the normal request at 15.0 ms.
The final raw smoke is `sse-capacity-2026-09-10/smoke-stream-2.json`.

The initial smoke was followed by the coordinated 25-connection gate and matrix
reported below. `--repo-root` selects a separately frozen product checkout;
above-25 targets require explicit `--allow-load`. Reproductions must use a new
output directory and preserve the selected completion mode and resource limits.

Review tightening: clients now use HTTP decoding followed by SSE field parsing and
JSON validation. Each client must receive its own run/job/attempt terminal after
accepted, with increasing durable IDs and ordered draft sequence. Existing output
directories are refused, and all client tasks (including the normal probe) are
cancelled on exceptions. The synthetic repository runner is explicitly bounded at
16 workers, 8 waiters, and 250ms queue wait. Admission ramps four connections at a
time; ramp duration is separate from the sustained measurement window. Samples
include repository-call running/waiting counts. These are in-memory observations,
not PostgreSQL capacity measurements. The earlier smoke predates these checks;
new decoded smoke is retained separately. The completed matrix below uses these checks.


## Completed single-process matrix

Frozen source `9d6835a1` was clean before measurement. All 28 paced-completion
cells ran: 22 OBSERVED and 6 failed. Each hold was approximately 3 seconds; the
initial paced 25-idle gate held for 10 seconds. No validated capacity or operating
percentage follows from this short synthetic in-memory fixture. Owner cap was
target+1, including the normal probe; this differs from production generation
limits. One distinct generation owned each SSE connection.

Admission ramped four at a time. Paced completion released four finalizations per
50ms with the same 16-worker/8-waiter/250ms repository runner. The separate
synchronized 25-finalization burst failed reproducibly: `commit_generation_text`
was rejected with 16 running and 8 waiting, and cleanup wrote a same-attempt
FAILED terminal labelled CLIENT_DISCONNECTED, retryable, without a lease. This
was a configured terminal queue limit, not proof of an SSE connection limit.

Heartbeat/mixed failures at larger targets included lease-renewal queue rejection;
400-heartbeat sustained 400 during the hold but only 392 reached READY. Larger
failed ramps stopped adding clients, so their actual minima must not be replaced
with their requested targets. Product fixes are tracked separately.

All 28 cells ended with owner/task/capacity/queued-byte counts zero. No declared
resource guard fired. Peak sampled server CPU was 73.9% of one core, peak server
RSS 177.1 MB, and peak sampled server FD count 1009. Normal probe latency ranged
15.2–18.7ms. These figures exclude the client driver and PostgreSQL. Each raw
report includes ramp duration, hold duration, per-client JSON identity/terminal
validation, queue samples, final canonical jobs and rejection operations.

| Target | Mode | Result | Sustained SSE minimum | READY | CPU peak, one core | RSS MB | Normal ms |
|---:|---|---|---:|---:|---:|---:|---:|
| 25 | idle | OBSERVED | 25 | 25 | 11.7% | 101.5 | 16.9 |
| 25 | heartbeat | OBSERVED | 25 | 25 | 12.6% | 101.4 | 16.7 |
| 25 | stream | OBSERVED | 25 | 25 | 12.9% | 101.4 | 16.5 |
| 25 | mixed | OBSERVED | 25 | 25 | 12.9% | 101.4 | 18.0 |
| 50 | idle | OBSERVED | 50 | 50 | 12.3% | 101.7 | 15.2 |
| 50 | heartbeat | OBSERVED | 50 | 50 | 13.3% | 101.6 | 16.8 |
| 50 | stream | OBSERVED | 50 | 50 | 12.4% | 101.9 | 15.9 |
| 50 | mixed | OBSERVED | 50 | 50 | 15.2% | 101.6 | 16.4 |
| 100 | idle | OBSERVED | 100 | 100 | 12.5% | 103.0 | 16.5 |
| 100 | heartbeat | OBSERVED | 100 | 100 | 11.5% | 103.0 | 16.9 |
| 100 | stream | OBSERVED | 100 | 100 | 14.7% | 103.4 | 16.6 |
| 100 | mixed | OBSERVED | 100 | 100 | 13.8% | 102.8 | 16.0 |
| 200 | idle | OBSERVED | 200 | 200 | 11.9% | 107.5 | 16.3 |
| 200 | heartbeat | OBSERVED | 200 | 200 | 15.1% | 108.2 | 16.8 |
| 200 | stream | OBSERVED | 200 | 200 | 20.4% | 109.6 | 16.3 |
| 200 | mixed | OBSERVED | 200 | 200 | 17.6% | 108.6 | 15.9 |
| 400 | idle | OBSERVED | 400 | 400 | 12.7% | 121.4 | 16.4 |
| 400 | heartbeat | CLIENT_FAILURE | 400 | 392 | 20.6% | 121.7 | 17.9 |
| 400 | stream | OBSERVED | 400 | 400 | 31.3% | 125.6 | 15.9 |
| 400 | mixed | TARGET_NOT_SUSTAINED | 385 | 383 | 42.0% | 123.6 | 15.7 |
| 800 | idle | OBSERVED | 800 | 800 | 15.6% | 148.4 | 18.1 |
| 800 | heartbeat | TARGET_NOT_SUSTAINED | 460 | 460 | 21.2% | 134.7 | 15.7 |
| 800 | stream | OBSERVED | 800 | 800 | 55.3% | 158.9 | 16.5 |
| 800 | mixed | TARGET_NOT_SUSTAINED | 469 | 458 | 34.2% | 136.0 | 15.6 |
| 1000 | idle | OBSERVED | 1000 | 1000 | 14.6% | 162.5 | 16.9 |
| 1000 | heartbeat | TARGET_NOT_SUSTAINED | 760 | 652 | 49.8% | 161.5 | 18.6 |
| 1000 | stream | OBSERVED | 1000 | 1000 | 73.9% | 177.1 | 16.1 |
| 1000 | mixed | TARGET_NOT_SUSTAINED | 692 | 465 | 49.1% | 165.7 | 18.7 |

Full matrix and per-cell JSON are retained losslessly as `.json.gz` in `sse-capacity-2026-09-10/paced-matrix/`; synchronized failures remain in the separate gate directories.

A separate 18-test PostgreSQL regression ran for12.80seconds during part of this matrix. Affected wall-clock latency observations are not fully isolated; functional connection, exact terminal and ownership assertions remain separately inspectable. No improvement percentage is inferred.
