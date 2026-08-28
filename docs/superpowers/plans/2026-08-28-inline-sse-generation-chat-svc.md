# Inline SSE Generation — chat-svc Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move normal dialogue generation from the PostgreSQL worker queue into the lifetime of the chat-svc SSE request while preserving durable idempotency, atomic text commit, worker rollback, ordered assessment, and asynchronous presentation.

**Architecture:** A process-local bounded admission gate is acquired before SSE 200. A short repository transaction starts a fenced generation attempt and records accepted; a native Gemini async iterator is then consumed directly by the response iterator with no draft database hop or unbounded queue. One final transaction commits dialogue, READY, sentence/output-ready events, assessment, and presentation outboxes. The existing generation worker claims only worker-mode rows, while a new presentation worker processes committed text independently.

**Tech Stack:** Python 3.12, FastAPI/Starlette SSE, asyncio, google-genai async client, SQLAlchemy 2 Core, PostgreSQL 17, Alembic, pytest, uv, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`

## Global Constraints

- Keep `POST /v1/runs/{run_id}/messages:stream` and `GET /v1/runs/{run_id}/events` paths and existing event names.
- Use `GENERATION_EXECUTION_MODE=worker|inline` only when starting a new attempt; never change an active attempt's stored mode.
- Keep the synchronous text provider capability, generation worker, PostgreSQL draft publisher/listener, and durable GET replay for rollback.
- `attempts` is the public attempt number and stale-claim fence. Increment it only when a new logical attempt starts, not whenever a worker merely claims an already-started attempt.
- Start new rows at attempt 1. A retryable failed row starts attempt `N+1`; READY and non-retryable failed rows never reopen.
- Never hold a database connection, transaction, row lock, or checked-out session while awaiting provider output or downstream writes.
- Do not call blocking provider I/O on the event loop and do not place it in an unbounded thread pool.
- Do not buffer a whole turn in a process-local queue between provider and SSE. At most one pending provider `anext` task and the final accumulated text may exist per turn.
- Inline `draft_delta` and `draft_reset` are memory-only, id-less, provisional, and may not trigger dialogue, assessment, TTS, video, analytics text logging, PostgreSQL publication, or durable event writes.
- `output_ready` means validated text is durably committed. It does not mean assessment, audio, video, or `turn_outputs` is ready.
- Dialogue, READY, sentence/output-ready events, assessment outbox, and presentation outbox must commit atomically.
- A pre-commit disconnect cancels the provider and records only a retryable failed attempt; a committed READY result always wins a cleanup race.
- Count every non-DONE assessment job for the run as backlog. Allow depth 0–1; reject depth 2 or more with `409 ASSESSMENT_BACKLOG` and `Retry-After: 1`.
- Process-local defaults are 8 active inline generations, 16 waiters, and a 250 ms wait. They are safety limits, not a throughput claim.
- Do not add a load test or claim 100-user support in this phase.
- Use TDD per task and commit only the files listed by that task.
- Run commands from `/Users/johnhuh619/projects/relationship-quest-chat`.

## Dependency Graph and Parallel Waves

```text
Task 0: shared contracts/settings
   |
   +----------------------+----------------------+
   v                      v                      v
Task 1: schema/repository Task 2: async Gemini   Task 3: local capacity
   |                      |                      |
   |                      v                      |
   |                 Task 4: async pipeline      |
   +----------------------+----------------------+
                          v
                    Task 5: inline coordinator
                          |
               +----------+----------+
               v                     v
        Task 6: HTTP/replay     Task 7: worker fence
               |                     |
               +----------+----------+
                          v
                  Task 8: presentation worker
                          |
                          v
                  Task 9: integration/docs
```

Tasks in the same wave require separate worktrees and disjoint file ownership. Merge the complete
wave before starting a dependent task.

---

### Task 0: Define Execution, Attempt, Presentation, and HTTP Contracts

**Lane:** Foundation, sequential.

**Files:**
- Modify: `src/relationship_quest_chat/domain/turn_output.py`
- Modify: `src/relationship_quest_chat/config.py`
- Modify: `src/relationship_quest_chat/application/errors.py`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py`
- Modify: `src/relationship_quest_chat/adapters/http/http_errors.py`
- Modify: `tests/test_runtime_config.py`
- Create: `tests/test_inline_generation_http_errors.py`
- Test: `tests/test_turn_output_repository_contract.py`

**Interfaces:**
- Consumes: current `GenerationStatus`, `GenerationJob`, `TextSegment`, `TurnOutputEvent`, `RuntimeSettings`, and HTTP error envelope.
- Produces: `GenerationExecutionMode`, failure metadata on `GenerationJob`, `PresentationStatus`, `PresentationJob`, `GenerationTextCommit`, repository signatures used by all later tasks, and stable retryable HTTP errors.

- [ ] **Step 1: Write failing domain and settings tests**

Assert these exact defaults and values:

```python
settings = RuntimeSettings.from_env({})
assert settings.generation_execution_mode is GenerationExecutionMode.WORKER
assert settings.inline_generation_max_in_flight == 8
assert settings.inline_generation_max_waiters == 16
assert settings.inline_generation_wait_timeout_seconds == 0.25
assert settings.inline_db_max_concurrency == 8

assert GenerationExecutionMode("worker") is GenerationExecutionMode.WORKER
assert GenerationExecutionMode("inline") is GenerationExecutionMode.INLINE
```

