# Inline SSE Generation Cross-Repository Rollout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy the compatible schema, dual-mode chat-svc, thin API relay, and terminal-aware iOS client in an order that keeps the worker path available, then prove the inline path with one real-provider turn before enabling it for new attempts.

**Architecture:** PostgreSQL compatibility migrations land first. chat-svc then runs both execution modes while `GENERATION_EXECUTION_MODE=worker`; API Server normalizes both worker and inline streams; iOS consumes the mode-neutral public contract. A single-user smoke verifies the full iOS → API Server → chat-svc → Gemini → presentation path before the environment flag admits inline attempts. Rollback changes only the new-attempt execution flag and never deletes the worker, draft listener, or durable replay path.

**Tech Stack:** Alembic, PostgreSQL, Docker Compose-compatible deployment manifests, Python 3.12/uv, FastAPI, Xcode 26.5, Swift/XCTest, Gemini native async streaming.

**Spec:** `docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`

## Global Constraints

- Execute the chat-svc plan, API Server plan, and iOS plan before starting this rollout plan.
- Do not run a concurrency or load test in this phase, and do not claim a supported concurrent-user count from the smoke result.
- Keep API Server `CHAT_STREAM_ENABLED=false` until its migration and mode-aware relay are deployed.
- Keep chat-svc `GENERATION_EXECUTION_MODE=worker` until the worker mode filter, inline coordinator, and both migrations are deployed.
- Existing `generation_jobs` rows must be backfilled to `worker` before any inline attempt can be admitted.
- Never enable inline while any deployed generation worker can claim rows without filtering `execution_mode='worker'`.
- Do not delete or scale to zero the generation worker, PostgreSQL draft publisher/listener, synchronous provider capability, or durable GET replay during this rollout.
- Treat `output_ready` as text commit only. Assessment, audio, video, and `turn_outputs` may legitimately lag.
- Use one test member and one delegated character for real-provider smoke. Do not include user text, generated text, provider response bodies, or tokens in evidence logs.
- A failed smoke blocks inline enablement; it does not trigger ad-hoc schema or data repair in production.
- Run repository verification from each repository's documented working directory.

## Dependency Graph

```text
chat-svc plan Task 1 migration ----+
API Server plan Task 1 migration --+--> Task 1: migrate with flags off
                                    |
chat-svc dual-mode implementation -+--> Task 2: deploy chat-svc in worker mode
                                    |
API relay implementation ----------+--> Task 3: deploy API Server
                                    |
iOS implementation ----------------+--> Task 4: distribute iOS
                                    |
                                    +--> Task 5: one-user real-provider smoke
                                             |
                                             +--> Task 6: enable inline or roll back
```

The repository plans may be implemented in parallel only where their dependency graphs allow it.
This rollout remains sequential because every stage establishes a compatibility boundary for the
next stage.

---

### Task 1: Record Release Inputs and Apply Compatible Migrations

**Lane:** Operations, sequential.

**Files:**
- Create: `docs/operations/inline-sse-generation-rollout.md`
- Reference: `migrations/versions/0016_inline_generation.py`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/alembic/versions/032_chat_stream_attempt.py`

**Interfaces:**
- Consumes: immutable chat-svc image digest, API Server image digest, iOS build number, chat-svc migration DSN, API Server migration DSN.
- Produces: a release record with migration heads, feature-flag baseline, deploy order, smoke identity, and rollback owner.

- [ ] **Step 1: Write the rollout record before changing runtime state**

Create `docs/operations/inline-sse-generation-rollout.md` with this exact checklist and fill it from
the release artifacts, not from mutable branch names:

```markdown
# Inline SSE Generation Rollout Record

