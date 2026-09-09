# API-client backpressure probe (prepared, not executed)

This adds the missing API-to-client hop to the existing Chat no-read proof. It does not replace that proof or qualify throughput. A single synthetic message must become exactly one canonical PostgreSQL turn while its API client remains connected and stops reading (or reads at most 20 bytes/second). A transport pause, high-water crossing, and measured send wait are mandatory; absent actual blocking yields NOT_EXERCISED, never a backpressure pass.

## Optional owned-runtime hook

The fixture runtime owner should opt in on one isolated API HTTP process only:

```python
from scripts.capacity.api_sender_probe import install_api_transport_probe
wrapped, protocol = install_api_transport_probe(app, probe_id=probe_id, token=internal_token)
uvicorn.run(wrapped, http=protocol, loop="asyncio", host="127.0.0.1", port=port)
```

The helper narrows server send buffers to requested 4096 bytes and asyncio high/low water to 16384/4096. These artificial values are reported; this is a fault exercise, not default-network capacity evidence. It counts one selected lifetime request and exposes only fixed metrics at token-protected `/internal/probe-sender`. No product files or shared runtime files change.

Run with `python -m scripts.probe_api_client_backpressure --fixture PRIVATE.json --output NEW.json --mode no-read --duration 30`; repeat with a fresh instrumentation instance and `--mode trickle`. The driver creates no processes and closes only its own client socket. The fixture owner retains process and database cleanup responsibility.

The private JSON contains `synthetic_only: true`, a `target` (process, loopback POST url, headers, JSON body string), `run_id`, `owner_id`, `client_message_id`, exact UTF-8 `user_sha256` and `dialogue_sha256`, `probe_id`, `internal_token`, loopback `chat_url` and `fake_url`, and `synthetic_output: {draft_bytes, provider_seconds}`. The message body uses the existing public `message` and `client_message_id` fields. Provide sufficient synthetic drafts and provider duration to outlive initial accepted inspection and fill the declared buffers. Output parameters are declarations, not measurements. Credentials and identities are never copied into the report. Set `RQC_API_BP_DATABASE_URL` to the fixture's migrated loopback `rqc_test_*` Chat database.

## Oracles and limits

The raw reader consumes exactly through the accepted frame, including past preceding heartbeats, without prefetched draft bytes. Immutable run/owner/client/job/attempt/turn and accepted event ID are independently checked against PostgreSQL. Initial GENERATING_TEXT must become READY, with exactly one terminal and one exact text-hashed canonical turn, committed turn equality, and released lease. Provider started/completed deltas must both equal one and active count return to zero. Chat admission permits, API stream permits/retained bytes, and the instrumented API request must all return to zero before the client socket is closed. The server transport must report both closing and connection_lost before client closure.

Physical transport pause and buffer size must coincide with a send entered on that same request’s paused uvicorn flow and waiting at least 5 ms. Unrelated delayed sends cannot combine with a pause to produce a pass. Chat admission metrics prove permit cleanup, not an unavailable Chat owner-task registry count. No normal-client cohort, RSS bound, API-to-Chat transport fault, proxy hop, vendor transport, or multi-process isolation is claimed. Those remain separate V-BP gates. Full process cleanup remains the owning fixture's oracle. The driver uses bounded fixture/metric bodies, a 1–60 second total async deadline covering startup and observation, one sequential database lookup at a time, 2-second complete-metrics-body and SQL deadlines and a 500-ms database lock timeout. The CLI joins at most one already-running database inspection after timeout: its loopback connect timeout is 2 seconds and its four sequential statements each have a 2-second server timeout (up to 10 additional seconds). No further inspection is submitted after cancellation. Request preparation and report writing are local bounded-file work outside that async deadline.

Fourteen focused tests pass: exact accepted handoff/no prefetch, authentication and one-request instrumentation, and rejection of false-positive block/canonical evidence. No live launch was performed for this extension.

Deadline expiry preserves all completed observations and check results. A completed/cleaned-up attempt with no correlated TCP block is NOT_EXERCISED; missing or unfinished canonical/cleanup evidence remains FAIL. Setup and polling share one absolute deadline.

The owned replica runtime now accepts optional profile `api_sender_probe_id`.
It validates a 1–64 character ASCII alphanumeric identifier before creating
resources, and adds `API_SENDER_PROBE_ID` only to `api-http-0`'s private runtime.
The API wrapper requires explicit HTTP role and passes both the returned H11
protocol and `loop="asyncio"` to Uvicorn. Other HTTP processes and the control
process retain their normal transport. This hook is prepared and unit-tested;
it does not itself run the driver or establish backpressure evidence.

The API wrapper selects the source API's production `auto_protocol()` when
available, including ordinary non-probe runs. Historical sources lacking that
module keep their original Uvicorn default. Protected capacity snapshots expose
`harness_response_abort_capable`; it is true only when the selected protocol
inherits one of the source API's production abort protocols. The probe remains
explicit H11 and must inherit the production H11 class to make that claim.