Test `GENERATION_EXECUTION_MODE=other`, zero/negative numeric values, and
`RQC_INLINE_DB_MAX_CONCURRENCY > RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW` as `SettingsError`.

- [ ] **Step 2: Run the focused tests and confirm they fail**

```bash
uv run pytest -q tests/test_runtime_config.py tests/test_turn_output_repository_contract.py
```

Expected: missing enum, fields, and constructor arguments fail.

- [ ] **Step 3: Add exact domain types**

Add to `domain/turn_output.py`:

```python
class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


class PresentationStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class GenerationAttemptDisposition(StrEnum):
    STARTED = "STARTED"
    READY_REPLAY = "READY_REPLAY"
    FAILED_REPLAY = "FAILED_REPLAY"


@dataclass(frozen=True, slots=True)
class GenerationAttemptStart:
    job: GenerationJob
    disposition: GenerationAttemptDisposition
    accepted: TurnOutputEvent | None = None
    terminal: TurnOutputEvent | None = None


@dataclass(frozen=True, slots=True)
class PresentationJob:
    job_id: str
    run_id: str
    turn_no: int
    generation_attempt: int
    segments: tuple[TextSegment, ...]
    tts_client_id: str | None
    preset_id: str | None
    status: PresentationStatus
    attempts: int
    claim_version: int


@dataclass(frozen=True, slots=True)
class GenerationTextCommit:
    job: GenerationJob
    sentence_events: tuple[TurnOutputEvent, ...]
    output_ready: TurnOutputEvent
```

Extend `GenerationJob` with `execution_mode`, `last_error_code`,
`last_error_retryable`, and `lease_expires_at`. Keep default values compatible with tests that
construct worker jobs directly.

- [ ] **Step 4: Add environment-backed settings and validation**

Parse these exact environment names:

```dotenv
GENERATION_EXECUTION_MODE=worker
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25
RQC_INLINE_DB_MAX_CONCURRENCY=8
```

Use existing `RQC_PROVIDER_TIMEOUT_SECONDS` as the full provider deadline and existing
`RQC_WORKER_LEASE_SECONDS` as the attempt lease. Require the lease to exceed the provider timeout
for both API inline mode and workers.

- [ ] **Step 5: Add stable application errors and HTTP mappings**

Define `GenerationCapacityExceeded`, `AssessmentBacklog`, `IdempotencyKeyReused`, and
`TurnSuperseded`. Give retryable busy errors `retry_after_seconds = 1`. Map them exactly:

```text
GenerationCapacityExceeded -> 429 GENERATION_CAPACITY_EXCEEDED retryable=true
GenerationInProgress       -> 409 GENERATION_IN_PROGRESS retryable=true
AssessmentBacklog          -> 409 ASSESSMENT_BACKLOG retryable=true
IdempotencyKeyReused       -> 409 IDEMPOTENCY_KEY_REUSED retryable=false
TurnSuperseded             -> 409 TURN_SUPERSEDED retryable=false
```

Update `_handler_for` so an exception with a positive `retry_after_seconds` adds a
`Retry-After` integer header while retaining the existing `detail.error` envelope.

- [ ] **Step 6: Declare the repository boundary**

Add these signatures to `ChapterRunRepository`; later tasks implement them in both adapters:

```python
def generation_job_for_message(
    self, run_id: str, client_message_id: str
) -> GenerationJob | None: ...

def start_generation_attempt(
    self,
    run_id: str,
    client_message_id: str,
    user_text: str,
    *,
    execution_mode: GenerationExecutionMode,
    tts_client_id: str | None,
    lease_seconds: float,
) -> GenerationAttemptStart: ...

def commit_generation_text(
    self,
    job_id: str,
    *,
    before: ChapterSnapshot,
    after: ChapterSnapshot,
    expected_state_version: int,
    claim_attempt: int,
    segments: tuple[TextSegment, ...],
) -> GenerationTextCommit: ...

def generation_terminal_event(
    self, job_id: str, *, claim_attempt: int
) -> TurnOutputEvent | None: ...

def pending_assessment_count(self, run_id: str) -> int: ...

def claim_presentation_jobs(
    self, *, batch: int, lease_seconds: float
) -> tuple[PresentationJob, ...]: ...
def renew_presentation_lease(
    self, job_id: str, *, claim_version: int, lease_seconds: float
) -> PresentationJob: ...
def complete_presentation(
    self, job_id: str, output: TurnOutput, *, claim_version: int
) -> tuple[TurnOutputEvent, ...]: ...
def fail_presentation_job(
    self,
    job_id: str,
    *,
    claim_version: int,
    error_code: str,
    retry_delay_seconds: float | None,
) -> None: ...
def recover_expired_presentation_leases(self) -> int: ...
```

Keep existing methods until worker compatibility is proven in Task 7.

- [ ] **Step 7: Run focused tests and commit**

```bash
uv run pytest -q tests/test_runtime_config.py tests/test_inline_generation_http_errors.py \
  tests/test_turn_output_repository_contract.py
git add src/relationship_quest_chat/domain/turn_output.py \
  src/relationship_quest_chat/config.py \
  src/relationship_quest_chat/application/errors.py \
  src/relationship_quest_chat/ports/chapter_run_repository.py \
  src/relationship_quest_chat/adapters/http/http_errors.py \
  tests/test_runtime_config.py tests/test_inline_generation_http_errors.py \
  tests/test_turn_output_repository_contract.py
git commit -m "feat: define inline generation contracts"
```

---

