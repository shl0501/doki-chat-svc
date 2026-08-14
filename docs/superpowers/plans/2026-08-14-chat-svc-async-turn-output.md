# chat-svc Async Turn Output Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace synchronous character-message generation with a durable generation job that orchestrates text, TTS, media fallback, and replayable final turn-output events.

**Architecture:** `POST /messages` writes the user input and one durable generation job, then returns `202`. A dedicated generation worker claims jobs through PostgreSQL lease/`SKIP LOCKED`, calls injected text/TTS/media adapters outside transactions, persists a final output record and append-only event, then exposes it through cursor-resumable SSE. The first implementation supplies deterministic local adapters behind ports; live HTTP adapters are a separately owned integration once tts-svc/media-svc publish their endpoint contract.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL, pytest, Docker Compose.

## Global Constraints

- Preserve PostgreSQL as the canonical state; Redis is not introduced by this plan.
- A run has at most one active generation job; input and finalize reject while it is active.
- No LLM, TTS, or media request runs inside a database transaction or the user HTTP request.
- Use durable SSE IDs and `Last-Event-ID` replay; an event log is the SSE source of truth.
- `tts-svc` failure becomes text fallback and `media-svc` failure becomes static-preset fallback after bounded retries.
- chat-svc owns output readiness; Platform API only authenticates, proxies, and delivers the completed turn output.
- Live TTS/media HTTP protocol implementation is excluded until their owners agree the request/completion contract; ports and deterministic adapters are included now.

---

## File structure

- Create `src/relationship_quest_chat/domain/turn_output.py`: immutable job/event/output models and states.
- Create `src/relationship_quest_chat/ports/turn_output.py`: text, TTS, media adapter protocols.
- Modify `src/relationship_quest_chat/adapters/storage/postgres/schema.py` and add migration `migrations/versions/0008_async_turn_output.py`: durable jobs, outputs, and events.
- Modify `src/relationship_quest_chat/ports/split_run_repository.py`, Postgres and in-memory repositories: enqueue, lease, completion, event replay operations.
- Create `src/relationship_quest_chat/chat_generation_worker/loop.py` and `__main__.py`: job-draining coordinator.
- Modify `src/relationship_quest_chat/poc_api/service.py` and `app.py`: 202 acceptance, active-job protection, state retrieval, and SSE endpoint.
- Modify `compose.yaml`, `compose.local.yaml`, `pyproject.toml`: generation-worker executable/service.
- Create focused tests under `tests/test_turn_output_*.py` and update API/auth contract tests.

### Task 1: Define durable turn-output domain and adapter boundaries

**Files:**
- Create: `src/relationship_quest_chat/domain/turn_output.py`
- Create: `src/relationship_quest_chat/ports/turn_output.py`
- Test: `tests/test_turn_output_domain.py`

**Interfaces:**
- Produces `GenerationStatus`, `GenerationJob`, `TurnOutput`, `TurnOutputEvent`, `TextGenerator`, `TtsClient`, and `MediaClient`.
- `TtsClient.synthesize(segment_id: str, text: str) -> AudioResult`; `MediaClient.render_turn(run_id: str, turn_no: int, preset_id: str, audio_refs: tuple[str, ...]) -> VideoResult`.

- [ ] **Step 1: Write failing domain tests**

  ```python
  def test_ready_output_keeps_text_when_audio_and_video_fallback() -> None:
      output = TurnOutput.ready(
          run_id="run_1", turn_no=1, segments=(TextSegment("s1", "안녕"),),
          audio_refs=(None,), preset_ref="preset/cafe", video_ref=None,
      )
      assert output.audio_fallback is True
      assert output.presentation_ref == "preset/cafe"
  ```

- [ ] **Step 2: Run the focused test and verify it fails**

  Run: `uv run pytest -q tests/test_turn_output_domain.py`

  Expected: import failure because the domain module is absent.

- [ ] **Step 3: Implement immutable models and protocols**

  Use literal states `PENDING`, `GENERATING_TEXT`, `PREPARING_TURN_OUTPUT`, `READY`, `FAILED`. Make `TurnOutput.ready()` reject empty text segments and require either `video_ref` or `preset_ref`.

