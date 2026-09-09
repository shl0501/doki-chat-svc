# Bounded V-CAP / V-BP transport probes

These tools add transport evidence, not a release PASS. They do not alter previous
reports or existing driver acceptance gates. Their maximum observer count is 1,000;
that ceiling is a safety bound, not measured capacity. All targets must be disposable
loopback HTTP services and all requests synthetic. They never connect to production.

## Existing application harness

Use the existing `scripts.capacity.runtime`/seed/API/Chat harness to own disposable
PostgreSQL and product processes. These probes **do not launch or seed that fleet**.
Prepare actual SSE requests using its synthetic session/run identities, authentication,
and current endpoint contract. For each observer needing a unique request, supply a
separate target entry. Targets cycle round-robin if there are fewer than observers;
reusing one POST generation identity is an observer test, not distinct generation load.

Private targets input (keep 0600; never commit actual runtime tokens or body data):

```json
{
  "synthetic_only": true,
  "targets": [
    {
      "process": "api0",
      "url": "http://127.0.0.1:YOUR_OWNED_PORT/ACTUAL_SSE_ROUTE",
      "method": "POST",
      "headers": {"Authorization": "Bearer SYNTHETIC_FIXTURE_TOKEN", "Content-Type": "application/json"},
      "body": "{\"synthetic\":\"replace with current request contract\"}"
    }
  ]
}
```

No URL, headers, request/response payload, or raw exception text is copied to reports.
Reports use exclusive 0600 creation; an existing report, including a FAIL, is never
replaced. Process labels must be anonymous. Direct target attribution is declared,
not inferred from load-balanced URLs. Requests use a fresh HTTP/1.1 connection;
upstream product HTTP pools/HTTP2 behavior is not measured by this client.

```sh
uv run python -m scripts.capacity.connection_capacity --targets /private/tmp/targets.json --observers 25 --workers 1 --replicas 1 --profile idle --resource-mode fixed --fault none --duration 30 --manifest /private/tmp/cap-25-new.json
uv run python -m scripts.capacity.backpressure --targets /private/tmp/targets.json --observers 100 --hop api-client --slow-percent 10 --mode no-read --duration 30 --seed 1 --manifest /private/tmp/bp-new.json
```

Run 25/50/100/200/400/800/1000 separately, stopping when the declared environment
budget or acceptance gate fails. `--profile` describes the workload the operator
prepared; it does not transform product requests into an idle/heartbeat generator.
Workers, replicas and fixed/provisioned are declared experimental dimensions, not
fleet launch commands. Their verification flags remain false.

V-CAP verifies status 200, SSE Content-Type, and a first SSE frame/comment before
counting a connection. It records peak and minimum occupancy during a common hold
window, after all bounded opening attempts complete. Premature EOF fails sustained
capacity even if a finite generation completed successfully: choose a genuinely
long-lived SSE route/workload to measure connection capacity. First-frame latency is
wire latency, **not** server-added latency. Logical call count remains null.

`reconnect-burst` closes the first cohort and repeats exactly the same target inputs
in a second phase. Its status is transport reconnection only; canonical identity and
no-duplicate execution require server/DB joins. `replica-loss` and `drain` are recorded
NOT_EXERCISED; this tool does not kill arbitrary product processes. Preparing,
binding, end-observer, generation, pool, CPU/RSS/FD/queue/lag values remain null until
actual process telemetry is collected. Consequently C_validated/C_operating remain
null, even when all requested sockets stay open.

V-BP starts owned independent relay subprocesses (maximum 16 target relays). Each
relay uses a 16KiB upstream read limit, 16KiB copy chunk and 16KiB downstream write
high-water. OS send/receive buffers are requested at 4KiB; effective kernel buffers
are platform-dependent. It records real downstream `drain()` wait and user-space
write-buffer high-water; a drain pending at 50ms is blocking evidence. This proves
blocking at **relay → probe client**, not at the Chat generator. The relay itself can
propagate backpressure to its upstream; proving when that reaches the application
requires its independent sender telemetry. `--hop` declares where the relay is
inserted; it cannot verify the endpoint is API versus Chat.

No-read stops after the first SSE frame; trickle receives 1 byte per 50ms; disconnect
closes after the first frame. Actual normal/slow cohort sizes and counts are separate.
Small percentages round down, visibly: 1% of 10 observers produces zero slow sockets.
Wire bytes include headers/framing. 100% slow has no normal latency cohort. These
probes do not calculate the 250ms/10%/95% product isolation gates from wire timing.
`blocked-send` explicitly reports ASGI_BOUNDARY_NOT_IMPLEMENTED / NOT_EXERCISED;
mock ASGI blocking must remain a separate product boundary test.

## Reproducible controlled wire smoke

```sh
uv run python -m scripts.capacity.transport_fixture
```

This starts an owned synthetic SSE server on an OS-assigned port and prints that
port as JSON. Supply a GET target at `/idle`, `/heartbeat`, `/stream` or `/flood`.
The flood path emits at most 64MiB per connection. It is deliberately oversized,
controlled synthetic wire output, **not product-sized output and not a model or
canonical execution fixture**. Terminate only this child after the probe. Tests
exercise this fixture through a real independent TCP relay and clean up children.

Remaining V-CAP/V-BP work: actual product-sized and oversized output comparisons;
canonical completion/lease/queue/registry/ACK evidence; phase cap rejection and
per-PID resource sampling; isolated worker/replica/fault budgets; same-key server
joins; normal versus slow 0/1/10/50% repeated performance comparisons; accepted
handoff, mid-draft/long-lease blocking, delayed API DB, and ASGI boundary injection.
A socket report cannot satisfy any of these missing gates.