### Task 1: Add the Compatible Schema and Atomic Repository Transitions

**Lane:** Wave 1, persistence owner.

**Files:**
- Create: `migrations/versions/0016_inline_generation.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`
- Test: `tests/test_turn_output_repository_contract.py`
- Test: `tests/test_turn_output_repository_postgres.py`
- Create: `tests/test_inline_generation_migration_postgres.py`

**Interfaces:**
- Consumes: Task 0 repository types.
- Produces: migration head `0016_inline_generation`, atomic attempt start/retry, attempt-fenced text commit, assessment depth, worker-only claim, and presentation outbox operations.

- [ ] **Step 1: Write failing adapter-contract tests**

Run every scenario against in-memory and PostgreSQL repositories:

1. New worker and inline rows start at attempt 1 and record accepted with
   `generationJobId`, `attempt`, and `executionMode`.
2. Same ID/same text READY returns replay data without a new event or attempt.
3. Same ID/different text raises `IdempotencyKeyReused`.
4. Active same or different ID raises retryable `GenerationInProgress`.
5. Retryable FAILED increments attempt, stores the newly selected mode, clears failure metadata,
   and writes a new accepted event.
6. Non-retryable FAILED remains terminal.
7. A failed job whose `turn_no != current_turn_no + 1` raises `TurnSuperseded`.
8. Worker claim returns only `execution_mode=worker` rows and does not increment `attempts`.
9. Expired active inline and worker attempts become `FAILED/INLINE_LEASE_EXPIRED` or
   `FAILED/GENERATION_LEASE_EXPIRED`, retryable true, with their current attempt fenced.
10. Current attempt final commit writes one dialogue, READY, sentences, output-ready, assessment,
    and presentation row in one transaction.
11. A stale attempt cannot heartbeat, fail, or commit.
12. A second final commit returns the existing output-ready and creates no duplicate rows.
13. Pending assessment count includes PENDING, RUNNING, and FAILED but excludes DONE.
14. Presentation claim/reclaim uses `claim_version`, `FOR UPDATE SKIP LOCKED`, and idempotent output.

- [ ] **Step 2: Run focused repository tests and confirm failure**

```bash
uv run pytest -q tests/test_turn_output_repository_contract.py \
  tests/test_turn_output_repository_postgres.py
```

- [ ] **Step 3: Create migration `0016_inline_generation`**

Use `down_revision = "0015_admin_control_plane"`. Add to `runtime.generation_jobs`:

```text
execution_mode TEXT NOT NULL DEFAULT 'worker'
last_error_code TEXT NULL
last_error_retryable BOOLEAN NULL
```

Add `ck_generation_jobs_execution_mode`, replace `idx_generation_jobs_claim` with a worker-mode
claim index over `(status, available_at, created_at, job_id)`, and retain the active-run unique
index. Backfill all existing jobs to worker. Set zero attempts on existing active/terminal jobs to
1, and enrich existing durable event JSON with the corresponding attempt; enrich accepted payloads
with `executionMode=worker`. This makes pre-migration replay consumable by the new API contract.

Create `runtime.presentation_jobs` with:

```text
job_id TEXT PRIMARY KEY REFERENCES runtime.generation_jobs(job_id)
run_id TEXT NOT NULL REFERENCES runtime.chapter_runs(id)
turn_no INTEGER NOT NULL
generation_attempt INTEGER NOT NULL
tts_client_id TEXT NULL
preset_id TEXT NULL
status TEXT NOT NULL DEFAULT 'PENDING'
attempts INTEGER NOT NULL DEFAULT 0
claim_version INTEGER NOT NULL DEFAULT 0
next_retry_at TIMESTAMPTZ NULL
lease_expires_at TIMESTAMPTZ NULL
last_error_code TEXT NULL
created_at TIMESTAMPTZ NOT NULL DEFAULT now()
updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
```

Add the status check and a non-DONE sweep index. Downgrade drops presentation jobs and the new
columns/indexes without deleting dialogue or generation rows.

- [ ] **Step 4: Implement attempt start and status replay atomically**

`start_generation_attempt` must lock the existing logical row when present, compare normalized
message text, reap an expired active attempt before deciding, and return a typed
`GenerationAttemptStart`. Only `STARTED` carries `accepted`; READY/non-retryable replay carries its
existing `terminal`. Use:

```text
worker -> status PENDING, lease_expires_at NULL
inline -> status GENERATING_TEXT, lease_expires_at now() + lease_seconds
```

The new accepted payload is exactly:

```python
{
    "status": "GENERATING",
    "attempt": attempt,
    "executionMode": execution_mode.value,
}
```

`generation_event_payload` adds job/run/turn identifiers at the HTTP boundary as today.

- [ ] **Step 5: Implement one atomic text-terminal transaction**

`commit_generation_text` must:

- lock and fence the current active row by `job_id`, `attempts`, and mode-independent active status;
- CAS the run state version and append exactly one dialogue turn;
- set `status=READY`, committed turn/segments, clear lease and failure fields;
- enqueue assessment and one presentation job;
- append sentence events with `attempt`, `seq`, `segmentId`, and `text`;
- append output-ready with `attempt`, `turnNo`, and `segments`, with no media requirement;
- return all committed events only after transaction success.

Keep `turn_outputs` absent until presentation completion. `generation_terminal_event` must rebuild
or find output-ready from the durable event/committed segments without requiring `turn_outputs`.

