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

Heavy measurements remain paused until the parent signals a quiet window. The
next step is a 25-connection ten-second cell, followed by the matrix only if stable:

```sh
python scripts/probe_inline_sse_capacity.py --targets 25 --modes idle \
  --hold-seconds 10 --output /tmp/sse-25-10s
python scripts/probe_inline_sse_capacity.py --allow-load --hold-seconds 10 \
  --output /tmp/sse-matrix
```

`--repo-root` points at a separately integrated checkout. Above-25 targets require
explicit `--allow-load` after coordination. No 25–1000 result is claimed yet.

Review tightening: clients now use HTTP decoding followed by SSE field parsing and
JSON validation. Each client must receive its own run/job/attempt terminal after
accepted, with increasing durable IDs and ordered draft sequence. Existing output
directories are refused, and all client tasks (including the normal probe) are
cancelled on exceptions. The synthetic repository runner is explicitly bounded at
16 workers, 8 waiters, and 250ms queue wait. Admission ramps four connections at a
time; ramp duration is separate from the sustained measurement window. Samples
include repository-call running/waiting counts. These are in-memory observations,
not PostgreSQL capacity measurements. The earlier smoke predates these checks;
new decoded smoke is retained separately. Heavy matrix remains pending coordination.