- [ ] **Step 4: Run the focused test and verify it passes**

  Run: `uv run pytest -q tests/test_turn_output_domain.py`

  Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add src/relationship_quest_chat/domain/turn_output.py src/relationship_quest_chat/ports/turn_output.py tests/test_turn_output_domain.py
  git commit -m "feat: define turn output domain"
  ```

### Task 2: Persist and lease generation jobs plus replayable events

**Files:**
- Create: `migrations/versions/0008_async_turn_output.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/schema.py`
- Modify: `src/relationship_quest_chat/ports/split_run_repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py`
- Modify: `src/relationship_quest_chat/adapters/storage/split_in_memory.py`
- Test: `tests/test_turn_output_repository_contract.py`
- Test: `tests/test_turn_output_repository_postgres.py`

**Interfaces:**
- Consumes `GenerationJob` and `TurnOutputEvent` from Task 1.
- Produces repository operations `enqueue_generation`, `claim_generation_jobs`, `complete_generation`, `fail_generation`, `recover_expired_generation_leases`, and `generation_events_after`.

- [ ] **Step 1: Write failing repository contract tests**

  ```python
  def test_same_client_message_id_returns_one_generation_job(repository) -> None:
      first = repository.enqueue_generation("run_1", "m_1", "hello")
      second = repository.enqueue_generation("run_1", "m_1", "hello")
      assert second.job_id == first.job_id

  def test_active_generation_blocks_a_different_message(repository) -> None:
      repository.enqueue_generation("run_1", "m_1", "hello")
      with pytest.raises(GenerationInProgress):
          repository.enqueue_generation("run_1", "m_2", "again")
  ```

- [ ] **Step 2: Run contract tests and verify they fail**

  Run: `uv run pytest -q tests/test_turn_output_repository_contract.py`

  Expected: missing repository methods/types.

- [ ] **Step 3: Add schema, migration, and repository implementation**

  Create `generation_jobs`, `turn_outputs`, and append-only `generation_events`. Use `(run_id, client_message_id)` uniqueness, a partial unique active-job index per run, DB-clock lease recovery, and `FOR UPDATE SKIP LOCKED`. Store SSE `event_id` as the primary cursor and return events strictly after a supplied cursor.

- [ ] **Step 4: Run in-memory and PostgreSQL contract suites**

  Run:

  ```bash
  uv run pytest -q tests/test_turn_output_repository_contract.py
  uv run pytest -q tests/test_turn_output_repository_postgres.py
  ```

  Expected: PASS for idempotency, active-job exclusion, lease recovery, and ordered replay.

- [ ] **Step 5: Commit**

  ```bash
  git add migrations/versions/0008_async_turn_output.py src/relationship_quest_chat/adapters/storage src/relationship_quest_chat/ports/split_run_repository.py tests/test_turn_output_repository_contract.py tests/test_turn_output_repository_postgres.py
  git commit -m "feat: persist async generation jobs"
  ```

### Task 3: Run generation orchestration outside request and transaction lifetimes

**Files:**
- Create: `src/relationship_quest_chat/chat_generation_worker/loop.py`
- Create: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `pyproject.toml`
- Test: `tests/test_chat_generation_worker.py`

**Interfaces:**
- Consumes Task 1 ports and Task 2 repository operations.
- Produces a `GenerationWorker.run_once()` job drain and the `relationship-quest-generation-worker` executable.

- [ ] **Step 1: Write failing orchestration tests**

  ```python
  def test_worker_persists_ready_output_after_text_tts_and_media() -> None:
      worker = GenerationWorker(repository, text=FakeText(("첫 문장.",)), tts=FakeTts("audio/1"), media=FakeMedia("video/1"))
      worker.run_once()
      assert repository.events_after("run_1", None)[-1].event_type == "output_ready"

  def test_worker_uses_static_preset_when_media_fails() -> None:
      worker = GenerationWorker(repository, text=FakeText(("첫 문장.",)), tts=FakeTts("audio/1"), media=FailingMedia())
      worker.run_once()
      assert repository.output_for("run_1").preset_ref == "preset/cafe"
  ```

- [ ] **Step 2: Run focused worker tests and verify they fail**

  Run: `uv run pytest -q tests/test_chat_generation_worker.py`

  Expected: import failure for `GenerationWorker`.

- [ ] **Step 3: Implement worker lifecycle**

  Claim one job and obtain canonical dialogue segments. In a short CAS transaction, commit the canonical
  user/character turn to the run transcript and enqueue its assessment job; persist the committed turn
  number on the generation job. Only then call TTS for ordered segments and media with the resolved preset
  and audio refs, write exactly one output/event, and complete the job. A reclaimed `TEXT_COMMITTED` job
  reads the committed turn and resumes presentation without regenerating text or duplicating assessment.
  Retry provider failures with existing lease/backoff policy; after capped TTS/media retries persist
  fallbacks; after capped text generation retries persist `failed` event.

- [ ] **Step 4: Run focused worker tests and verify they pass**

  Run: `uv run pytest -q tests/test_chat_generation_worker.py`

  Expected: PASS.

- [ ] **Step 5: Commit**

  ```bash
  git add src/relationship_quest_chat/chat_generation_worker pyproject.toml tests/test_chat_generation_worker.py
  git commit -m "feat: add async turn generation worker"
  ```

### Task 4: Change chat HTTP contract to accept, replay, and enforce output readiness

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py`
- Modify: `src/relationship_quest_chat/poc_api/app.py`
- Modify: `tests/test_poc_api_internal_auth.py`
- Create: `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes `enqueue_generation`, `generation_events_after`, and active-job status from Task 2.
- Produces `202` message acceptance, `GET /v1/runs/{runId}/events` SSE, `409 GENERATION_IN_PROGRESS`, and run DTO generation status/job ID.

- [ ] **Step 1: Write failing API tests**

  ```python
  def test_message_accepts_without_waiting_for_generation(client, headers) -> None:
      response = client.post("/v1/runs/run_1/messages", json={"userMessage": "안녕", "clientMessageId": "m_1"}, headers=headers)
      assert response.status_code == 202
      assert response.json()["status"] == "GENERATING"

  def test_event_stream_replays_after_last_event_id(client, headers) -> None:
      response = client.get("/v1/runs/run_1/events", headers={**headers, "Last-Event-ID": "3"})
      assert "id: 4" in response.text
      assert "event: output_ready" in response.text

  def test_finalize_is_rejected_until_turn_output_is_ready(client, headers) -> None:
      response = client.post("/v1/runs/run_1/finalize", json={"clientActionId": "f_1"}, headers=headers)
      assert response.status_code == 409
      assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
  ```

- [ ] **Step 2: Run focused API tests and verify they fail**

  Run: `uv run pytest -q tests/test_async_turn_output_api.py`

  Expected: existing synchronous `200` response and missing events route.

- [ ] **Step 3: Implement acceptance and SSE endpoints**

  Keep `clientMessageId`; return the same job for its retry. Replace POST-bound SSE with `GET /events`, set `id` to durable event ID, honour `Last-Event-ID`, and retain authenticated owner checks. Reject message/finalize attempts while the run has an active generation job, including `TEXT_COMMITTED` presentation work. Update Swagger descriptions and the internal API contract document with the breaking 202/SSE contract.

- [ ] **Step 4: Run focused API tests and verify they pass**

  Run: `uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_internal_auth.py`

  Expected: PASS; documentation paths remain public and `/v1/*` stays protected.

- [ ] **Step 5: Commit**

  ```bash
  git add src/relationship_quest_chat/poc_api tests/test_async_turn_output_api.py tests/test_poc_api_internal_auth.py docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html
  git commit -m "feat: accept and stream async turn output"
  ```

### Task 5: Wire the new worker into Docker and verify the local lifecycle

**Files:**
- Modify: `compose.yaml`
- Modify: `compose.local.yaml`
- Modify: `scripts/chat_compose_smoke.sh`
- Test: `tests/test_runtime_config.py`

**Interfaces:**
- Consumes executable `relationship-quest-generation-worker` from Task 3 and database migration from Task 2.
- Produces Compose service `chat-generation-worker`, independently scalable with no host port.

- [ ] **Step 1: Write failing runtime/Compose assertions**

  ```python
  def test_generation_worker_requires_enqueue_database_runtime(monkeypatch) -> None:
      monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
      assert RuntimeSettings.from_env().database_url is not None
  ```

  Extend the smoke script assertion to wait for an `output_ready` event after a message acceptance.

- [ ] **Step 2: Run the focused runtime test and smoke script to verify failure**

  Run:

  ```bash
  uv run pytest -q tests/test_runtime_config.py
  ./scripts/chat_compose_smoke.sh
  ```

  Expected: the smoke script cannot find `chat-generation-worker` or an `output_ready` event.

- [ ] **Step 3: Add the Compose worker role**

  Add `chat-generation-worker` with the same hardened image/network/environment policy as `chat-worker`, command `relationship-quest-generation-worker`, and its own health check. Do not expose a host port. Update the smoke script to start it and use deterministic local adapters for a repeatable no-provider test.

- [ ] **Step 4: Run runtime and Docker verification**

  Run:

  ```bash
  uv run pytest -q tests/test_runtime_config.py
  ./scripts/chat_compose_smoke.sh
  ./scripts/chat_restore_smoke.sh
  ```

  Expected: PASS; an API restart and SSE reconnect recover persisted output events.

- [ ] **Step 5: Commit**

  ```bash
  git add compose.yaml compose.local.yaml scripts/chat_compose_smoke.sh tests/test_runtime_config.py
  git commit -m "feat: run async generation worker in compose"
  ```

### Task 6: Perform final compatibility and regression verification

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Test: `tests/test_async_turn_output_api.py`
- Test: `tests/test_chat_generation_worker.py`

**Interfaces:**
- Consumes all prior task contracts.
- Produces an implementation-ready chat-svc contract for Platform API and future TTS/media HTTP adapters.

- [ ] **Step 1: Complete compatibility docs and assertions**

  Document 202 acceptance, active-job 409, `Last-Event-ID` replay, `output_ready` payload, and text/static-preset fallbacks. Ensure the static HTML and Markdown agree byte-for-byte on event names and response examples.

- [ ] **Step 2: Run full verification**

  Run:

  ```bash
  uv run pytest -q
  cd apps/poc-web && npm test && npm run build
  git diff --check
  ```

  Expected: all suites and build pass; diff check emits no output.

- [ ] **Step 3: Commit**

  ```bash
  git add docs/deployment/chat-svc-internal-api.md docs/deployment/chat-svc-internal-api.html tests/test_async_turn_output_api.py
  git commit -m "docs: publish async turn output contract"
  ```