- [ ] **Step 6: Implement CAS failure and lease expiry rules**

Change `fail_generation` so it updates only a non-READY row whose `attempts` equals
`claim_attempt`; persist `last_error_code` and `last_error_retryable`; emit exactly `errorCode`,
`retryable`, and `attempt` in failed (no message or provider body).
If READY is observed, return the existing output-ready instead of writing failed. Change expired
generation recovery to terminal retryable failure rather than silently returning work to PENDING,
so stale workers cannot later commit under a reused fence.

- [ ] **Step 7: Implement presentation outbox methods**

Claims increment `claim_version`, not generation attempt. Every presentation row stores the source
generation attempt. `complete_presentation` inserts or verifies one `turn_outputs` row and appends
idempotent audio/video events carrying that attempt; it never changes generation READY and never
emits a second output-ready. A permanent presentation failure leaves dialogue READY.

- [ ] **Step 8: Verify migration and both adapters**

```bash
uv run pytest -q tests/test_turn_output_repository_contract.py \
  tests/test_turn_output_repository_postgres.py \
  tests/test_inline_generation_migration_postgres.py
uv run alembic heads
```

Expected: one head, `0016_inline_generation`.

- [ ] **Step 9: Commit persistence**

```bash
git add migrations/versions/0016_inline_generation.py \
  src/relationship_quest_chat/adapters/storage/postgres/schema.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  tests/test_turn_output_repository_contract.py \
  tests/test_turn_output_repository_postgres.py \
  tests/test_inline_generation_migration_postgres.py
git commit -m "feat: persist fenced inline generation attempts"
```

---

### Task 2: Add a Native Async Gemini Text Stream

**Lane:** Wave 1, provider owner.

**Files:**
- Modify: `src/relationship_quest_chat/ports/author.py`
- Modify: `src/relationship_quest_chat/adapters/llm/gemini_native.py`
- Modify: `src/relationship_quest_chat/adapters/llm/role_clients.py`
- Modify: `src/relationship_quest_chat/adapters/llm/factory.py`
- Test: `tests/test_gemini_native_adapter.py`
- Modify: `tests/test_role_client_factory.py`

**Interfaces:**
- Consumes: existing sync `TextStreamingAuthorClient` and Gemini model config.
- Produces: an optional `AsyncTextStreamingAuthorClient.stream_text()` capability with cancellable deltas and one completion event; sync worker behavior remains unchanged.

- [ ] **Step 1: Write failing async adapter tests**

Use a fake `client.aio.models.generate_content_stream` that returns an async iterator. Assert:

- text deltas are yielded in provider order and thought parts are ignored;
- the final event contains joined text, usage, endpoint, TTFT, total latency, and chunk count;
- 429 is retryable and non-429 4xx is permanent under existing error classes;
- abnormal finish and empty text are permanent;
- cancelling the consumer cancels/`aclose()`s the native iterator and yields no completion;
- no synchronous `client.models.generate_content_stream` call occurs in the async path.

- [ ] **Step 2: Run focused tests and confirm missing protocol failure**

```bash
uv run pytest -q tests/test_gemini_native_adapter.py tests/test_role_client_factory.py
```

- [ ] **Step 3: Define the async event protocol**

Add:

```python
@dataclass(frozen=True, slots=True)
class TextAuthorDelta:
    text: str


@dataclass(frozen=True, slots=True)
class TextAuthorCompleted:
    completion: TextAuthorCompletion


type TextAuthorStreamEvent = TextAuthorDelta | TextAuthorCompleted


@runtime_checkable
class AsyncTextStreamingAuthorClient(Protocol):
    def stream_text(
        self, request: TextAuthorRequest
    ) -> AsyncIterator[TextAuthorStreamEvent]: ...
```

- [ ] **Step 4: Implement Gemini async streaming**

Reuse native message/config/error/usage helpers. Await
`self._client.aio.models.generate_content_stream(...)`, then `async for` chunks. Yield each visible
text part as `TextAuthorDelta`; after normal-finish validation yield exactly one
`TextAuthorCompleted`. Re-raise `asyncio.CancelledError` unchanged and close the native iterator in
`finally` when it exposes `aclose()`.

Keep Langfuse metadata text-free in logs and update the generation observation only after a final
completion. Cancellation records status/latency without inventing output.

- [ ] **Step 5: Require async capability only for inline plain dialogue**

Update factories so worker mode still accepts the synchronous capability. Inline runtime startup
must fail closed with `ProviderUnconfigured` if its selected plain-dialogue adapter does not satisfy
`AsyncTextStreamingAuthorClient`.

- [ ] **Step 6: Run tests and commit**

```bash
uv run pytest -q tests/test_gemini_native_adapter.py tests/test_role_client_factory.py
git add src/relationship_quest_chat/ports/author.py \
  src/relationship_quest_chat/adapters/llm/gemini_native.py \
  src/relationship_quest_chat/adapters/llm/role_clients.py \
  src/relationship_quest_chat/adapters/llm/factory.py \
  tests/test_gemini_native_adapter.py tests/test_role_client_factory.py
git commit -m "feat: stream Gemini dialogue asynchronously"
```

---

### Task 3: Add Bounded Inline Admission and Repository Calls

**Lane:** Wave 1, runtime-capacity owner.

**Files:**
- Create: `src/relationship_quest_chat/adapters/http/inline_capacity.py`
- Create: `src/relationship_quest_chat/adapters/http/bounded_calls.py`
- Create: `tests/test_inline_generation_capacity.py`
- Create: `tests/test_bounded_calls.py`

