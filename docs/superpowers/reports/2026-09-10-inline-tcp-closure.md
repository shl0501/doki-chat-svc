# Explicit server transport closure after observer detach

The additional probe oracle observes both `transport.is_closing()` and the server
protocol's `connection_lost` callback for `/stream/slow`. It also requires the slow
subscription to have detached before closure. This distinguishes a close request
from actual transport termination. The raw no-read client neither receives bytes
nor closes its socket before all checks complete. Only the probe is changed;
`InlineStreamingResponse` and uvicorn logging are unchanged.

Both the 14 MB in-memory run and an independent PostgreSQL run passed. The PG
normal request completed in 58.9 ms while the slow generation was still owned;
the slow generation renewed its lease 113 times. The server confirmed actual
transport loss while the no-read client socket remained open. Both canonical
jobs were READY once, each had one dialogue and no generation lease, and pending
assessment credits remained correctly owned by ASSESSMENT. All owner tasks,
capacity and queued-byte counters returned to zero. Existing canonical, provider
close-before-commit, backpressure and lease oracles remain mandatory.

The PG run used the separately created and migrated `rqc_test_tcp_closure_20260910`
database on owned loopback port 55441. Product revision was `cccb79eb`; the exact
probe script hash is recorded in `tcp-closure-2026-09-10/provenance.json` because
the instrumentation was uncommitted during execution. Raw JSON and server logs
are preserved there. The existing incomplete-ASGI diagnostic remains visible:
it describes bounded abandonment of an incomplete SSE response, followed by
actual server transport closure, rather than successful HTTP completion.

This two-request synthetic loopback experiment does not establish fleet
throughput, real provider behavior, API-to-Chat hop isolation, or replica fault
recovery. It closes only the previously inferred server-transport closure oracle.
