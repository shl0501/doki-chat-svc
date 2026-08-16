# Phase B: Role Names (Poc, Worker, Outbound)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 역할과 다른 이름을 정본에서 고친다. 구 이름은 한 주기 별칭으로 남긴다.

**Architecture:** A가 착지한 뒤에만 시작한다. 동작·HTTP 계약은 그대로다. 패키지 이동은 구 패키지 `__init__.py`가 새 패키지를 re-export한다.

**Tech Stack:** git mv, 별칭, pytest, ruff.

## Global Constraints

- 스펙 §4·§6
- `test_poc_*` 파일명 유지
- `apps/poc-web` 유지
- 별칭을 이 페이즈에서 지우지 않는다
- 공개 HTTP·DTO·SSE 불변
- 커밋 메시지 `.gitmessage`, `Refs:` 없음

## File map

| 파일 | 책임 |
|---|---|
| `adapters/http/service.py` | `RunStore`, `DEFAULT_LOCAL_USER_ID` 정본 + 별칭 |
| `application/run_support.py` | `WRITER_REGISTER` 등 정본 + 별칭 |
| `adapters/http/app.py` | FastAPI title, `RunStore` |
| `assessment_worker/` | 구 `chat_worker` 본문 |
| `chat_worker/__init__.py` | re-export 별칭 패키지 |
| `adapters/outbound/` | 구 `adapters/internal` |
| `adapters/internal/__init__.py` | re-export |
| `pyproject.toml` / compose / Dockerfile / README / CLAUDE | 새 CLI, 구 이름 별칭 |
| `adapters/http/chapters.py` | 삭제 |
| `adapters/http/generation.py` | 삭제 |

---

### Task 1: `Poc*` 심볼 정본

**Files:**
- Modify: `application/run_support.py`
- Modify: `adapters/http/service.py`
- Modify: `adapters/http/app.py`
- Test: `tests/test_poc_store_facade.py`, `tests/test_http_exception_system.py`

**Interfaces:**
- Produces:

```python
# application/run_support.py
DEFAULT_LOCAL_USER_ID = "local-dev-user"
DEFAULT_POC_USER_ID = DEFAULT_LOCAL_USER_ID
WRITER_REGISTER = "v2"
POC_WRITER_REGISTER = WRITER_REGISTER
ASSESSOR_VOCABULARY = "v2"
POC_ASSESSOR_VOCABULARY = ASSESSOR_VOCABULARY
MODEL_CONFIGS = {...}
POC_MODEL_CONFIGS = MODEL_CONFIGS

def response_context(...): ...
poc_response_context = response_context

# adapters/http/service.py
class RunStore: ...
PocRunStore = RunStore
```

- [ ] **Step 1: 별칭이 같은 객체인지 테스트를 추가한다**

```python
# tests/test_poc_store_facade.py
from relationship_quest_chat.adapters.http.service import PocRunStore, RunStore
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    DEFAULT_POC_USER_ID,
)

def test_run_store_alias_is_the_same_class() -> None:
    assert PocRunStore is RunStore

def test_local_user_id_alias_matches() -> None:
    assert DEFAULT_POC_USER_ID == DEFAULT_LOCAL_USER_ID == "local-dev-user"
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest -q tests/test_poc_store_facade.py::test_run_store_alias_is_the_same_class`
Expected: FAIL — `RunStore` 없음.

- [ ] **Step 3: 이름 추가, 본문은 이동만**

`PocRunStore` 클래스 정의를 `RunStore`로 바꾸고 별칭을 둔다. 새 코드
(`app.py`의 타입 힌트)는 `RunStore`를 쓴다. 기존 `test_poc_*` import는
`PocRunStore`를 그대로 둬도 된다.

FastAPI `title="Relationship Quest POC API"` → `"Relationship Quest Chat API"`.
`app.py` 독스트링의 “Frontend Pipeline POC”는 “chat-svc HTTP adapter”로.

