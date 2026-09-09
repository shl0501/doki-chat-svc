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