**Interfaces:**
- Consumes: Task 0 capacity settings.
- Produces: `InlineGenerationCapacity.acquire()` returning an idempotently releasable lease and `BoundedCallRunner.run()` for short synchronous repository operations.

- [ ] **Step 1: Write deterministic capacity tests**

Use events, not sleeps, to prove:

- 8 leases can run concurrently;
- only 16 additional callers may wait;
- the 17th waiter fails immediately with `GenerationCapacityExceeded`;
- a waiter exceeding 250 ms fails and leaves counters balanced;
- cancellation removes a waiter;
- releasing a lease wakes one waiter FIFO;
- double release is harmless;
- `active` and `waiting` return to zero after every branch.

Test `BoundedCallRunner` never exceeds its configured worker count, propagates cancellation to the
awaiter without spawning another call, and shuts its owned executor down during lifespan cleanup.

- [ ] **Step 2: Run focused tests and confirm missing modules**

```bash
uv run pytest -q tests/test_inline_generation_capacity.py tests/test_bounded_calls.py
```

- [ ] **Step 3: Implement a condition-based bounded gate**

Do not create one task per queue item. Under one `asyncio.Condition`, reserve an active slot
immediately or increment a bounded waiter count and wait with `asyncio.timeout(wait_timeout)`. A
lease owns release; every exception/cancellation path decrements exactly one counter.

- [ ] **Step 4: Implement a lifespan-owned bounded executor**

Use `ThreadPoolExecutor(max_workers=inline_db_max_concurrency)` plus an asyncio semaphore of the
same size. `run(callable, *args, **kwargs)` acquires before submitting and releases after completion.
Only short repository methods may use this runner; provider calls never use it.

- [ ] **Step 5: Verify and commit**

```bash
uv run pytest -q tests/test_inline_generation_capacity.py tests/test_bounded_calls.py
git add src/relationship_quest_chat/adapters/http/inline_capacity.py \
  src/relationship_quest_chat/adapters/http/bounded_calls.py \
  tests/test_inline_generation_capacity.py tests/test_bounded_calls.py
git commit -m "feat: bound inline generation admission"
```

---

### Task 4: Expose the Shared Dialogue Pipeline as an Async Event Stream

**Lane:** Wave 2, pipeline owner.

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_generation.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Create: `tests/test_async_chapter_model_pipeline.py`
- Create: `tests/test_async_chat_generation_dialogue.py`

**Interfaces:**
- Consumes: Task 2 `AsyncTextStreamingAuthorClient` events and existing prompt compiler/validators.
- Produces: `DialogueDraft` and `DialogueCompleted` from `ChapterModelPipeline.stream_dialogue()`, plus `PipelineTextGenerator.stream()` that supplies snapshots and final segments without a queue.

- [ ] **Step 1: Write failing async pipeline tests**

Assert prompt compilation occurs once, provider deltas pass through unchanged, full validation runs
only at completion, forbidden/proposal/speech-level guards remain identical to sync generation, and
the completed event contains the same `GeneratedDialogue` metadata as `generate_dialogue`.
Cancellation must stop before validation/commit and close the provider iterator.
With one pending assessment, assert prompt input uses the latest completed relationship projection
while still containing every committed dialogue turn, including the unassessed latest turn.

- [ ] **Step 2: Run focused tests**

```bash
uv run pytest -q tests/test_async_chapter_model_pipeline.py \
  tests/test_async_chat_generation_dialogue.py
```

- [ ] **Step 3: Extract shared prompt preparation and final validation**

Refactor the plain-text branch of `generate_dialogue` into private pure helpers that return the
compiled prompt, resolved speech level, request, and final validator. Both sync and async methods
must call those helpers; do not copy prompt compilation or safety predicates.

- [ ] **Step 4: Add async pipeline events**

Define immutable:

```python
@dataclass(frozen=True, slots=True)
class DialogueDraft:
    text: str


@dataclass(frozen=True, slots=True)
class DialogueCompleted:
    generated: GeneratedDialogue
```

`stream_dialogue()` directly `async for`s provider events, yields draft events, validates the joined
completion, and yields one completed event. It supports only the plain-text async capability and
fails closed for structured dialogue.

- [ ] **Step 5: Add `PipelineTextGenerator.stream()`**

Load the run and content pins before entering provider iteration, then release all repository work.
Yield draft strings while accumulating no extra queue. On completion, produce `GeneratedTurnText`
with validated dialogue, segments, snapshot, state version, and telemetry. Preserve the existing
sync `generate()` method for worker rollback.

- [ ] **Step 6: Verify sync regression and commit**

```bash
uv run pytest -q tests/test_async_chapter_model_pipeline.py \
  tests/test_async_chat_generation_dialogue.py \
  tests/test_chat_generation_worker.py
git add src/relationship_quest_chat/application/chapter_generation.py \
  src/relationship_quest_chat/chat_generation_worker/dialogue.py \
  tests/test_async_chapter_model_pipeline.py tests/test_async_chat_generation_dialogue.py
git commit -m "feat: expose async dialogue pipeline events"
```

---

### Task 5: Implement the Request-Coupled Inline Coordinator

**Lane:** Wave 3, application owner.

**Files:**
- Create: `src/relationship_quest_chat/application/inline_generation.py`
- Modify: `src/relationship_quest_chat/application/turn_intake.py`
- Modify: `src/relationship_quest_chat/adapters/http/service.py`
- Create: `tests/test_inline_generation.py`