- chat-svc image digest:
- API Server image digest:
- iOS build number:
- chat-svc Alembic head: 0016_inline_generation
- API Server Alembic head: 032_chat_stream_attempt
- initial GENERATION_EXECUTION_MODE: worker
- initial CHAT_STREAM_ENABLED: false
- smoke member ID:
- smoke character reference:
- rollout operator:
- rollback operator:
- started at UTC:
- completed at UTC:
- outcome: pending
```

The values after each colon are operational evidence fields. Do not commit credentials, database
URLs, access tokens, message text, or generated text.

- [ ] **Step 2: Confirm both migration graphs have one expected head**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
uv run alembic heads

cd /Users/johnhuh619/projects/api-server/backend2
uv run alembic heads
```

Expected: chat-svc reports only `0016_inline_generation`; API Server reports only
`032_chat_stream_attempt`.

- [ ] **Step 3: Apply the chat-svc migration while inline is disabled**

Set the deployed chat-svc environment to:

```dotenv
GENERATION_EXECUTION_MODE=worker
```

Run the deployment platform's existing one-shot equivalent of:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
uv run alembic upgrade head
uv run alembic current
```

Expected: current revision is `0016_inline_generation`. Query the migrated database with the
runtime repository contract test or migration verification command from the chat-svc plan and
confirm every pre-existing `generation_jobs.execution_mode` is `worker` and no row is null.

- [ ] **Step 4: Apply the API Server migration while public admission is disabled**

Set the deployed API Server environment to:

```dotenv
CHAT_STREAM_ENABLED=false
```

Run the deployment platform's existing one-shot equivalent of:

```bash
cd /Users/johnhuh619/projects/api-server/backend2
uv run alembic upgrade head
uv run alembic current
```

Expected: current revision is `032_chat_stream_attempt`; existing ledger rows remain readable and
their newly added attempt/mode/failure columns satisfy the migration defaults.

- [ ] **Step 5: Commit only the rollout record skeleton**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: start inline SSE rollout record"
```

---

### Task 2: Deploy chat-svc Dual Mode with Worker Selected

**Lane:** chat-svc deployment, sequential after Task 1.

**Files:**
- Reference: `compose.yaml`
- Reference: `compose.local.yaml`
- Reference: `src/relationship_quest_chat/config.py`
- Reference: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Reference: `src/relationship_quest_chat/adapters/http/app.py`

**Interfaces:**
- Consumes: schema revision `0016_inline_generation` and the verified dual-mode chat-svc image.
- Produces: a healthy chat API, assessment worker, generation worker restricted to worker jobs, and presentation worker while all new attempts still use worker mode.

- [ ] **Step 1: Run the release gates against the exact image source revision**

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
uv sync --frozen
scripts/gate_all.sh
scripts/gate_postgres.sh
```

Expected: both gates exit zero. The PostgreSQL gate includes the migration round trip, worker mode
claim fence, inline admission contract, final atomic commit, and presentation outbox tests.

- [ ] **Step 2: Deploy all chat-svc processes with worker mode fixed**

Use these initial runtime values per chat API process:

```dotenv
GENERATION_EXECUTION_MODE=worker
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25
```

Deploy `chat-api`, `chat-worker`, `chat-generation-worker`, and `chat-presentation-worker` from the
same image digest. Do not infer support for eight provider calls unless provider quota and process
count permit it; lower the process-local in-flight value when the provider budget is smaller.

- [ ] **Step 3: Verify the worker filter before admitting any inline row**

Run the deployed health checks and one worker-mode contract turn. Confirm its accepted event has:

```json
{
  "executionMode": "worker",
  "attempt": 1
}
```

Confirm the generation worker claims and completes that row. Confirm the inline coordinator active
and waiter gauges stay at zero.

- [ ] **Step 4: Verify presentation lag does not change text terminal semantics**

For the same contract turn, confirm the durable order is:

```text
accepted -> sentence* -> output_ready -> audio/video when available
```

Accept a short interval in which `generation_jobs.status=READY` and no `turn_outputs` projection
exists. Confirm the presentation worker eventually handles its outbox row without altering the
committed dialogue or emitting a second text terminal.

- [ ] **Step 5: Record the deployed image digest and worker-mode check**

Update `docs/operations/inline-sse-generation-rollout.md` with the immutable image digest and a
redacted timestamped result. Commit:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: record dual-mode chat deployment"
```

