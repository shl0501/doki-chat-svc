# Swagger Operation Descriptions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every chat-service operation self-explanatory in Swagger with Korean grouping and operation descriptions.

**Architecture:** FastAPI route decorators own the OpenAPI metadata, so each existing route receives a Korean `summary`, `description`, and a domain tag without changing its handler or HTTP contract. The FastAPI application provides tag descriptions for Swagger’s grouped navigation. An integration-style TestClient test asserts the generated `/openapi.json` contains representative consumer-visible metadata.

**Tech Stack:** Python 3.12, FastAPI, pytest, Starlette TestClient.

## Global Constraints

- Do not change endpoint paths, methods, request/response schemas, authentication, errors, or runtime behavior.
- Use exactly these Korean Swagger groups: `Health`, `Catalog`, `Journey`, `Session`, `Dialogue`.
- Do not include `RQC_INTERNAL_AUTH_TOKEN` values or other secrets in the OpenAPI schema.
- Keep documentation routes available without identity headers; keep `/v1/*` protected.

---

## File structure

- Modify `src/relationship_quest_chat/poc_api/app.py`: define FastAPI tag metadata and route-level OpenAPI summaries, descriptions, and tags.
- Modify `tests/test_poc_api_internal_auth.py`: validate the generated OpenAPI metadata while exercising the real FastAPI application.

### Task 1: Publish Korean Swagger operation metadata

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/app.py:80-90,308-780`
- Modify: `tests/test_poc_api_internal_auth.py:53-64`

**Interfaces:**
- Consumes: FastAPI route decorator options `summary: str`, `description: str`, and `tags: list[str]`.
- Produces: `GET /openapi.json` operations with `summary`, `description`, and `tags` properties consumed by Swagger UI.

- [ ] **Step 1: Write the failing OpenAPI metadata test**

  Add this test after `test_production_serves_openapi_documentation_without_identity_headers`:

  ```python
  def test_openapi_describes_session_and_dialogue_operations_in_korean(monkeypatch) -> None:
      client = _production_client(monkeypatch)

      schema = client.get("/openapi.json").json()
      session = schema["paths"]["/v1/me/characters/{character_id}/chapters/{chapter_id}/session"]["post"]
      message = schema["paths"]["/v1/runs/{run_id}/messages"]["post"]

      assert session["summary"] == "챕터 세션 생성 또는 재개"
      assert session["tags"] == ["Session"]
      assert "Idempotency-Key" in session["description"]
      assert message["summary"] == "일반 대화 발화 전송"
      assert message["tags"] == ["Dialogue"]
      assert "clientMessageId" in message["description"]
  ```

- [ ] **Step 2: Run the focused test and verify it fails**

  Run:

  ```bash
  uv run pytest -q tests/test_poc_api_internal_auth.py::test_openapi_describes_session_and_dialogue_operations_in_korean
  ```

  Expected: fail with `KeyError` or a missing/empty operation summary because route metadata has not been declared.

- [ ] **Step 3: Add the OpenAPI tag metadata**

  At FastAPI application construction, provide the following `openapi_tags` metadata:

  ```python
  [
      {"name": "Health", "description": "서비스 및 의존성 준비 상태 확인"},
      {"name": "Catalog", "description": "발행된 캐릭터·챕터 콘텐츠 조회"},
      {"name": "Journey", "description": "사용자별 진행 기록과 이어하기 후보 조회"},
      {"name": "Session", "description": "챕터 실행의 생성·재개·조회"},
      {"name": "Dialogue", "description": "대화 발화, 스트리밍, 챕터 종료 처리"},
  ]
  ```

  Add `tags`, a one-line Korean `summary`, and a Korean `description` to each existing decorator. Use these exact summaries:

  ```text
  /live GET: 서비스 생존 확인
  /health GET: 호환용 생존 확인
  /ready GET: 서비스 준비 상태 확인
  /v1/characters GET: 캐릭터·챕터 카탈로그 조회
  /v1/carryover-options GET: 이어하기 후보 조회
  /v1/me/playthroughs GET: 플레이스루 기록 조회
  /v1/me/characters/{character_id}/journey GET: 캐릭터 진행 상태 조회
  /v1/me/characters/{character_id}/chapters/{chapter_id}/session POST: 챕터 세션 생성 또는 재개
  /v1/me/playthroughs/{playthrough_id}/runs GET: 플레이스루 실행 기록 조회
  /v1/runs POST: 직접 챕터 실행 생성
  /v1/runs/{run_id} GET: 챕터 실행 상태 조회
  /v1/runs/{run_id}/messages POST: 일반 대화 발화 전송
  /v1/runs/{run_id}/finalize POST: 챕터 종료 및 결과 정산
  ```

  Add integration rules only to descriptions for the following operations:

  ```text
  session: Idempotency-Key는 필수이며, 타임아웃 재시도에도 같은 키를 사용한다.
  messages: clientMessageId를 재시도에도 같은 값으로 사용한다. Accept: text/event-stream이면 SSE로 응답한다.
  finalize: clientActionId는 필수이며, 재시도에도 같은 값을 사용한다.
  ```

- [ ] **Step 4: Run the focused test and verify it passes**

  Run:

  ```bash
  uv run pytest -q tests/test_poc_api_internal_auth.py::test_openapi_describes_session_and_dialogue_operations_in_korean
  ```

  Expected: `1 passed`.

- [ ] **Step 5: Run regression verification**

  Run:

  ```bash
  uv run pytest -q tests/test_poc_api_internal_auth.py
  uv run pytest -q
  git diff --check
  ```

  Expected: all tests pass, and `git diff --check` emits no output.

- [ ] **Step 6: Commit the implementation**

  ```bash
  git add src/relationship_quest_chat/poc_api/app.py tests/test_poc_api_internal_auth.py
  git commit -m "docs: describe Swagger operations"
  ```