- [ ] **Step 4: 통과**

Run: `uv run pytest -q tests/test_poc_store_facade.py tests/test_poc_api_app.py tests/test_http_exception_system.py`
Expected: PASS.

- [ ] **Step 5: 커밋**

```
refactor(http): rename PocRunStore to RunStore

[왜]
파사드가 더 이상 POC가 아닌데 클래스명이 실험처럼 읽힌다.

[무엇을]
- RunStore / DEFAULT_LOCAL_USER_ID 정본, 구 이름은 별칭
- FastAPI title을 Relationship Quest Chat API로

[영향]
공개 HTTP 불변. test_poc_* 파일명 불변.
```

---

### Task 2: HTTP 비석 삭제

**Files:**
- Delete: `adapters/http/chapters.py`
- Delete: `adapters/http/generation.py`
- Modify: 테스트 import (`PocPipelineFactory` → `application.pipeline.PipelineFactory`, `PocRoleClients` → `ports.author.RoleClients`)
- Test: `tests/test_hexagonal_boundaries.py::test_poc_api_package_is_gone` 옆에 http 비석 없음 단언은 넣지 않는다. `rg`로 확인.

- [ ] **Step 1: 잔여 import 목록**

Run: `rg "adapters\\.http\\.(chapters|generation)|PocPipelineFactory|PocRoleClients" src tests`

- [ ] **Step 2: import를 정본으로 돌린 뒤 두 파일을 지운다**

`service.py`가 `generation.PocPipelineFactory`를 쓰면 `application.pipeline.PipelineFactory`.

- [ ] **Step 3: 통과**

Run: `uv run pytest -q tests/test_poc_generation.py tests/test_poc_live_generation.py tests/test_role_client_factory.py tests/test_hexagonal_boundaries.py`
Expected: PASS.

- [ ] **Step 4: 커밋**

```
refactor(http): drop generation and chapters shims

[왜]
HTTP 어댑터에 유스케이스 별칭과 빈 비석이 남아 있다.

[무엇을]
- chapters.py / generation.py 삭제
- 테스트는 PipelineFactory / RoleClients를 직접 import

[영향]
PocPipelineFactory 별칭 없음. 테스트 import만 변경.
```

---

### Task 3: `chat_worker` → `assessment_worker`

**Files:**
- Create: `src/relationship_quest_chat/assessment_worker/` (`git mv` 본문)
- Modify: `src/relationship_quest_chat/chat_worker/` → 별칭 패키지
- Modify: `pyproject.toml` scripts
- Modify: `compose.yaml`, `docker/chat-svc.Dockerfile`, `README.md`, `CLAUDE.md`
- Test: `tests/test_chat_worker.py`, `tests/test_chat_worker_main.py`, `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Produces: CLI `relationship-quest-assessment-worker` = 구 `relationship-quest-chat-worker`
- 워커 경계 테스트는 `assessment_worker`와 별칭 `chat_worker` 둘 다 `adapters.http`를 보면 안 된다

별칭 패키지 내용:

```python
# chat_worker/__init__.py
from relationship_quest_chat.assessment_worker import *  # noqa: F403
from relationship_quest_chat.assessment_worker.loop import *  # if needed

# chat_worker/__main__.py
from relationship_quest_chat.assessment_worker.__main__ import main

if __name__ == "__main__":
    main()

# chat_worker/loop.py
from relationship_quest_chat.assessment_worker.loop import *  # noqa: F403
```

본문은 `assessment_worker/loop.py`에만 둔다. 별칭 파일이 로직을 복제하지 않는다.

- [ ] **Step 1: 워커 테스트가 새 패키지를 import하도록 한 테스트를 추가한다**

```python
def test_assessment_worker_package_exists() -> None:
    import relationship_quest_chat.assessment_worker.loop as loop
    import relationship_quest_chat.chat_worker.loop as alias
    assert loop.AssessmentWorker is alias.AssessmentWorker