**Interfaces:**
- Consumes: Task 1 repository transitions, Task 3 capacity/runner, Task 4 pipeline stream.
- Produces: `InlineGenerationService.open()` and `InlineGenerationSession.events()`; all provider work remains coupled to the SSE consumer.

- [ ] **Step 1: Write the state-matrix tests before implementation**

Cover READY replay, active 409, non-retryable failed replay, retryable failed next attempt, different
text conflict, superseded retry, assessment depths 0/1/2, and a capacity rejection that creates no
job/event. Assert replay paths never acquire provider capacity.

- [ ] **Step 2: Write lifecycle and race tests**

With an async fake provider assert:

- accepted is first, draft sequence starts at zero, and output-ready is terminal;
- draft calls neither repository event append nor draft publisher;
- no repository call is outstanding while the fake provider is blocked;
- one pending `anext` task provides backpressure and no queue grows;
- provider silence yields an SSE comment heartbeat and a short lease renewal;
- provider completion validates, emits reset on draft/final mismatch, atomically commits, then emits
  sentence/output-ready;
- a retryable provider failure inside the configured request deadline emits
  `draft_reset(GENERATION_RETRY)`, starts a new draft ID at seq 0, and never creates a background
  retry after the client is gone;
- cancellation closes provider and shield-writes retryable `CLIENT_DISCONNECTED` only when no READY
  terminal exists;
- commit-vs-cancel race emits/replays output-ready and never overwrites READY with failed;
- provider 429/5xx/timeout are retryable; permanent 4xx/policy failures are non-retryable;
- a stale heartbeat fence cancels provider without committing dialogue.

- [ ] **Step 3: Run the focused test and confirm failure**

```bash
uv run pytest -q tests/test_inline_generation.py
```

- [ ] **Step 4: Implement pre-slot inspection and post-slot recheck**

`open()` performs a short read for replay/conflict, checks assessment depth, acquires capacity without
a DB lock, then calls `start_generation_attempt`, which repeats every state check transactionally.
If another request wins, release capacity and return replay or the matching error.

- [ ] **Step 5: Implement direct provider-to-SSE iteration**

Use one task for `anext(provider_stream)` and `asyncio.wait` with heartbeat timeout. Split a provider
delta into UTF-8-safe pieces no larger than 7,000 bytes. Each piece becomes:

```python
{
    "generationJobId": job.job_id,
    "turnNo": job.turn_no,
    "attempt": job.attempts,
    "draftId": draft_id,
    "seq": seq,
    "text": piece,
}
```

Do not call `append_generation_event` or `DraftEventPublisher` for these frames.

Keep provider retries inside the same acquired slot and overall provider deadline. Use the selected
model config's bounded retry count. When a retry follows any emitted draft, send a matching
`GENERATION_RETRY` reset before opening a fresh provider iterator and draft ID; when the budget is
exhausted, persist the classified failed terminal.

- [ ] **Step 6: Implement final reconciliation and cleanup**

If concatenated draft differs from validated text, emit `draft_reset` with generation job ID,
turn number, current attempt, discarded ID, and `FINAL_RECONCILIATION`. Commit using
`commit_generation_text`; only after success yield its sentence events and output-ready. On ambiguous DB exception, call
`generation_terminal_event`; READY wins, otherwise persist a retryable `COMMIT_STATUS_UNKNOWN`.

In `finally`, cancel/close provider and release capacity. Run failure cleanup with `asyncio.shield`
and a five-second bound. Cleanup first rechecks terminal so a post-commit disconnect is a no-op.

- [ ] **Step 7: Verify and commit**

```bash
uv run pytest -q tests/test_inline_generation.py
git add src/relationship_quest_chat/application/inline_generation.py \
  src/relationship_quest_chat/application/turn_intake.py \
  src/relationship_quest_chat/adapters/http/service.py tests/test_inline_generation.py
git commit -m "feat: generate dialogue inside SSE requests"
```

---

### Task 6: Route Inline SSE Directly and Make Replay Attempt-Aware

**Lane:** Wave 4, HTTP owner.

**Files:**
- Modify: `src/relationship_quest_chat/adapters/http/app.py`
- Modify: `src/relationship_quest_chat/adapters/http/generation_sse.py`
- Modify: `src/relationship_quest_chat/adapters/http/draft_stream.py`
- Test: `tests/test_async_turn_output_api.py`
- Test: `tests/test_poc_api_app.py`
- Test: `tests/test_poc_api_internal_auth.py`

**Interfaces:**
- Consumes: Task 5 inline session and existing worker draft subscription.
- Produces: pre-response inline admission, direct async stream, attempt-aware durable replay, and unchanged worker-mode stream.

- [ ] **Step 1: Write failing HTTP contract tests**

Assert:

- inline capacity/assessment/active errors are JSON 429/409 before SSE 200 and carry Retry-After;
- inline success emits accepted/draft/sentence/output-ready in order and closes at text terminal;
- output-ready replays when `turn_outputs` is absent;
- same-ID READY/non-retryable replay emits the current attempt's accepted followed by its terminal,
  without acquiring capacity or calling the provider;
- current attempt N ignores terminal events from N-1 while preserving durable cursor order;
- inline draft never touches `_draft_stream_hub`, PostgreSQL publisher, or event polling;
- worker mode still subscribes before enqueue and uses the existing hub/listener path;
- GET returns the current attempt terminal and later audio/video events remain available to consumers;
- malformed Last-Event-ID behavior and internal auth stay unchanged.

