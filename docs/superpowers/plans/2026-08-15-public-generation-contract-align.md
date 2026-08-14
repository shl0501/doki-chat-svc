# Public Generation Contract Alignment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the public generation surface tell one story — one status vocabulary, required `clientMessageId`, 202 + `GET /events`, and chapter-select goals from the existing catalog.

**Architecture:** Keep worker/DB statuses as they are. Extract one pure mapper (`public_generation_status`) and use it for `GET /run.generation`, `POST /messages` 202, and SSE `accepted.status` at emit time. Do not rewrite stored `PENDING` events. Tighten `SendMessageBody` so missing/blank `clientMessageId` is 422. Rewrite the three contract docs so Platform cannot read the old POST SSE / `turn_result` story.

**Tech Stack:** Python 3.12, Pydantic v2, FastAPI, existing pytest + `TestClient`, markdown/html contract files.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-08-15-public-generation-contract-align-design.md`
- Public statuses are only `GENERATING | READY | FAILED`.
- Internal `PENDING` / `GENERATING_TEXT` / `TEXT_COMMITTED` / `PREPARING_TURN_OUTPUT` stay in the worker and DB.
- Map stored `accepted.status=PENDING` on **emit**, not with a migration.
- `accepted` must not look up the live job and become `READY`.
- `clientMessageId` is required; trim then empty → HTTP 422 with FastAPI's `{"detail":[...]}`. No new error code.
- Do not implement SSE `error` events or idle-close after a consumed terminal.
- Do not add a goals endpoint. Chapter select uses `GET /v1/characters` `chapters[].goal`.
- Do not rename `goal` / `goalSummary`. Do not add character opening dialogue.
- Commit messages follow `.gitmessage` (`[왜]` / `[무엇을]` / `[영향]`). Commit when the user asks; steps still name the intended message.

---

## File structure

- Modify `src/relationship_quest_chat/domain/turn_output.py`: add `public_generation_status`.
- Modify `src/relationship_quest_chat/poc_api/service.py`: `_generation_payload` and `accept_message` use the mapper; delete UUID minting.
- Modify `src/relationship_quest_chat/poc_api/app.py`: required `SendMessageBody.clientMessageId` (strip validator); SSE encode maps `accepted.status`.
- Modify `tests/test_turn_output_domain.py`, `tests/test_async_turn_output_api.py`, `tests/test_poc_api_app.py`, `tests/test_chat_worker.py`, and any other `POST /messages` without a key.
- Modify `apps/poc-web/src/types/api.ts`: `clientMessageId` required on `SendMessageRequest`.
- Modify `docs/deployment/chat-svc-internal-api.md`, `docs/deployment/chat-svc-internal-api.html`, `docs/deployment/platform-api-chat-contract.md`.
- Test: `tests/test_chat_svc_contract_docs.py` (new) for the three docs.
- Modify spec header to APPROVED + plan path.

### Task 1: Public status mapper

**Files:**
- Modify: `src/relationship_quest_chat/domain/turn_output.py` (after `GenerationStatus`)
- Modify: `tests/test_turn_output_domain.py`
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`_generation_payload` only)

**Interfaces:**
- Consumes: `GenerationStatus` in `domain/turn_output.py`.
- Produces: `public_generation_status(status: GenerationStatus | str) -> str` returning `"GENERATING"` for in-flight internals, else `READY`/`FAILED` (or the original string if it is not a `GenerationStatus` value).

- [ ] **Step 1: Write the failing mapper tests**

Add to `tests/test_turn_output_domain.py`:

```python
from relationship_quest_chat.domain.turn_output import (
    GenerationStatus,
    public_generation_status,
)


def test_public_generation_status_folds_in_flight_values() -> None:
    """Catch a public surface that leaks PENDING or TEXT_COMMITTED."""
    for status in (
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
        "PENDING",
    ):
        assert public_generation_status(status) == "GENERATING"


def test_public_generation_status_keeps_terminal_values() -> None:
    assert public_generation_status(GenerationStatus.READY) == "READY"
    assert public_generation_status(GenerationStatus.FAILED) == "FAILED"
    assert public_generation_status("READY") == "READY"
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_turn_output_domain.py::test_public_generation_status_folds_in_flight_values tests/test_turn_output_domain.py::test_public_generation_status_keeps_terminal_values`

Expected: `ImportError` or `public_generation_status` is not defined.

- [ ] **Step 3: Implement the mapper and switch `_generation_payload`**

In `domain/turn_output.py` immediately after `GenerationStatus`:

```python
_PUBLIC_IN_FLIGHT = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)


