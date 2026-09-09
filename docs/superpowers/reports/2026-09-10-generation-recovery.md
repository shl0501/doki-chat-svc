# Exact accepted-attempt recovery

`POST /internal/generations:recover` shares the internal token authentication and
bounded lifecycle call runner. Input is `references` with 1..20 unique ordered
objects containing `ownerId`, `runId`, `jobId`, `attempt`, `clientMessageId`, and
`executionMode` (`inline` or `worker`). Identifier lengths are 1..128 characters;
attempt is a strict positive signed32 integer. Request reading has a 1s deadline
and 16KiB byte cap. The managed database call has a 2.5s await budget, a 2s SQL
statement deadline, and a 500ms database lock deadline.

HTTP 200 returns ordered `results`, each containing the exact `reference`,
`runEvent`, and `errorCode`. Both nullable fields are null only for a known current
nonterminal accepted attempt. A terminal event returns its existing immutable
RunEventV1, including after feed ACK. Historical terminal attempts are independent
of the current attempt's mode/status. Errors are per-item
`GENERATION_NOT_FOUND`, `GENERATION_IDENTITY_CONFLICT`, or
`GENERATION_RECEIPT_UNAVAILABLE`; no fabricated receipt or active result is returned
for missing, ambiguous, conflicting, corrupt, or legacy-unreceipted terminal facts.
Invalid input is 422, bad token 401, request overage 413, and bounded storage failure 503.
Response bytes are capped at 384 KiB. Error rows do not poison valid batch members.

Identity uses the product's immutable run owner and job client-message/run/job
relations. Attempt/mode comes from the immutable accepted event, never the current
job mode for historical terminal recovery. Pinned opening uses its first
`output_ready` event's `source=pinned` and mode without inventing an accepted event.
One SQL statement captures job/accepted/terminal state together. Each indexed
accepted/terminal lateral lookup reads at most two matching identities to detect
ambiguity; only scalar metadata and a size-bounded RunEvent object leave PostgreSQL.
Dialogue, segments, user input, and history are not included in the result.

Migration 0021 adds the partial `(job_id,payload->>'attempt')` terminal-event index.
It has 500ms DDL lock and 10s statement deadlines and fails atomically when blocked.
This is a transactional index build, not a concurrent build: larger installations
must arrange a suitable maintenance/drain window if the bounded build cannot finish.
Existing migrations 0001–0014 are unchanged. Application-level auth middleware route
recognition is integrated separately by the parent task.

Verification: 44 real-PG/HTTP/feed/canonical checks passed on the isolated local
PostgreSQL17 database at port55441, followed by 11 final recovery checks including
an older inline failure recovered after the same job retries in worker mode.
Actual EXPLAIN confirms the terminal-attempt index visits one matching row with
1000 other attempt terminals present. Tests also verify real database lock timeout
and migration lock timeout with the schema revision/index unchanged after failure.
Changed-file Ruff and whitespace checks passed. The existing Starlette TestClient
deprecation warning remains unrelated.