- [ ] **Step 2: Run focused API tests**

```bash
uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_app.py \
  tests/test_poc_api_internal_auth.py
```

- [ ] **Step 3: Wire lifespan-owned resources**

Create capacity, bounded runner, and inline service during app lifespan. Start the PostgreSQL draft
hub only as a worker-mode rollback dependency; keep it ready when worker mode is selected. On
shutdown, stop new admission, allow the server grace period to drain, close active inline sessions,
then close the bounded runner and database resources.

- [ ] **Step 4: Split the stream route by stored attempt mode**

For new attempts, read `settings.generation_execution_mode`. Worker mode uses current
`live_generation_stream`; inline mode calls `InlineGenerationService.open()` before constructing
`StreamingResponse`. READY and non-retryable failed replay skip both paths. Once accepted, use the
job's stored mode even if the environment changes.

- [ ] **Step 5: Add attempt to every frame and closure predicate**

`generation_event_payload`, `draft_event_frame`, `stream_gap_frame`, and terminal closure checks must
carry/compare the current attempt. Durable replay may send current accepted/sentence/terminal only;
audio/video after text terminal remain GET-visible but do not reopen POST.

- [ ] **Step 6: Verify and commit**

```bash
uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_app.py \
  tests/test_poc_api_internal_auth.py
git add src/relationship_quest_chat/adapters/http/app.py \
  src/relationship_quest_chat/adapters/http/generation_sse.py \
  src/relationship_quest_chat/adapters/http/draft_stream.py \
  tests/test_async_turn_output_api.py tests/test_poc_api_app.py \
  tests/test_poc_api_internal_auth.py
git commit -m "feat: serve direct attempt-aware inline SSE"
```

---

### Task 7: Fence the Existing Generation Worker to Worker Mode

**Lane:** Wave 4, worker compatibility owner.

**Files:**
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py`
- Test: `tests/test_chat_generation_worker.py`
- Test: `tests/test_chat_generation_worker_main.py`
- Test: `tests/test_generation_rollout_fence.py`

**Interfaces:**
- Consumes: worker-only claim and atomic text commit from Task 1.
- Produces: a rollback worker that cannot claim inline rows, uses one attempt fence per logical execution, and hands new presentation work to the outbox.

- [ ] **Step 1: Add regression tests for the rollout fence**

Insert one worker and one inline PENDING/active row; assert only the worker row can be claimed. Assert
claim does not increment public attempt. Assert expired attempt becomes retryable failed and a stale
worker cannot commit. Assert a new worker-generated text reaches READY/output-ready before TTS/media.

- [ ] **Step 2: Preserve legacy in-flight rows**

Add a test for a pre-upgrade `TEXT_COMMITTED` worker row with no presentation job. The generation
worker must finish its old presentation path exactly once. New PENDING rows use
`commit_generation_text` and stop after READY; they never run inline provider code.

- [ ] **Step 3: Run worker tests and confirm old behavior fails**

```bash
uv run pytest -q tests/test_chat_generation_worker.py \
  tests/test_chat_generation_worker_main.py tests/test_generation_rollout_fence.py
```

- [ ] **Step 4: Change claim and processing branches**

Filter SQL and in-memory claim by `execution_mode=worker`. Do not increment `attempts` on claim.
For fresh text work, keep sync `PipelineTextGenerator.generate` and draft PostgreSQL publication,
then use the same atomic text commit as inline and return. Retain the old `TEXT_COMMITTED` branch
only to drain rows created by the earlier release.

- [ ] **Step 5: Verify worker rollback and commit**

```bash
uv run pytest -q tests/test_chat_generation_worker.py \
  tests/test_chat_generation_worker_main.py tests/test_generation_rollout_fence.py
git add src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  src/relationship_quest_chat/adapters/storage/postgres/repository.py \
  src/relationship_quest_chat/adapters/storage/in_memory.py \
  tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py \
  tests/test_generation_rollout_fence.py
git commit -m "feat: fence generation worker execution mode"
```

---

### Task 8: Move TTS and Video Projection to a Presentation Worker

**Lane:** Wave 5, presentation owner.

**Files:**
- Create: `src/relationship_quest_chat/presentation_worker/__init__.py`
- Create: `src/relationship_quest_chat/presentation_worker/loop.py`
- Create: `src/relationship_quest_chat/presentation_worker/__main__.py`
- Create: `tests/test_presentation_worker.py`
- Create: `tests/test_presentation_worker_main.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `pyproject.toml`
- Modify: `compose.yaml`
- Modify: `compose.local.yaml`

**Interfaces:**
- Consumes: committed `PresentationJob`, existing `TtsClient`, `VoiceChannel`, `MediaClient`, `tts_idempotency_key`, and repository outbox methods.
- Produces: `relationship-quest-presentation-worker`, idempotent `turn_outputs`, and durable audio/video events that never alter READY text.

- [ ] **Step 1: Port behavior tests before moving code**

Copy the relevant expectations from generation-worker tests into presentation-worker tests. Cover
sentence ordering, utterance mode, live `tts_client_id`, downstream idempotency keys, media fallback,
lease heartbeat, bounded retries, permanent failure, reclaim, and text-only beta. Assert duplicate
claims do not speak or render twice and presentation failure leaves generation READY.

- [ ] **Step 2: Run tests and confirm missing worker**