def public_generation_status(status: GenerationStatus | str) -> str:
    """Fold worker-internal in-flight states into the public GENERATING token."""

    resolved: GenerationStatus | str = status
    if isinstance(status, str):
        try:
            resolved = GenerationStatus(status)
        except ValueError:
            return status
    if resolved in _PUBLIC_IN_FLIGHT:
        return "GENERATING"
    return resolved.value
```

In `service.py`, import `public_generation_status` and replace `_generation_payload` body with:

```python
def _generation_payload(job: GenerationJob) -> dict[str, str]:
    """Translate worker-internal states to the compact run DTO contract."""

    return {
        "generationJobId": job.job_id,
        "status": public_generation_status(job.status),
    }
```

Do not change `accept_message` yet.

- [ ] **Step 4: Run the mapper tests and GET-run callers**

Run: `uv run pytest -q tests/test_turn_output_domain.py tests/test_async_turn_output_api.py`

Expected: PASS. `_generation_payload` behavior is unchanged for GET `/run`.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/domain/turn_output.py \
  src/relationship_quest_chat/poc_api/service.py \
  tests/test_turn_output_domain.py
git commit -m "$(cat <<'EOF'
feat(turn-output): map in-flight status to GENERATING

[왜]
공개 계약은 GENERATING|READY|FAILED 세 개다. 매퍼가 도메인에 있어야
202와 SSE accepted가 GET /run과 다른 단어를 쓰지 않는다.

[무엇을]
- public_generation_status를 추가하고 _generation_payload가 그걸 씀

[영향]
API 변경 없음. GET /run.generation 값은 이전과 같다.
EOF
)"
```

### Task 2: 202 returns the job's public status

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`accept_message`)
- Modify: `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: `public_generation_status` from Task 1; `enqueue_generation` still returns the existing or new `GenerationJob`.
- Produces: `accept_message(...) -> {"runId", "generationJobId", "status"}` where `status` is `public_generation_status(job.status)`.

- [ ] **Step 1: Write failing HTTP tests**

Add to `tests/test_async_turn_output_api.py` (keep `test_message_accepts_without_waiting_for_generation` asserting `GENERATING` for a **new** job):

```python
def test_message_retry_returns_ready_after_the_same_job_completes(
    client: TestClient, headers: dict[str, str], store: PocRunStore
) -> None:
    """Catch a 202 that still says GENERATING after the job is READY."""
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )
    job_id = first.json()["generationJobId"]
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    retry = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert retry.status_code == 202
    assert retry.json() == {
        "runId": "run_1",
        "generationJobId": job_id,
        "status": "READY",
    }


def test_message_retry_returns_failed_after_the_same_job_fails(
    client: TestClient, headers: dict[str, str], store: PocRunStore
) -> None:
    """Catch a 202 that hides FAILED behind a hardcoded GENERATING."""
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_fail"},
        headers=headers,
    )
    job_id = first.json()["generationJobId"]
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.fail_generation(
        job_id,
        error_code="TEXT_GENERATION_FAILED",
        retryable=False,
        message="Character response generation failed. Please try again.",
        claim_attempt=claim.attempts,
    )

    retry = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_fail"},
        headers=headers,
    )

    assert retry.status_code == 202
    assert retry.json()["generationJobId"] == job_id
    assert retry.json()["status"] == "FAILED"
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_async_turn_output_api.py::test_message_retry_returns_ready_after_the_same_job_completes tests/test_async_turn_output_api.py::test_message_retry_returns_failed_after_the_same_job_fails`

Expected: FAIL — retry JSON `status` is `"GENERATING"`.

- [ ] **Step 3: Return the mapped job status**

In `accept_message`, replace the hardcoded `"GENERATING"`:

```python
        job = self._repository.enqueue_generation(run_id, message_id, message)
        return {
            "runId": run_id,
            "generationJobId": job.job_id,
            "status": public_generation_status(job.status),
        }
```

Leave the UUID fallback in place until Task 4.

- [ ] **Step 4: Run the async turn-output tests**

Run: `uv run pytest -q tests/test_async_turn_output_api.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/service.py tests/test_async_turn_output_api.py
git commit -m "$(cat <<'EOF'
fix(poc): return public status on message retry