---

### Task 3: Deploy the Mode-Aware API Server Relay

**Lane:** API Server deployment, sequential after Task 2.

**Files:**
- Reference: `/Users/johnhuh619/projects/api-server/backend2/app/api/routes/conversation_stream.py`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/sse.py`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/persistence.py`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/recovery.py`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/docker-compose.yml`

**Interfaces:**
- Consumes: both worker-mode and inline-mode chat-svc SSE contracts.
- Produces: a public relay that writes the platform ledger only at accepted/terminal boundaries, closes inline upstreams on disconnect, and retains background recovery only for worker attempts.

- [ ] **Step 1: Run the API Server focused and full gates**

```bash
cd /Users/johnhuh619/projects/api-server/backend2
uv sync --frozen
uv run pytest -q tests/test_chat_stream_sse.py tests/test_chat_stream_ledger.py \
  tests/test_chat_stream_persistence.py tests/test_chat_stream_upstream.py \
  tests/test_chat_stream_recovery.py tests/test_conversation_stream_api.py \
  tests/test_conversation_stream_integration.py
uv run pytest -q
uv run python -m compileall -q app
uv run alembic heads
```

Expected: all tests pass and the only migration head is `032_chat_stream_attempt`.

- [ ] **Step 2: Deploy with current connection bounds and admission still disabled**

Use:

```dotenv
CHAT_STREAM_ENABLED=false
CHAT_STREAM_MAX_FRAME_BYTES=262144
CHAT_STREAM_MAX_CONCURRENT_STREAMS=100
CHAT_STREAM_MAX_CONCURRENT_RECOVERIES=20
CHAT_STREAM_HTTP_MAX_CONNECTIONS=120
CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=20
```

The numeric values are process-local safety bounds, not a capacity claim. Keep proxy buffering,
response transformation, and compression disabled for `text/event-stream`.

- [ ] **Step 3: Verify an existing worker-mode turn through the new relay**

Temporarily use the existing authenticated test-member gate for one worker-mode stream. Confirm:

- `X-Chat-Turn-Id` is returned after platform admission.
- public frames contain only the documented event fields and omit `runId` and unexpected fields.
- accepted carries `executionMode=worker` and its attempt.
- draft and sentence relay does not increment per-frame ledger-write metrics.
- output-ready persists conversation history once and closes the POST stream.
- a deliberate downstream disconnect schedules worker-mode recovery.

Return public admission to its release baseline after this check.

- [ ] **Step 4: Record the API image digest and worker compatibility result**

Update the shared rollout record and commit it in the chat-svc documentation repository:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: record mode-aware API deployment"
```

---

### Task 4: Build and Distribute the Terminal-Aware iOS Client

**Lane:** iOS release, sequential after Task 3.

**Files:**
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabs/Services/ConversationStreamAPI.swift`
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabs/Services/ConversationTurnStream.swift`
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabs/Views/ChatViews.swift`
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabs/Views/VideoCallView.swift`
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabsTests/ConversationSSEDecoderTests.swift`
- Reference: `/Users/johnhuh619/projects/frontend/IOS/dokilabsTests/ConversationTurnStreamTests.swift`

**Interfaces:**
- Consumes: the mode-neutral public accepted/draft/sentence/output-ready/failed SSE contract and `X-Chat-Turn-Id`.
- Produces: a client that commits UI only on output-ready, preserves one client message ID through recovery/retry, and never speaks provisional draft text.

- [ ] **Step 1: Run the iOS unit tests and unsigned simulator build**

```bash
cd /Users/johnhuh619/projects/frontend
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' test
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -sdk iphonesimulator -configuration Debug CODE_SIGNING_ALLOWED=NO build
```