```

`tests/test_chat_worker.py`에 둔다.

- [ ] **Step 2: git mv 후 별칭을 남긴다**

```bash
git mv src/relationship_quest_chat/chat_worker src/relationship_quest_chat/assessment_worker
# 그 다음 chat_worker 별칭 패키지를 새로 만든다
```

`test_hexagonal_boundaries.py`의 워커 경로는 두 패키지를 모두 스캔한다.

로거 이름 `relationship_quest_chat.chat_worker` → `relationship_quest_chat.assessment_worker`.

- [ ] **Step 3: CLI·compose·문서**

```toml
relationship-quest-assessment-worker = "relationship_quest_chat.assessment_worker.__main__:main"
relationship-quest-chat-worker = "relationship_quest_chat.assessment_worker.__main__:main"
```

compose `command`는 새 CLI. README 표는 새 이름, 구 이름은 “별칭” 한 줄.

- [ ] **Step 4: 통과**

Run: `uv run pytest -q tests/test_chat_worker.py tests/test_chat_worker_main.py tests/test_hexagonal_boundaries.py`
Expected: PASS.

- [ ] **Step 5: 커밋**

```
refactor(worker): rename chat_worker to assessment_worker

[왜]
패키지명이 생성 워커와 대칭이 아니고 역할이 안 보인다.

[무엇을]
- 본문을 assessment_worker로 옮긴다
- chat_worker와 구 CLI는 한 주기 별칭

[영향]
compose 기본 command가 새 CLI를 가리킨다. 구 CLI는 동일 엔트리.
```

---

### Task 4: `adapters/internal` → `adapters/outbound`

**Files:**
- `git mv` `adapters/internal` → `adapters/outbound`
- 구 `adapters/internal/__init__.py` + 모듈 re-export
- Modify: `chat_generation_worker/__main__.py`
- Modify: `tests/test_outbound_internal_tts.py`, `tests/test_outbound_internal_vod.py`
- Modify: `tests/test_hexagonal_boundaries.py` driven 목록 `internal` → `outbound` (+ 별칭 패키지는 http를 보면 안 됨)
- Modify: `docs/deployment/chat-svc-outbound-internal-api.md` 라이브 경로 한 줄

- [ ] **Step 1: 별칭 동일성 테스트**

```python
from relationship_quest_chat.adapters.outbound.tts import HttpTtsClient
from relationship_quest_chat.adapters.internal.tts import HttpTtsClient as Alias

def test_outbound_alias_is_the_same_class() -> None:
    assert HttpTtsClient is Alias
```

기존 outbound 테스트 파일에 추가.

- [ ] **Step 2: 이동 + 별칭 + import 갱신**

생성 워커 `__main__`은 `adapters.outbound`를 정본으로 import한다.

- [ ] **Step 3: 통과**

Run: `uv run pytest -q tests/test_outbound_internal_tts.py tests/test_outbound_internal_vod.py tests/test_chat_generation_worker.py tests/test_hexagonal_boundaries.py`
Expected: PASS.

- [ ] **Step 4: 커밋**

```
refactor(adapters): rename internal outbound clients to outbound

[왜]
internal은 inbound 인증 구역과 이름이 겹친다.

[무엇을]
- adapters/outbound가 정본, adapters/internal은 re-export

[영향]
워커 조합만 변경. TTS/VOD HTTP 계약 불변.
```

---

### Task 5: B 게이트

- [ ] **Step 1:** `uv run ruff check src tests && uv run pytest -q`
- [ ] **Step 2:** `rg "PocRunStore|chat_worker|adapters.internal" src/relationship_quest_chat --glob '!*chat_worker*' --glob '!*internal*'`
  정본 본문에 구 이름 정의가 없고 별칭만 있는지 확인.
- [ ] **Step 3:** Phase B 끝. C는 이 커밋들이 착지한 뒤.
