# Inline SSE Generation — API Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn API Server into a bounded, authenticated, schema-validating SSE relay that persists only admission and terminal state, preserves public retry semantics, and does not continue inline generation after the downstream client disconnects.

**Architecture:** The platform ledger keeps ownership, stable public turn ID, current chat-svc job/attempt/mode, durable cursor, and terminal failure metadata. A pure in-memory normalizer validates each upstream frame, strips all non-public fields, and emits canonical SSE bytes. The relay opens short database sessions only for accepted and output-ready/failed; draft and sentence frames never touch the platform database. Response cleanup always closes upstream and schedules retained recovery only for accepted worker-mode attempts.

**Tech Stack:** Python 3.12, FastAPI/Starlette, HTTPX async streaming, SQLAlchemy 2 asyncio, Alembic, PostgreSQL, SQLite test fixtures, pytest/pytest-asyncio, uv.

**Spec:** `/Users/johnhuh619/projects/relationship-quest-chat/docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`

## Global Constraints

- Work only in `/Users/johnhuh619/projects/api-server/backend2` except that this plan is stored in the chat-svc documentation repository.
- Keep public paths, request body, authentication, `X-Chat-Turn-Id`, and current per-process stream/HTTP connection caps.
- iOS continues to call API Server only; never expose the private chat-svc base URL or internal token.
- Replace raw byte pass-through on production conversation routes. Parse, validate, whitelist, and re-encode every business event.
- Keep comment heartbeats but canonicalize them; never relay unknown fields, `runId`, provider bodies, or malformed data.
- Use `generationJobId`, positive `attempt`, and `executionMode` from accepted as the current upstream identity. A current-attempt output-ready or failed is the only text terminal.
- Ignore already-seen durable IDs and terminal events from an older attempt during replay; treat current-attempt job/mode/schema violations as `UPSTREAM_PROTOCOL_ERROR`.
- Never keep an `AsyncSession`, ORM object, transaction, or database connection across an upstream/downstream await.
- Persist only run binding, accepted, and terminal boundaries. Do not write or commit for draft-reset, draft-delta, sentence, audio, video, or heartbeat.
- Persist output-ready history and ledger terminal state atomically and exactly once. A platform persistence failure cannot undo chat-svc text commit.
- Always close the upstream response when downstream disconnects or ASGI send fails.
- Schedule background recovery only when accepted recorded `execution_mode=worker`. Unknown/pre-accepted and inline turns are client-recovered.
- Startup recovery selects worker-mode unfinished rows only. Keep worker recovery code for rollback.
- Preserve chat-svc 409/429 stable codes and `Retry-After`; do not collapse them to 502. Unknown/untrusted upstream errors become `502 CHAT_STREAM_UNAVAILABLE`.
- Add `X-Chat-Turn-Id` to every response after platform admission, including normalized upstream 409/429/5xx errors.
- Edge capacity rejection before ledger creation remains `503 CHAT_STREAM_CAPACITY_EXCEEDED` and may have no turn header.
- Do not add a load test or claim that the existing 100-stream edge cap means 100 simultaneous generations are supported.
- Use TDD and task-owned commits. Run all commands from `backend2/`.

## Dependency Graph and Parallel Waves

```text
Task 0: shared normalized contracts
   |
   +---------------------+----------------------+
   v                     v                      v
Task 1: migration/ledger Task 2: SSE normalizer Task 3: upstream errors
   |                     |                      |
   +---------------------+----------------------+
                         v
                 Task 4: terminal persistence
                         |
                         v
                 Task 5: route/recovery wiring
                         |
                         v
                 Task 6: integration/docs
```

Tasks 1–3 may run in parallel in separate worktrees after Task 0. Merge the wave before Task 4.

---

### Task 0: Define the Public Frame and Relay-State Contracts

**Lane:** Foundation, sequential.

**Files:**
- Modify: `app/services/chat_stream/types.py`
- Modify: `app/services/chat_stream/__init__.py`
- Modify: `tests/test_chat_stream_sse.py`

**Interfaces:**
- Consumes: current `ParsedSSEFrame`, `StreamTurnStatus`, and terminal event names.
- Produces: `GenerationExecutionMode`, typed normalized frame payloads, `NormalizedStreamFrame`, `RelayContractState`, and `UpstreamProtocolError` shared by parser, persistence, recovery, and routes.