Expected: decoder/state-machine tests pass and the app build succeeds. If the named simulator is
not installed, select one exact iPhone destination from `xcodebuild -showdestinations` and record
that destination in the release evidence rather than silently skipping tests.

- [ ] **Step 2: Run a worker-mode device or simulator compatibility turn**

Confirm Chat and VideoCall both:

- create one stable `client_message_id` per send;
- render draft provisionally and replace it with output-ready segments;
- do not treat EOF without terminal as success;
- do not route 409/429/503 into legacy JSON fallback;
- never call `/speak` from `draft_delta` or `output_ready` handling;
- accept delayed server-owned voice after text output-ready.

- [ ] **Step 3: Distribute the verified build to the one-user canary group**

Record the immutable build number in `docs/operations/inline-sse-generation-rollout.md`. Do not
enable inline yet. Commit the evidence update:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: record terminal-aware iOS build"
```

---

### Task 5: Run the Single-User Real-Provider Smoke

**Lane:** Canary, sequential after Task 4.

**Files:**
- Modify: `docs/operations/inline-sse-generation-rollout.md`
- Reference: `scripts/chat_provider_canary.py`
- Reference: `scripts/chat_stream_canary.py`

**Interfaces:**
- Consumes: one canary iOS build, one authenticated test member, one delegated character, real Gemini credentials, and a live voice channel when VideoCall is checked.
- Produces: redacted pass/fail evidence for worker baseline, inline success, disconnect/retry, presentation, and flag rollback.

- [ ] **Step 1: Capture the worker-mode baseline**

With `GENERATION_EXECUTION_MODE=worker`, send one short turn from the canary iOS build. Record only:

```text
public turn ID
generation job ID
attempt
execution mode
accepted timestamp
first draft timestamp
output_ready timestamp
voice-start timestamp when applicable
terminal status
```

Expected: one output-ready, one committed user/character turn, and at most one server-owned voice
dispatch. Do not record message or generated text.

- [ ] **Step 2: Enable inline only for the bounded canary environment**

Change:

```dotenv
GENERATION_EXECUTION_MODE=inline
```

Keep API Server edge limits unchanged. Confirm readiness before sending a new attempt; attempts that
already started retain their recorded mode.

- [ ] **Step 3: Verify one successful inline Chat turn**

Send one new message from the Chat screen and assert:

- accepted says `executionMode=inline` and `attempt=1`;
- first draft arrives without a generation-worker claim and without PostgreSQL draft publication;
- draft is provisional and not stored in API Server history;
- output-ready arrives immediately after the atomic text commit;
- assessment and presentation may still be pending at output-ready;
- API Server platform history is inserted exactly once at terminal;
- POST closes after the text terminal.

- [ ] **Step 4: Verify one successful inline VideoCall turn**

Send one new message with a live `tts_client_id` and assert:

- draft text is displayed but iOS does not call `/speak`;
- the presentation worker reads committed segments only;
- the live channel receives the committed utterance no more than once;
- voice lag or failure does not change the READY text turn;
- follow-up media selection remains independent of the closed POST SSE.

- [ ] **Step 5: Verify pre-commit disconnect and same-ID recovery**

Start a new inline turn, note its public turn ID and client message ID in secure local test tooling,
then close the client before output-ready. Assert:

- API Server closes the chat-svc upstream and does not retain inline background recovery;
- chat-svc closes the provider iterator and records retryable `CLIENT_DISCONNECTED` when not already committed;
- no dialogue, assessment job, or presentation job was committed for that failed attempt;
- iOS removes provisional draft;
- retry uses the same client message ID, opens the next attempt, and commits exactly one turn.

If commit won the race, the valid alternative is one READY turn replayed by GET or same-ID POST;
there must never be both READY and a later client-disconnected terminal for the same current attempt.

- [ ] **Step 6: Verify the worker rollback flag while keeping deployed code unchanged**

Set:

```dotenv
GENERATION_EXECUTION_MODE=worker
```

Send one new canary turn and confirm accepted reports worker mode and the existing generation worker
completes it. Confirm already READY inline turns still replay and presentation processing continues.

- [ ] **Step 7: Record a redacted smoke result**

Append a table to the rollout record with `PASS` or `FAIL` for worker baseline, inline Chat,
inline VideoCall, disconnect/retry, and worker rollback. Include only safe identifiers and timings.
Set `outcome: passed` only when all five rows pass.

Commit:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: record inline SSE provider smoke"
```

