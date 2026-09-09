# C6 durable generation receipts: local implementation evidence

This increment implements the generation-terminal feed, its admission-time delivery reservation,
and the internal HTTP router. Admission remains off by default (`RQC_RUN_EVENTS_ENABLED=false`).
The parent integration owns router registration, managed executor lifecycle, configuration and
public capacity-error mapping.

## Implemented behavior

- Every enabled generation attempt reserves one of 10,000 delivery slots before its admission
  transaction commits. Replay does not charge twice. Rejection rolls back jobs and accepted events.
- READY and FAILED terminal facts commit with canonical generation events. Pinned opening replies
  also produce a receipt without inventing an accepted event. Existing reserved attempts still
  produce terminal facts when a later process has admission disabled.
- The immutable `RunEventV1` JSON is copied into terminal `payload.runEvent`; serialization does not
  perform another database read. Receipt owner, version and timestamp come from canonical rows.
- Claim is bounded to 20 facts, each at most 16 KiB, and a 384 KiB response budget; lease duration
  is 120 seconds. Eligibility and lease checks use PostgreSQL time. ACK requires event ID, token,
  schema version and digest, and deletes active payload/reservation atomically with a compact
  exact-token tombstone. Release retains data and delays eligibility 1–60 seconds.
- Two claimers cannot lease the same fact. A later committed lower ID is still selected. There
  is no consumption high-water mark. HTTP authentication, strict request shape, 4 KiB body and
  finite request/executor waits bound the internal boundary.
- RUN_STATE store primitives preserve an already claimed fact even after release and coalesce
  only an unseen successor. At most one state fact per run is claimable until ACK; at most two
  active state facts exist. ACKed replay does not leak capacity.

## Explicit remaining gates

This is not the complete C5 conversion: legacy assessment/lifecycle COUNT and trigger paths,
member/global policy migration, policy backfill/drain and large historical active-set EXPLAIN
remain separate work. Delivery reservations currently use the new transactional counter adapter.

RUN_STATE production is not enabled or wired to the projector. It requires state-version changes
and future-state reservation at admission across producer paths. The store primitive alone does
not satisfy that gate. FAILED receipts with committed dialogue require an extension of the
bounded canonical read and API hydration; the existing reader only permits READY. These are
being implemented as subsequent increments, not silently acknowledged as complete.

No flag was enabled globally. No production database, pre-existing local stack, remote push,
CI, deployment or Terraform was touched. PostgreSQL tests used an owned container bound to
127.0.0.1:55441 and exact disposable `rqc_test_feed*` identities. Initial red tests failed because
features were missing; subsequent tests exposed and fixed reservation cleanup and released-state
immutability bugs. Fresh migration 0001–0015 was exercised on `rqc_test_feedv2`.

Final validation for this increment: 175 tests passed across domain, feed PostgreSQL/HTTP,
lifecycle PostgreSQL, canonical batch HTTP, opening and exact-attempt suites. One pre-existing
Starlette/httpx deprecation warning remains. Targeted Ruff and `git diff --check` passed.

## Increment: failed output with already committed dialogue

The bounded canonical batch now accepts exact FAILED terminals when the current attempt has a
committed turn. Point and batch serialization retain the failure outcome and original timestamp,
and expose `terminal.data.committedTurnNo` plus the original committed `segments`. The receipt
and durable terminal payload are not rewritten. READY output retains its existing representation.

The two-phase PostgreSQL read includes committed segment byte size in its metadata guard before
loading dialogue, retaining the 48 KiB per-result and 20-result bounds. Wrong owner, job, attempt
or terminal references still fail closed; a failed attempt with no committed turn is not history.
A real PostgreSQL test proves retrying the committed failed turn raises `TurnSuperseded` and does
not increment its attempt, preserving the canonical history reference. API still must prevent a
local retry from overwriting its own history binding before Chat rejects it.

## Lost acceptance identity resolution

`POST /internal/run-events:resolve` accepts authenticated `{references:[{ownerId,
runId,jobId,attempt,terminalEventId}]}` with 1–20 unique references, a 16 KiB body
and 64 KiB response ceiling. It returns `{manifests:[...]}` in the same order,
adding `clientMessageId`, `turnNo`, `executionMode`, and `kind` (`OPENING` or
`MESSAGE`). This permits API recovery to bind an already-existing immutable local
request after its accepted frame was lost. It does not create API requests or
start a generation.

The one-statement lookup joins exact owner/run/job/terminal event/attempt and
selects scalar fields only. Execution mode comes from the immutable accepted
attempt; a pinned opening uses its immutable terminal mode. The current job mode
is never substituted for a historical attempt. Unknown references fail the whole
batch with 404; ambiguous immutable metadata yields 409. Malformed/duplicate
references fail before DB access. Tests include a failed inline attempt followed
by a worker retry: the old manifest still reports inline.