[왜]
같은 clientMessageId 재요청이 끝난 job인데도 항상 GENERATING이라
클라이언트가 이미 끝난 턴을 기다린다.

[무엇을]
- accept_message가 public_generation_status(job.status)를 반환한다

[영향]
202 status가 READY/FAILED일 수 있다. 마이그레이션 없음.
EOF
)"
```

### Task 3: Map `accepted.status` on SSE emit

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/app.py` (`generation_events` stream loop)
- Modify: `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: `public_generation_status`; durable event payload may still contain `"PENDING"`.
- Produces: SSE `accepted` data `status` is always `"GENERATING"`. Stored row is unchanged.

- [ ] **Step 1: Write the failing replay test**

```python
def test_event_stream_maps_accepted_pending_to_generating(
    client: TestClient, headers: dict[str, str], store: PocRunStore
) -> None:
    """Catch accepted events that leak the worker PENDING token."""
    store._repository.enqueue_generation("run_1", "m_1", "안녕")

    response = client.get("/v1/runs/run_1/events", headers=headers)
    accepted = next(
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    )

    assert "event: accepted" in response.text
    assert accepted["status"] == "GENERATING"
    stored = store._repository.generation_events_after("run_1", after_event_id=0)[0]
    assert stored.payload["status"] == "PENDING"
```

This test assumes the first event is `accepted` and the client GET will wait until a terminal event unless one exists. **If the existing `/events` handler blocks until latest-job terminal**, complete the job after enqueue (or send `Last-Event-ID` after writing only `accepted` and closing is not required). Preferred setup that does not hang:

1. `enqueue_generation` (writes `accepted` with `PENDING`).
2. claim + `complete_generation` so the stream can close.
3. Assert the `accepted` frame's `status` is `GENERATING` while `generation_events_after(...)[0].payload["status"]` is still `"PENDING"`.

Use that preferred setup if `TestClient.get("/events")` waits for stream close.

- [ ] **Step 2: Run the test and confirm it fails**

Run: `uv run pytest -q tests/test_async_turn_output_api.py::test_event_stream_maps_accepted_pending_to_generating`

Expected: FAIL — SSE `accepted.status` is `"PENDING"`.

- [ ] **Step 3: Map only `accepted` at encode time**

In `app.py` import `public_generation_status`. In the stream loop, do not dump payload raw:

```python
                payload = {
                    "generationJobId": event.job_id,
                    "runId": event.run_id,
                    "turnNo": event.turn_no,
                    **dict(event.payload),
                }
                if event.event_type == "accepted":
                    raw = payload.get("status")
                    if isinstance(raw, str):
                        payload["status"] = public_generation_status(raw)
                yield _encode_sse(
                    event.event_type,
                    payload,
                    event_id=str(event.event_id),
                )
```

Do not call `generation_job_for_run` here.

- [ ] **Step 4: Run event tests**

Run: `uv run pytest -q tests/test_async_turn_output_api.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/app.py tests/test_async_turn_output_api.py
git commit -m "$(cat <<'EOF'
fix(sse): emit accepted status as GENERATING

[왜]
accepted payload가 내부 PENDING을 그대로 흘려 202/GET run과
첫 이벤트가 다른 단어를 쓴다.

[무엇을]
- SSE encode 시에만 accepted.status를 공개 매퍼로 접는다
- 저장된 이벤트는 PENDING 유지

[영향]
마이그레이션 없음. 재생된 accepted는 항상 GENERATING이다.
EOF
)"
```

### Task 4: Require `clientMessageId`

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/app.py` (`SendMessageBody`)
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`accept_message` — remove UUID mint)
- Modify: `apps/poc-web/src/types/api.ts` (`SendMessageRequest.clientMessageId: string`)
- Modify tests that POST `/messages` without a key:
  - `tests/test_poc_api_app.py` (`test_message_route_accepts_terminal_like_text_as_async_chat`, `test_message_route_no_longer_uses_post_bound_sse`)
  - `tests/test_chat_worker.py` (`test_message_acceptance_does_not_enter_the_legacy_final_barrier` and the nearby POST without a key)
  - `tests/test_poc_api_internal_auth.py` if it posts a body without the field
- Add tests in `tests/test_async_turn_output_api.py`

**Interfaces:**
- Consumes: FastAPI/Pydantic 422 envelope (existing).
- Produces: `SendMessageBody.clientMessageId: str` required; trim-before-validate; `accept_message` requires a non-empty id (no `message_{uuid}`).