- [ ] **Step 1: Write failing type-contract tests**

Construct accepted, draft, sentence, output-ready, failed, audio, and video normalized frames and
assert immutable typed fields. Assert mode accepts only `worker` and `inline`; attempt must be a
positive non-boolean integer; durable IDs fit signed 64-bit non-negative range.

- [ ] **Step 2: Run the focused test and confirm missing types**

```bash
uv run pytest -q tests/test_chat_stream_sse.py
```

- [ ] **Step 3: Add exact shared types**

Use:

```python
class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


@dataclass(frozen=True, slots=True)
class NormalizedStreamFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    generation_job_id: str | None
    attempt: int | None
    data: dict[str, object] | None
    terminal: bool = False
    ignored: bool = False


@dataclass(slots=True)
class RelayContractState:
    generation_job_id: str | None
    attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    terminal: bool = False
    allow_next_attempt: bool = False


class UpstreamProtocolError(ValueError):
    pass
```

`attempt=0` means the platform ledger has not yet observed accepted. It is never emitted publicly.

- [ ] **Step 4: Commit the contract**

```bash
uv run pytest -q tests/test_chat_stream_sse.py
git add app/services/chat_stream/types.py app/services/chat_stream/__init__.py \
  tests/test_chat_stream_sse.py
git commit -m "feat: define normalized chat stream contracts"
```

---

### Task 1: Migrate and Extend the Public Turn Ledger

**Lane:** Wave 1, ledger owner.

**Files:**
- Create: `alembic/versions/032_chat_stream_attempt.py`
- Modify: `app/models/chatting/chat_stream_turn.py`
- Modify: `app/services/chat_stream/ledger.py`
- Modify: `tests/test_chat_stream_ledger.py`
- Create: `tests/test_chat_stream_attempt_migration.py`

**Interfaces:**
- Consumes: Task 0 mode/status types and existing member/character/room ownership.
- Produces: current attempt/mode/failure columns and ledger methods `record_accepted`, `record_terminal_failure`, `unfinished_worker`, and retry reopening.

- [ ] **Step 1: Write failing model and ledger scenarios**

Test:

1. New admission remains attempt 0/mode null until accepted.
2. Accepted attempt 1 stores job/mode, advances durable cursor, and changes pending to streaming.
3. Duplicate accepted with the same identity is idempotent.
4. A different job or non-increasing attempt without a retry transition is rejected.
5. Retryable failed attempt 1 may reopen on accepted attempt 2, clears terminal/failure metadata,
   and retains the same public turn ID/client message ID.
6. Completed and non-retryable failed turns never reopen.
7. Current failed stores stable code/retryable and terminal event ID.
8. Old-attempt terminal never changes current attempt.
9. `unfinished_worker` returns only pending/streaming rows with mode worker; null/inline rows are
   excluded from startup recovery.
10. Same member/client ID with changed character, room, or message remains `ClientMessageIdReused`.

- [ ] **Step 2: Run focused ledger tests and confirm failure**

```bash
uv run pytest -q tests/test_chat_stream_ledger.py \
  tests/test_chat_stream_attempt_migration.py
```

- [ ] **Step 3: Create migration `032_chat_stream_attempt`**

Use `down_revision = "031_pdf_five_character_ledger"`. Add:

```text
generation_attempt INTEGER NOT NULL DEFAULT 0
execution_mode VARCHAR(16) NULL
failure_code VARCHAR(64) NULL
failure_retryable BOOLEAN NULL
```

Add checks for non-negative attempt, nullable mode in `worker|inline`, and failure fields both null
or both non-null. Add an unfinished-mode index over `(execution_mode, status, created_at, id)`.
Existing rows remain attempt 0/mode null; they are not background-recovered until a new accepted
frame establishes identity. Downgrade removes only these fields/indexes.

- [ ] **Step 4: Implement explicit ledger transitions**

Replace generic per-frame `advance` use with:

```python
async def record_accepted(
    db: AsyncSession,
    *,
    turn_id: str,
    event_id: int,
    generation_job_id: str,
    attempt: int,
    execution_mode: GenerationExecutionMode,
) -> ChatStreamTurn: ...

async def record_terminal_failure(
    db: AsyncSession,
    *,
    turn: ChatStreamTurn,
    event_id: int,
    attempt: int,
    code: str,
    retryable: bool,
) -> bool: ...
```