---

### Task 6: Enable New Inline Attempts or Execute the Flag Rollback

**Lane:** Release decision, sequential after Task 5.

**Files:**
- Modify: `docs/operations/inline-sse-generation-rollout.md`
- Reference: `compose.yaml`
- Reference: `/Users/johnhuh619/projects/api-server/backend2/docker-compose.yml`

**Interfaces:**
- Consumes: a fully passed Task 5 record and live safety metrics.
- Produces: either bounded inline admission for new attempts or a verified worker-mode rollback with no schema reversal.

- [ ] **Step 1: Check the enablement gate**

Inline may be enabled only when all statements are true:

```text
both migration heads are current
all generation workers filter execution_mode=worker
chat-svc and API Server full test gates passed
iOS canary build is distributed
worker compatibility turn passed
inline Chat and VideoCall turns passed
disconnect/retry passed
worker rollback turn passed
provider 429 and application error rates are within the existing canary budget
assessment and presentation oldest-job ages are not increasing without bound
```

Any false statement selects the rollback branch in Step 3.

- [ ] **Step 2: Enable inline for new attempts in the approved bounded environment**

Set:

```dotenv
CHAT_STREAM_ENABLED=true
GENERATION_EXECUTION_MODE=inline
```

Retain the initial process-local defaults of 8 in-flight, 16 waiters, and 250 ms wait only when they
fit the provider quota. Observe active, waiter, admission rejection, provider 429, TTFT, cancellation,
assessment depth, and presentation age. Busy 409/429/503 responses are controlled outcomes and must
preserve `Retry-After`; they are not grounds for bypassing SSE with the legacy JSON route.

- [ ] **Step 3: Use flag rollback on any correctness or stability failure**

Set:

```dotenv
GENERATION_EXECUTION_MODE=worker
```

If public stream admission itself is unsafe, also set:

```dotenv
CHAT_STREAM_ENABLED=false
```

Do not downgrade either database, delete inline rows, or remove presentation jobs. New attempts use
the worker path; active attempts retain their recorded mode; READY replay and postprocessing remain
mode-neutral.

- [ ] **Step 4: Close the rollout record**

Record final flags, UTC completion time, outcome, and any rollback reason using stable error codes
without text payloads. Commit:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat
git add docs/operations/inline-sse-generation-rollout.md
git commit -m "docs: close inline SSE rollout record"
```

- [ ] **Step 5: State the deliberately deferred validation**

Add this exact note to the completed record:

```text
This rollout proves contract correctness and one-user real-provider behavior only. It does not
establish 100-concurrent-user support, p95 latency, fleet-wide provider fairness, or saturation
limits. Those require a separate load-test phase after inline operation is stable.
```

---

## Final Verification

- [ ] Confirm the three implementation plans are complete and their full test suites pass.
- [ ] Confirm migrations were applied before inline enablement and were not rolled back.
- [ ] Confirm worker mode still accepts and completes a new turn.
- [ ] Confirm inline mode never sends draft through PostgreSQL transport or iOS `/speak`.
- [ ] Confirm API Server writes no ledger transaction for draft or sentence frames.
- [ ] Confirm output-ready precedes assessment/presentation completion and still replays exactly once.
- [ ] Confirm no load test or unsupported concurrency claim was added to the rollout evidence.
- [ ] Run `git diff --check` in all three repositories.
