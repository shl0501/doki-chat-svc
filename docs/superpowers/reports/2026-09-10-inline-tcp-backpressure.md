# Actual TCP no-read inline generation probe

`scripts/probe_inline_tcp_backpressure.py` launches a separate uvicorn process and
uses the product `InlineGenerationService(process_owned=True)`, execution owner,
and `InlineStreamingResponse`. A raw TCP client sends its request and never calls
`recv`, including for response headers. A second normal client consumes its full
SSE response. The provider is synthetic; the first evidence uses an explicitly
in-memory repository and does not establish PostgreSQL durability or fleet p95.

The harness uses a 4 KiB requested client receive buffer, an 8 KiB requested server
send buffer, and a 16 KiB asyncio transport high-water mark to force pressure in a
small local test. It observes uvicorn's real `pause_writing`, transport buffer size,
and ASGI send wait/cancellation; no send operation is replaced with a fake blocker.

The 14 MB synthetic draft run passed. Transport paused at 21,558 buffered bytes;
a send waited 22.4 ms before the observer detached at its byte limit. The normal
stream completed in 23.3 ms, with the slow run still `GENERATING_TEXT`, one active
owner, and no slow canonical dialogue yet. The slow provider subsequently closed,
committed one dialogue, and produced one `output_ready` event. It renewed its
one-second lease 109 times. Both provider streams closed before their commits,
and owner count, retained tasks, capacity count, and queued bytes all returned to
zero while the no-read client socket remained open.

The 14 KB control reported `NOT_EXERCISED`: zero write pauses and no blocked send.
The script returns nonzero for this outcome, even though both requests complete.
This prevents a small SSE response from falsely passing as backpressure evidence.

Artifacts are `tcp-backpressure-2026-09-10/memory-no-read.json` and
`tcp-backpressure-2026-09-10/memory-small-control.json`. Reproduce against the source
revision listed in each artifact with:

```sh
python scripts/probe_inline_tcp_backpressure.py --output /tmp/no-read.json
python scripts/probe_inline_tcp_backpressure.py --chunks 2 --output /tmp/small-control.json
```

`--repo-root` allows the harness to load a separately integrated checkout. The
harness preserves default observer capacities; only its synthetic transport
settings and provider volume intentionally create pressure.

## PostgreSQL persistence verification

The same harness now supports `--database-url` for an already-migrated disposable
loopback database whose name begins `rqc_test_`. It creates unique synthetic run
and owner IDs, uses the real PostgreSQL repository, and publishes test content.
It never deletes existing runs or resets the database. The observer and provider
path is otherwise the same as the in-memory probe.

The PostgreSQL 17.6 run used the separate database
`rqc_test_tcp_no_read_20260910` on port 55444. The final 14 MB probe passed against
revision `73e4cb148e94f51c31fa865c810198ec62146e49`: transport high-water reached
21,558 bytes, the blocked send lasted 32.2 ms, and the normal request completed in
60.1 ms while the slow producer remained active and uncommitted. The slow attempt
renewed its one-second lease 121 times. Both synthetic provider streams closed
before their canonical commits; all local ownership counters returned to zero.

An independent connection in the parent harness process read each generation job
and canonical dialogue table after completion. Both jobs were READY at attempt 1,
with `committed_turn_no=1`, one NORMAL dialogue, and a null generation lease. Their
assessment credits had transferred to ASSESSMENT, correctly retained for the
accepted pending assessment rather than released as generation failure. This
extends the evidence to actual PostgreSQL persistence and lease state; it remains
a two-request synthetic probe rather than a fleet throughput, real provider SDK,
or process-crash recovery claim.

The captured server log contains `ASGI callable returned without completing
response` when the product response stops the detached blocked observer. Uvicorn
closes that transport; this did not prevent canonical commit or owner cleanup.
This observable protocol diagnostic is retained in `postgres-server.txt` for root
review and is not hidden by the probe's success result.

Artifacts: `tcp-backpressure-2026-09-10/postgres-no-read.json` and
`tcp-backpressure-2026-09-10/postgres-server.txt`. Supply a local disposable URL to
reproduce:

```sh
python scripts/probe_inline_tcp_backpressure.py \
  --database-url "$RQC_TCP_PROBE_DATABASE_URL" --output /tmp/pg-no-read.json
```

Ruff and `git diff --check` pass. The final small-payload in-memory regression
again reports NOT_EXERCISED with zero transport write pauses.