Keep `mark_terminal` for output-ready, but require current attempt. `record_accepted` may reopen only
`FAILED + failure_retryable=true + attempt=current+1`; it clears terminal ID and failure fields.
Completed history remains immutable.

- [ ] **Step 5: Verify migration and commit**

```bash
uv run pytest -q tests/test_chat_stream_ledger.py \
  tests/test_chat_stream_attempt_migration.py
uv run alembic heads
git add alembic/versions/032_chat_stream_attempt.py \
  app/models/chatting/chat_stream_turn.py app/services/chat_stream/ledger.py \
  tests/test_chat_stream_ledger.py tests/test_chat_stream_attempt_migration.py
git commit -m "feat: track chat stream attempts in public ledger"
```

---

### Task 2: Replace Raw Relay with a Typed SSE Whitelist Normalizer

**Lane:** Wave 1, protocol owner.

**Files:**
- Modify: `app/services/chat_stream/sse.py`
- Modify: `tests/test_chat_stream_sse.py`

**Interfaces:**
- Consumes: `SSEDecoder`, Task 0 relay state, and the approved chat-svc event contract.
- Produces: `normalize_public_frame(frame, state)` returning canonical bytes or an ignored marker; `public_frame_bytes` raw redaction is retired from production use.

- [ ] **Step 1: Write the complete whitelist test table**

Required/retained public fields are exactly:

```text
accepted:     generationJobId, turnNo, status, attempt, executionMode
draft_delta:  generationJobId, turnNo, attempt, draftId, seq, text
draft_reset:  generationJobId, turnNo, attempt, discardedDraftId, reasonCode
sentence:     generationJobId, turnNo, attempt, seq, segmentId, text
output_ready: generationJobId, turnNo, attempt, segments
failed:       generationJobId, turnNo, attempt, errorCode, retryable
audio:        generationJobId, turnNo, attempt, seq, segmentId, audioRef
video:        generationJobId, turnNo, attempt, videoRef, presetRef
```

Unknown extra fields, including `runId`, `message`, provider details, correlation IDs, and nested
unknown keys, must be absent from re-encoded JSON. Validate segment objects as only
`segmentId/text` non-empty strings.

- [ ] **Step 2: Add malformed and ordering tests**

Assert protocol error for malformed JSON/data, invalid ID, missing durable ID, durable ID regression,
accepted not first, invalid mode/attempt, current-attempt job mismatch, draft with durable ID,
durable event without ID, negative/boolean sequence, and terminal duplication. Assert:

- duplicate durable IDs are ignored without re-emission;
- a terminal from attempt smaller than current is ignored;
- accepted with the already-bound job/attempt/mode is a valid replay and is emitted when its event
  ID is newer than this client's cursor;
- an accepted `current+1` is allowed only when `state.allow_next_attempt` is true;
- comments become `: keepalive\n\n`;
- LF and CRLF input both produce canonical UTF-8 LF frames;
- frame size remains bounded by the existing decoder.

- [ ] **Step 3: Run focused tests and confirm raw relay expectations fail**

```bash
uv run pytest -q tests/test_chat_stream_sse.py
```

- [ ] **Step 4: Implement pure schema validators and canonical encoder**

Use per-event functions; do not mutate input dictionaries. Re-encode with
`json.dumps(..., ensure_ascii=False, separators=(",", ":"))`. Preserve the validated SSE ID only
for durable events. Unknown event names are protocol errors, not raw pass-through.

`normalize_public_frame` mutates only the injected `RelayContractState` after full validation. It
sets identity on accepted, advances durable ID, and marks current terminal. It performs no I/O.

- [ ] **Step 5: Replace old sanitizer tests and commit**

Delete assertions that production frames are byte-for-byte equal to chat-svc. Retain raw proxy
coverage only for explicitly separate dev diagnostics if those routes still promise it.

```bash
uv run pytest -q tests/test_chat_stream_sse.py tests/test_dev_chat_stream.py
git add app/services/chat_stream/sse.py tests/test_chat_stream_sse.py \
  tests/test_dev_chat_stream.py
git commit -m "feat: normalize public conversation SSE frames"
```

---

### Task 3: Normalize Upstream HTTP Errors and Preserve Retry-After