- [ ] **Step 1: Write failing validation tests**

```python
def test_message_without_client_message_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: PocRunStore
) -> None:
    """Catch optional clientMessageId minting a job the caller cannot retry."""
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕"},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_with_blank_client_message_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: PocRunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "   "},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_async_turn_output_api.py::test_message_without_client_message_id_is_rejected tests/test_async_turn_output_api.py::test_message_with_blank_client_message_id_is_rejected`

Expected: FAIL — status 202 and/or a job exists.

- [ ] **Step 3: Make the field required and stop minting ids**

`SendMessageBody`:

```python
from pydantic import Field, field_validator


class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1, max_length=4000)
    clientMessageId: str = Field(min_length=1, max_length=128)

    @field_validator("clientMessageId", "userMessage", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
```

In `accept_message`, delete the `message_{uuid}` branch. If `client_message_id` is missing or blank after strip, raise `ValueError("clientMessageId must not be empty")` (service-level guard for non-HTTP callers). HTTP missing/blank never reaches it.

Give every remaining `POST /v1/runs/.../messages` test a `clientMessageId`. ChatPage already sends one; only the TS type must become required.

- [ ] **Step 4: Run the affected tests**

Run: `uv run pytest -q tests/test_async_turn_output_api.py tests/test_poc_api_app.py tests/test_chat_worker.py tests/test_poc_api_internal_auth.py tests/test_poc_identity_idempotency.py`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/poc_api/app.py \
  src/relationship_quest_chat/poc_api/service.py \
  apps/poc-web/src/types/api.ts \
  tests/test_async_turn_output_api.py \
  tests/test_poc_api_app.py \
  tests/test_chat_worker.py \
  tests/test_poc_api_internal_auth.py
git commit -m "$(cat <<'EOF'
fix(poc): require clientMessageId on messages

[왜]
키 없이 접수하면 서버 UUID가 나와 타임아웃 재시도가 다른 job이 된다.

[무엇을]
- SendMessageBody에서 clientMessageId를 필수로 두고 trim 후 공백은 422
- accept_message의 UUID 발급을 제거

[영향]
키 없는 POST /messages는 422. 마이그레이션 없음.
EOF
)"
```

### Task 5: Contract documents

**Files:**
- Modify: `docs/deployment/chat-svc-internal-api.md`
- Modify: `docs/deployment/chat-svc-internal-api.html`
- Modify: `docs/deployment/platform-api-chat-contract.md` (rewrite the SSE / call-order sections)
- Create: `tests/test_chat_svc_contract_docs.py`
- Modify: `docs/superpowers/specs/2026-08-15-public-generation-contract-align-design.md` header to APPROVED + this plan path

**Interfaces:**
- Consumes: spec §§5–7 (transport, chapter-select `goal`, no `error` event).
- Produces: three docs that tell the same story; a test that fails if the old POST SSE contract returns.

- [ ] **Step 1: Write failing doc contract tests**

```python
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs" / "deployment"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_platform_summary_does_not_describe_post_bound_sse() -> None:
    text = _read("platform-api-chat-contract.md")
    assert "turn_result" not in text
    assert "Accept: text/event-stream" not in text
    assert "Last-Event-ID` 기반 durable stream" not in text or "미지원" not in text
    assert "GET /v1/runs/{runId}/events" in text
    assert "202" in text
    assert "chapters[].goal" in text or "`goal`" in text


def test_internal_api_drops_legacy_turn_result_story() -> None:
    md = _read("chat-svc-internal-api.md")
    html = _read("chat-svc-internal-api.html")
    for text in (md, html):
        assert "enqueue mode may return the dialogue" not in text
        assert "event: error" not in text or "do not emit" in text.lower()
        assert "clientMessageId" in text
        assert "chapters[].goal" in text or "chapters[].<code>goal</code>" in text or "chapters[].goal" in text.replace(" ", "")
```

Tighten the html assertion after you pick the exact markup (`chapters[].goal` or `<code>goal</code>`). The test must fail on **current** files because platform md still has `turn_result` and `Accept: text/event-stream`.

Do **not** require `event: error` to be absent if a sentence says the server does not emit it — prefer asserting the platform file has no `turn_result` and internal md has no “enqueue mode may return the dialogue”.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest -q tests/test_chat_svc_contract_docs.py`

Expected: FAIL — platform file still documents POST SSE / `turn_result`.