```bash
uv run pytest -q tests/test_presentation_worker.py tests/test_presentation_worker_main.py
```

- [ ] **Step 3: Extract presentation without changing semantics**

Move TTS/voice/media methods from `GenerationWorker` into `PresentationWorker`. The worker claims
only presentation jobs, renews `claim_version`, uses committed segments, and calls
`complete_presentation`. Apply the existing downstream `tts_idempotency_key`; do not use draft or
provider text. Live voice retries must stop after the configured short timeout/TTL.

- [ ] **Step 4: Add process entry point and compose service**

Add:

```toml
relationship-quest-presentation-worker = "relationship_quest_chat.presentation_worker.__main__:main"
```

Add `chat-presentation-worker` beside current workers, using the runtime environment, generation
resource box, 90-second stop grace, and `--check` health command. Do not remove
`chat-generation-worker`.

- [ ] **Step 5: Run presentation and generation regressions**

```bash
uv run pytest -q tests/test_presentation_worker.py tests/test_presentation_worker_main.py \
  tests/test_chat_generation_worker.py tests/test_chat_generation_worker_main.py
```

- [ ] **Step 6: Commit**

```bash
git add src/relationship_quest_chat/presentation_worker \
  src/relationship_quest_chat/chat_generation_worker/loop.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  tests/test_presentation_worker.py tests/test_presentation_worker_main.py \
  pyproject.toml compose.yaml compose.local.yaml
git commit -m "feat: process committed turn presentation asynchronously"
```

---

### Task 9: Integrate Both Modes, Operations, and Documentation

**Lane:** Final integration, after Tasks 6–8.

**Files:**
- Modify: `README.md`
- Modify: `docs/deployment/platform-api-chat-contract.md`
- Modify: `scripts/chat_compose_smoke.sh`
- Modify: `src/relationship_quest_chat/operations/snapshot.py`
- Test: `tests/test_chat_svc_contract_docs.py`
- Test: `tests/test_async_turn_output_api.py`
- Test: `tests/test_turn_output_repository_postgres.py`
- Test: `tests/test_poc_api_app.py`

**Interfaces:**
- Consumes: all previous tasks.
- Produces: one documented dual-mode release with operational visibility and full test evidence.

- [ ] **Step 1: Add cross-component integration tests**

Using PostgreSQL plus an async fake provider, prove:

```text
inline: accepted -> draft* -> sentence* -> output_ready -> later audio/video
worker: accepted -> PostgreSQL draft* -> sentence* -> output_ready -> later audio/video
```

Assert inline draft creates no generation event/NOTIFY, API polling is absent during live inline,
DB connections are returned while provider is blocked, same-ID retry commits once, current-attempt
replay wins a commit race, and assessment depth 2 rejects before capacity.
Retain the existing finalize/settlement barrier test and prove finalization still waits for every
assessment through the committed turn even though normal dialogue allows backlog depth 1.

- [ ] **Step 2: Update operations snapshot without text payloads**

Expose execution-mode counts, retry failures, assessment depth, presentation pending/failed/oldest
age, and process-local inline active/waiter/rejection counters. Keep run/job/attempt IDs only in
structured logs; never log message, draft, committed dialogue, provider body, or token.

- [ ] **Step 3: Document contract and environment**

Document exact SSE payloads, output-ready text semantics, absent immediate `turn_outputs`, busy error
codes, process-local bounds, mode flag, worker rollback, presentation worker, and the fact that this
phase has no load-capacity claim. Update compose smoke to start the presentation worker.

- [ ] **Step 4: Run focused integration and static checks**

```bash
uv run pytest -q tests/test_async_turn_output_api.py \
  tests/test_turn_output_repository_postgres.py tests/test_poc_api_app.py \
  tests/test_chat_svc_contract_docs.py
uv run ruff check src tests
uv run python -m compileall -q src
uv run alembic heads
```

- [ ] **Step 5: Run the full non-load gate**

```bash
scripts/gate_all.sh
scripts/gate_postgres.sh
```

Expected: both exit zero. Do not run `chat_load_smoke.py` in this phase.

- [ ] **Step 6: Commit integration**

```bash
git add README.md docs/deployment/platform-api-chat-contract.md \
  scripts/chat_compose_smoke.sh src/relationship_quest_chat/operations/snapshot.py \
  tests/test_chat_svc_contract_docs.py tests/test_async_turn_output_api.py \
  tests/test_turn_output_repository_postgres.py tests/test_poc_api_app.py
git commit -m "docs: finalize dual-mode inline generation"
```

---

## Final Verification

- [ ] `generation_jobs` old rows are worker-mode and new attempts start at 1.
- [ ] Worker claims cannot see inline rows and claims do not mutate public attempt.
- [ ] Provider async iteration is cancellable and never runs in a thread.
- [ ] Inline draft bypasses PostgreSQL publisher, durable events, and TTS/video.
- [ ] No DB connection is held while provider or downstream is awaited.
- [ ] Final text transaction atomically writes dialogue, READY, terminal events, and both outboxes.
- [ ] READY replay works without `turn_outputs`.
- [ ] Disconnect cleanup cannot overwrite a committed READY result.
- [ ] Assessment depth 0–1 passes and depth 2 rejects with Retry-After.
- [ ] Presentation failure does not undo text and does not duplicate voice.
- [ ] Worker flag rollback passes with the same public contract.
- [ ] Full fast and PostgreSQL gates pass; no load test was run.