**Lane:** Wave 1, transport owner.

**Files:**
- Modify: `app/services/chat_stream/upstream.py`
- Modify: `tests/test_chat_stream_upstream.py`

**Interfaces:**
- Consumes: managed HTTPX stream responses and chat-svc `detail.error` envelopes.
- Produces: `NormalizedUpstreamError`, bounded body decoding, safe headers including Retry-After, and a public JSON response builder.

- [ ] **Step 1: Write failing error-mapping tests**

Test the exact public shape:

```json
{"detail":{"code":"GENERATION_CAPACITY_EXCEEDED","retryable":true}}
```

Preserve these trusted combinations:

```text
409 GENERATION_IN_PROGRESS retryable=true
409 ASSESSMENT_BACKLOG retryable=true
409 IDEMPOTENCY_KEY_REUSED retryable=false
409 TURN_SUPERSEDED retryable=false
429 GENERATION_CAPACITY_EXCEEDED retryable=true
```

Preserve a syntactically valid `Retry-After` header on retryable responses. Unknown codes, malformed
JSON, wrong status/code combinations, oversized bodies, redirects, and provider text map to
`502 CHAT_STREAM_UNAVAILABLE` with `retryable=true` and no raw body.

- [ ] **Step 2: Run focused transport tests**

```bash
uv run pytest -q tests/test_chat_stream_upstream.py
```

- [ ] **Step 3: Implement bounded error consumption**

Read at most 16,384 bytes from `response.aiter_bytes()`. Stop and map to 502 when the limit is
exceeded. Parse current chat-svc shape `detail.error.code/retryable`; do not accept arbitrary nested
objects. Always close the managed upstream after error normalization.

- [ ] **Step 4: Extend only the safe response header list**

Add `Retry-After`. Do not add internal auth, Set-Cookie, Server, Location, private request metadata,
or arbitrary upstream headers.

- [ ] **Step 5: Verify and commit**

```bash
uv run pytest -q tests/test_chat_stream_upstream.py
git add app/services/chat_stream/upstream.py tests/test_chat_stream_upstream.py
git commit -m "feat: preserve safe chat stream backpressure errors"
```

---

### Task 4: Persist Only Accepted and Current Terminal Frames

**Lane:** Wave 2, persistence owner.

**Files:**
- Modify: `app/services/chat_stream/persistence.py`
- Modify: `tests/test_chat_stream_persistence.py`
- Modify: `tests/test_chat_stream_ledger.py`

**Interfaces:**
- Consumes: normalized accepted/output-ready/failed frames and Task 1 ledger transitions.
- Produces: `persist_accepted()` and `persist_terminal()`; `apply_stream_frame()` per-frame writes are removed from the relay path.

- [ ] **Step 1: Rewrite persistence tests around three legal operations**

Assert:

```text
run binding -> one short transaction
accepted    -> one short transaction
terminal    -> one short transaction
```

Calling persistence with draft, reset, sentence, audio, video, or heartbeat must be a programming
error in focused tests; the route never calls it. Add a session-factory probe and assert zero
sessions are opened while 1,000 in-memory draft/sentence frames normalize.

- [ ] **Step 2: Test accepted-before-exposure semantics**

Accepted stores job/attempt/mode/cursor and commits before its bytes may be yielded. A DB failure
rolls back and raises; route tests in Task 5 will prove upstream closes and accepted is not exposed.

- [ ] **Step 3: Test current-attempt terminal transactions**

For output-ready, atomically insert one member history row, ordered character history rows, update
room pointer, and mark completed. Duplicate/replayed terminal creates no duplicates. Old attempt is
ignored. For failed, mark failed and persist stable code/retryable without adding history. A failed
attempt 1 followed by accepted/output-ready attempt 2 ends completed exactly once.

- [ ] **Step 4: Run focused tests and confirm old `apply_stream_frame` behavior fails**

```bash
uv run pytest -q tests/test_chat_stream_persistence.py tests/test_chat_stream_ledger.py
```

- [ ] **Step 5: Implement explicit functions**

Use:

```python
async def persist_accepted(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
) -> None: ...

async def persist_terminal(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
) -> bool: ...
```

Both validate event kind and current attempt before opening/within the transaction. Keep SQLite
`BEGIN IMMEDIATE` behavior for terminal idempotency tests. Do not store SSE payload bodies.