- [ ] **Step 3: Edit the three docs**

`chat-svc-internal-api.md`:

- Call order starts with `GET /v1/characters` (chapter cards, `chapters[].goal`) then journey, session, GET run (`chapter.goalSummary`), 202 POST `/messages`, GET `/events`, finalize.
- State that the two goal fields are the same copy, different names. No new path.
- `clientMessageId` is required. 202 `status` is the job's public status (`GENERATING` on first accept; `READY`/`FAILED` on idempotent replay).
- Delete the Turn-result sentence about enqueue returning dialogue before assessment. `/messages` never returns dialogue.
- List `meetingContext`: `CHANCE_ENCOUNTER` | `ARRANGED_INTRODUCTION`; ch1 only; `BLIND_DATE` → 400.
- Finalize is synchronous. Long Platform timeouts apply to finalize and GET `/events`, not POST `/messages`.
- Remove “streaming failure is an `error` event”. Say disconnect → GET `/run` + same `clientMessageId`.
- Say: if `Last-Event-ID` is after the latest terminal, the stream stays on keepalive; do not resubscribe after you already have `output_ready`/`failed`.
- `audioRef`/`videoRef` are opaque. Keepalive is `: keepalive`.
- `POST /messages` failures include `CHAPTER_NOT_ACTIVE`, `GENERATION_IN_PROGRESS`, `FINAL_BARRIER_TIMEOUT`.

`chat-svc-internal-api.html`: same facts. Sentence = after persist. Message failure list matches md. Footer still points at the md as SSOT.

`platform-api-chat-contract.md` rewrite the “호출 순서” and “SSE proxy” sections:

```text
GET  /v1/characters
GET  /v1/me/characters/{characterId}/journey
POST /v1/me/characters/{characterId}/chapters/{chapterId}/session
GET  /v1/runs/{runId}
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result
```

Chapter select displays `GET /v1/characters` `chapters[].goal`. Journey is lock/progress only.

SSE proxy attaches to **GET** `/events`, not POST `/messages`. Events: `accepted`, `sentence`, `audio`, `video`, `output_ready`, `failed`. No `turn_result`. Disable buffering. Timeout for GET `/events` and POST `/finalize` is long; POST `/messages` is short.

Public generation status: `GENERATING | READY | FAILED`. `clientMessageId` required.

Delete “chat-svc는 아직 Last-Event-ID 기반 durable stream replay를 지원하지 않으므로”.

Flip the spec header to:

```text
- 상태: APPROVED — 2026-08-15 사용자 승인. 구현 플랜
  `docs/superpowers/plans/2026-08-15-public-generation-contract-align.md`
```

- [ ] **Step 4: Run doc tests and a quick API slice**

Run: `uv run pytest -q tests/test_chat_svc_contract_docs.py tests/test_async_turn_output_api.py tests/test_poc_character_catalog.py`

Expected: PASS. Catalog tests already lock `chapters[].goal`; do not change production catalog code.

- [ ] **Step 5: Commit**

```bash
git add docs/deployment/chat-svc-internal-api.md \
  docs/deployment/chat-svc-internal-api.html \
  docs/deployment/platform-api-chat-contract.md \
  docs/superpowers/specs/2026-08-15-public-generation-contract-align-design.md \
  tests/test_chat_svc_contract_docs.py
git commit -m "$(cat <<'EOF'
docs(contract): publish 202 and catalog goal

[왜]
플랫폼 요약이 POST SSE와 turn_result를 남겨 타 팀이 반대로 짜고,
챕터 선택 목표가 새 API처럼 읽힌다.

[무엇을]
- 내부 API md/html과 플랫폼 요약을 202 + GET /events로 맞춤
- 챕터 선택 = GET /v1/characters chapters[].goal 로 고정

[영향]
문서와 계약 테스트만. 카탈로그 스키마 변경 없음.
EOF
)"
```

---

## Self-review

| Spec § | Task |
|---|---|
| §3 public mapper, GET /run unchanged | 1 |
| §3/§4 202 idempotent READY/FAILED | 2 |
| §3 accepted emit-time GENERATING | 3 |
| §4 clientMessageId required / 422 | 4 |
| §5–§7 events, chapter-select goal, platform rewrite, no error event | 5 |
| §8 test table | 2, 3, 4, 5 |
| §10 exclusions | not tasked |

No TBD/placeholder steps. `public_generation_status` name is used the same way in Tasks 1–3.