- [ ] **Step 6: Verify and commit**

```bash
uv run pytest -q tests/test_chat_stream_persistence.py tests/test_chat_stream_ledger.py
git add app/services/chat_stream/persistence.py tests/test_chat_stream_persistence.py \
  tests/test_chat_stream_ledger.py
git commit -m "feat: persist only chat stream boundaries"
```

---

### Task 5: Wire the Thin Relay and Mode-Aware Recovery

**Lane:** Wave 3, route/lifecycle owner.

**Files:**
- Modify: `app/api/routes/conversation_stream.py`
- Modify: `app/services/chat_stream/recovery.py`
- Modify: `app/main.py`
- Modify: `tests/test_conversation_stream_api.py`
- Modify: `tests/test_chat_stream_recovery.py`
- Modify: `tests/test_chat_stream_lifespan.py`
- Modify: `tests/test_chat_stream_capacity.py`

**Interfaces:**
- Consumes: normalized frames/errors, explicit persistence, current ledger, existing `ManagedStreamingResponse` and stream capacity.
- Produces: one bounded relay generator, same-ID retry routing, guaranteed upstream close, and worker-only retained recovery.

- [ ] **Step 1: Replace raw-relay route expectations**

Update route tests to assert canonical bytes and field stripping, not raw equality. Assert normalized
comments/draft/sentence open no DB session, accepted opens one session before first yield, and terminal
opens one atomic session. Assert protocol failure closes upstream, emits no malformed frame, and
terminates the downstream stream.

- [ ] **Step 2: Add POST status/retry state tests**

Cover:

- new ledger + upstream accepted;
- completed ledger calls chat-svc POST with the same client ID and receives provider-free accepted/
  output-ready replay;
- retryable failed ledger calls chat-svc POST with the same client ID and accepts attempt N+1;
- non-retryable failed calls chat-svc POST and receives provider-free failed replay without reopening;
- pre-accepted PENDING retries POST;
- post-admission upstream 409/429/502 includes `X-Chat-Turn-Id`;
- pre-ledger edge 503 has Retry-After and no invented turn ID;
- only explicit `CHAT_STREAM_NOT_AVAILABLE` remains an unsupported condition; busy 409 is preserved.

- [ ] **Step 3: Add close and recovery tests**

Drive cancellation and ASGI send failure. Assert managed upstream `aclose()` runs once. Assert:

```text
accepted inline -> no recovery.schedule
accepted worker -> recovery.schedule once when nonterminal
no accepted/mode -> no recovery.schedule
terminal any mode -> no recovery.schedule
```

Startup recovery and `ChatStreamLedger.unfinished_worker` include only worker rows. Recovery uses the
same normalizer and accepted/terminal persistence; it does not write sentence/draft.

- [ ] **Step 4: Run route/recovery tests and confirm current behavior fails**

```bash
uv run pytest -q tests/test_conversation_stream_api.py \
  tests/test_chat_stream_recovery.py tests/test_chat_stream_lifespan.py \
  tests/test_chat_stream_capacity.py
```

- [ ] **Step 5: Refactor `_relay_frames` into one owner of closure state**

Initialize `RelayContractState` identity from immutable ledger fields. For a public POST, initialize
its emission cursor to zero because POST is an explicit replay request; for GET, initialize it from
the client's parsed `Last-Event-ID`. Do not use the platform ledger cursor to suppress frames the
current client has not seen. For every decoded frame:

1. normalize in memory;
2. skip ignored duplicate/old-attempt frames;
3. persist accepted before yielding it;
4. relay draft/reset/sentence/audio/video with no DB call;
5. persist current terminal before yielding it, then close;
6. on protocol/persistence failure close without fabricating a terminal.

Keep one frame in memory at a time and await downstream yield before reading the next upstream frame.
Do not schedule recovery from both the generator and response callback; one idempotent close callback
owns it after inspecting accepted mode and terminal flag.

- [ ] **Step 6: Normalize non-200 upstream responses**

Replace `_relay_raw` on production conversation POST/GET. Build bounded JSON responses from Task 3,
merge only safe headers, and add `X-Chat-Turn-Id` once a ledger row exists. Ensure managed response
closes before returning the JSON response.

- [ ] **Step 7: Make lifecycle recovery worker-only**

Keep the lifespan-owned HTTPX client and recovery service. `start_unfinished()` calls
`unfinished_worker`; inline/unknown rows remain available for the next authenticated GET/POST but do
not create background provider work.

- [ ] **Step 8: Verify and commit**

```bash
uv run pytest -q tests/test_conversation_stream_api.py \
  tests/test_chat_stream_recovery.py tests/test_chat_stream_lifespan.py \
  tests/test_chat_stream_capacity.py
git add app/api/routes/conversation_stream.py app/services/chat_stream/recovery.py \
  app/main.py tests/test_conversation_stream_api.py tests/test_chat_stream_recovery.py \
  tests/test_chat_stream_lifespan.py tests/test_chat_stream_capacity.py
git commit -m "feat: relay chat streams without per-frame persistence"
```

---

### Task 6: Integration, Compatibility, and Operations Documentation

**Lane:** Final integration, after Task 5.

**Files:**
- Modify: `tests/test_conversation_stream_integration.py`
- Modify: `tests/test_conversation_stream_concurrency.py`
- Modify: `README.md`
- Modify: `.env.example`
- Modify: `docker-compose.yml`

**Interfaces:**
- Consumes: all previous tasks and both chat-svc execution modes.
- Produces: a verified mode-neutral public stream and documented rollback behavior.

- [ ] **Step 1: Replace incompatible integration expectations**

Update the existing fake chat-svc integration so raw upstream extras are absent from public bytes.
Assert worker and inline accepted frames both work. For inline, disconnect closes upstream and leaves
no retained task. For worker, disconnect/startup recovery reaches terminal once. Assert 429 and each
409 code/Retry-After survive unchanged and include the existing public turn ID.

- [ ] **Step 2: Prove no long-lived database resource**

Use the existing ASGI streaming harness and session probe. Hold upstream draft production open and
assert zero checked-out platform sessions between accepted and terminal. Send many in-memory draft
frames through one stream to prove the session count remains flat; this is a resource-lifetime unit
test, not a user-capacity/load test.

- [ ] **Step 3: Keep the existing edge-cap contract without making a generation claim**

Retain the deterministic 100-lease/101st-rejection test if already present. Do not add throughput,
latency, real network, or real provider load. Document that 100 is an API connection safety cap and
chat-svc may return 429 far below it.

- [ ] **Step 4: Update deployment documentation**

Document accepted/terminal-only writes, canonical public event fields, output-ready text semantics,
current attempt, mode-aware recovery, safe busy mappings, `X-Chat-Turn-Id` on post-admission errors,
and flag rollback. Keep existing numeric environment defaults. Explain that `CHAT_STREAM_ENABLED`
controls public admission while chat-svc `GENERATION_EXECUTION_MODE` controls new attempt execution.

- [ ] **Step 5: Run focused integration and full test suite**

```bash
uv run pytest -q tests/test_conversation_stream_integration.py \
  tests/test_conversation_stream_concurrency.py
uv run pytest -q
uv run python -m compileall -q app
uv run alembic heads
```

Expected: zero failures and one head `032_chat_stream_attempt`.

- [ ] **Step 6: Commit integration/docs**

```bash
git add tests/test_conversation_stream_integration.py \
  tests/test_conversation_stream_concurrency.py README.md .env.example docker-compose.yml
git commit -m "docs: finalize mode-aware conversation relay"
```

---

## Final Verification

- [ ] Existing ledger rows migrate without loss; new accepted establishes attempt/mode.
- [ ] Production conversation routes never raw-pass chat-svc business frames or errors.
- [ ] Public events contain only the approved whitelist and stable identifiers.
- [ ] Draft/reset/sentence relay opens no database session and writes no ledger transaction.
- [ ] Accepted is committed before exposure; output-ready history is terminal and exactly once.
- [ ] Retryable failed same-ID POST reopens at the next attempt; completed never reopens.
- [ ] Old-attempt terminal cannot terminate the current attempt.
- [ ] Downstream cancellation closes upstream exactly once.
- [ ] Inline/unknown disconnect schedules no background recovery; worker rollback still recovers.
- [ ] 409/429/503 retain distinct code, retryable, Retry-After, and turn-header semantics.
- [ ] Full API Server suite and migration-head checks pass with no new load test.
