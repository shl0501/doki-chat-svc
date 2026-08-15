# Hexagonal Application Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 워커와 HTTP가 `poc_api`가 아니라 `application` + `ports`만 보게 하고, `PocRunStore`는 위임 껍데기로 남긴다.

**Architecture:** 금지 import를 아키텍처 테스트로 먼저 고정한다. 예외·어세서 입력·파이프라인 조립을 `application`으로 옮긴 뒤 워커 import를 돌리고, LLM 클라이언트 생성은 `RoleClientFactory` 포트로 자른다. 마지막에 `PocRunStore` 본문을 유스케이스 서비스로 옮긴다. 공개 HTTP 계약은 그대로다.

**Tech Stack:** 기존 패키지(`application`, `ports`, `adapters`, `poc_api`), pytest, 커밋 템플릿 `.gitmessage`.

## Global Constraints

- 스펙: `docs/superpowers/specs/2026-08-15-hexagonal-application-boundary-design.md`
- 공개 HTTP·DTO·SSE·상태 코드 변경 금지
- `poc_api` 패키지 rename 금지
- application에 새 `chapter_id == "..."` 리터럴 추가 금지
- 오프닝 인사, `차성우`, `preset/cafe`, `module_registry` 한서윤 3 ID를 콘텐츠로 승격하지 않음
- `send_message` 인라인 경로 삭제 금지 (평가가 씀)
- `application` → `poc_api` / `adapters.*` import 금지
- `chat_worker` / `chat_generation_worker` → `poc_api` import 금지
- `domain` → `application` / `poc_api` / `adapters` import 금지
- 커밋 메시지: `.gitmessage` (`[왜]`/`[무엇을]`/`[영향]`). `Refs:` 없음
- 왕다경 `meetingContext` 정의 읽기(워킹 트리에 있으면)를 카페 ID 분기로 되돌리지 않음

## File map

| 파일 | 책임 |
|---|---|
| `tests/test_hexagonal_boundaries.py` | 금지 import 고정 |
| `src/relationship_quest_chat/application/errors.py` | `GenerationFailure`, `AssessmentBarrierTimeout` |
| `src/relationship_quest_chat/application/assessment_input.py` | `build_assessment_prompt_input`, `pass_archive_of` |
| `src/relationship_quest_chat/application/run_support.py` | 배리어 상수, `_history_from_turns`, 이후 `AppContext`/`RunRecord` |
| `src/relationship_quest_chat/ports/author.py` | `RoleClients`, `RoleClientFactory` 추가 |
| `src/relationship_quest_chat/adapters/llm/role_clients.py` | `EnvRoleClientFactory` (`build_role_clients` 이전) |
| `src/relationship_quest_chat/application/pipeline.py` | `PipelineFactory` (콘텐츠 조립만) |
| `src/relationship_quest_chat/application/catalog.py` | 캐릭터 팩 목록 |
| `src/relationship_quest_chat/application/journey.py` | 세션·여정·carryover |
| `src/relationship_quest_chat/application/turn_intake.py` | `accept_message`, `send_message` |
| `src/relationship_quest_chat/application/chapter_close.py` | `finalize`·정산 배리어 |
| `src/relationship_quest_chat/application/run_query.py` | get / events / DTO |
| `src/relationship_quest_chat/poc_api/service.py` | 위임 껍데기 + 구이름 re-export |
| `src/relationship_quest_chat/poc_api/generation.py` | `PipelineFactory` re-export만 (또는 삭제) |
| `src/relationship_quest_chat/chat_worker/loop.py` `__main__.py` | `application` + adapter 조합 |
| `src/relationship_quest_chat/chat_generation_worker/dialogue.py` `__main__.py` | 동일 |

---

### Task 1: 워커 → poc_api 금지 테스트

**Files:**
- Create: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Consumes: 없음
- Produces: `_package_imports(package_dir: Path) -> set[str]`, `test_workers_do_not_import_poc_api`

- [ ] **Step 1: Write the failing test**

`tests/test_hexagonal_boundaries.py`:

```python
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "relationship_quest_chat"


def _imported_modules(root: Path) -> set[str]:
    found: set[str] = set()
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module)
    return found


def test_workers_do_not_import_poc_api() -> None:
    imported = _imported_modules(SRC / "chat_worker") | _imported_modules(
        SRC / "chat_generation_worker"
    )
    leaked = {name for name in imported if name == "relationship_quest_chat.poc_api" or name.startswith("relationship_quest_chat.poc_api.")}
    assert leaked == set()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py::test_workers_do_not_import_poc_api`

Expected: FAIL. `leaked`에 `relationship_quest_chat.poc_api.generation` 및/또는 `relationship_quest_chat.poc_api.service`가 있다.

- [ ] **Step 3: Do not implement the production move in this task**

이 테스트는 Task 3이 초록으로 만든다. 여기서 워커를 고치지 않는다.

- [ ] **Step 4: Commit the failing test only if the repo allows a red test; otherwise keep it uncommitted until Task 3**

이 저장소 기본 스위트가 항상 초록이어야 하면 이 테스트를 Task 3 커밋에 같이 넣는다. 단독 커밋하지 말고 Task 3 끝까지 들고 간다.

---

### Task 2: 예외·어세서 입력·히스토리를 application으로

**Files:**
- Create: `src/relationship_quest_chat/application/errors.py`
- Create: `src/relationship_quest_chat/application/assessment_input.py`
- Create: `src/relationship_quest_chat/application/run_support.py` (상수 + `_history_from_turns`만)
- Modify: `src/relationship_quest_chat/poc_api/service.py` — 정본을 지우고 re-export
- Test: `tests/test_hexagonal_boundaries.py`에 application import 검사 추가하지 말 것 (아직 pipeline이 `poc_api`에 있음)

**Interfaces:**
- Consumes: `SplitChapterSnapshot`, `TurnAssessment` 경로의 기존 `build_assessment_prompt_input` 본문
- Produces:

```python
# application/errors.py
class GenerationFailure(RuntimeError):
    def __init__(self, *, stage: str, turn_unchanged: bool) -> None: ...
    stage: str
    turn_unchanged: bool

class AssessmentBarrierTimeout(RuntimeError):
    def __init__(
        self,
        *,
        run_id: str,
        cutoff_turn: int,
        assessed_through_turn: int,
        waited_seconds: float,
        turn_unchanged: bool = False,
    ) -> None: ...

# application/run_support.py
DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS: float = 10.0
FINAL_BARRIER_POLL_SECONDS: float = 0.25

def history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]: ...

# application/assessment_input.py
def build_assessment_prompt_input(
    snapshot: SplitChapterSnapshot,
    *,
    turn_no: int,
    meeting_context: MeetingContext | None,
    prior_archives: tuple[ChapterDialogueArchive, ...] = (),
) -> AssessmentPromptInput: ...

def pass_archive_of(
    snapshot: SplitChapterSnapshot, quest_session_id: str
) -> ChapterDialogueArchive | None: ...
```

- [ ] **Step 1: Write a unit test that imports the new names**

`tests/test_application_boundaries_exports.py`:

```python
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout,
    GenerationFailure,
)
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    pass_archive_of,
)
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.application.split_runtime import DialogueTurn, SplitChapterRuntime
from relationship_quest_chat.domain.chapter.models import MeetingContext


def test_generation_failure_carries_stage_and_turn_flag() -> None:
    err = GenerationFailure(stage="DIALOGUE", turn_unchanged=True)
    assert err.stage == "DIALOGUE"
    assert err.turn_unchanged is True


def test_history_from_turns_alternates_user_and_character() -> None:
    messages = history_from_turns(
        (
            DialogueTurn(turn_no=1, user_message="안녕", character_dialogue="반가워"),
        )
    )
    assert [item.role.value for item in messages] == ["user", "assistant"]
    assert messages[0].content == "안녕"
    assert messages[1].content == "반가워"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest -q tests/test_application_boundaries_exports.py`

Expected: FAIL — `application.errors` 모듈 없음.

- [ ] **Step 3: Move the implementations**

`errors.py`: `poc_api/service.py`의 `PocGenerationFailure` / `PocFinalBarrierTimeout` 본문을 옮기고 클래스명만 위 시그니처로 바꾼다. `__init__` 메시지에서 `POC` 접두를 뺀다 (`split generation failed at stage=...`).

`run_support.py`: 상수 두 개와 `_history_from_turns` 본문을 `history_from_turns`로 옮긴다.

`assessment_input.py`: `build_assessment_prompt_input` / `pass_archive_of` 본문을 그대로 옮긴다. 내부에서 `history_from_turns`를 쓴다.

`poc_api/service.py` 하단(또는 기존 클래스 자리)에:

```python
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout as PocFinalBarrierTimeout,
    GenerationFailure as PocGenerationFailure,
)
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    pass_archive_of,
)
from relationship_quest_chat.application.run_support import (
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    FINAL_BARRIER_POLL_SECONDS,
    history_from_turns as _history_from_turns,
)
```

`service.py` 안의 기존 클래스/함수 **정의는 삭제**한다. 호출부는 `_history_from_turns` / `PocGenerationFailure` 이름을 그대로 써도 된다 (re-export).

- [ ] **Step 4: Run tests**

Run:

```bash
uv run pytest -q tests/test_application_boundaries_exports.py tests/test_poc_live_generation.py tests/test_chat_worker.py tests/test_chat_generation_worker.py tests/test_wang_pack_runtime.py
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/errors.py \
  src/relationship_quest_chat/application/assessment_input.py \
  src/relationship_quest_chat/application/run_support.py \
  src/relationship_quest_chat/poc_api/service.py \
  tests/test_application_boundaries_exports.py
git commit -m "$(cat <<'EOF'
refactor(application): move generation errors and assessor input

[왜]
워커가 HTTP 패키지에서 예외와 어세서 입력을 가져가 계층이 뒤집혀 있다.

[무엇을]
- GenerationFailure / AssessmentBarrierTimeout 정본을 application에 둔다
- build_assessment_prompt_input / pass_archive_of / history_from_turns를 옮긴다
- poc_api.service는 구 이름으로 re-export한다

[영향]
공개 API 없음. 기존 테스트는 별칭으로 통과한다.
EOF
)"
```

---

### Task 3: 워커가 poc_api를 보지 않게

**Files:**
- Modify: `src/relationship_quest_chat/chat_worker/loop.py`
- Modify: `src/relationship_quest_chat/chat_worker/__main__.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/dialogue.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `tests/test_hexagonal_boundaries.py` (Task 1 테스트를 이 커밋에 포함)
- Modify: `tests/test_chat_generation_worker.py` — `PocFinalBarrierTimeout`를 `AssessmentBarrierTimeout`으로

**Interfaces:**
- Consumes: Task 2 심볼, 아직은 `PocPipelineFactory` (Task 5 전). **예외:** 파이프라인 팩토리는 아직 `poc_api.generation`에 있다. 이 태스크만으로는 워커 `__main__` / `dialogue.py` / `loop.py`가 여전히 `PocPipelineFactory`를 쓴다.

스펙은 워커의 **모든** `poc_api` import를 금지한다. `PocPipelineFactory`가 `poc_api`에 남아 있으면 Task 3만으로 아키텍처 테스트가 통과하지 못한다.

따라서 Task 3은 **팩토리 이름만** `application.pipeline`으로 옮기는 얇은 이전을 포함한다. 이 시점의 `PipelineFactory`는 아직 `adapters.llm`을 부를 수 있다. Task 5가 그 import를 끊는다. Task 3과 5 사이에는 `application → adapters` 검사가 없다.

- [ ] **Step 1: Add `application/pipeline.py` as a move of `PocPipelineFactory` (temporary leak allowed)**

`src/relationship_quest_chat/application/pipeline.py`에 현행 `poc_api/generation.py`의 `PocPipelineFactory` / `PocRoleClients` / `build_role_clients` / `DEFAULT_USER_PROFILE_DISPLAY_NAME` / 모델 상수 / `_role_client`를 **파일 단위로 옮긴다.** 클래스 이름:

```python
DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"

class RoleClients:  # 임시. Task 5에서 ports로 이동
    dialogue: StructuredAuthorClient
    assessor: StructuredAuthorClient
    final: StructuredAuthorClient

class PipelineFactory:
    def __init__(
        self,
        clients: RoleClients | None,
        *,
        content_source: ContentDefinitionSource,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None: ...
    @property
    def user_display_name(self) -> str: ...
    def persona_for(self, persona_revision: str) -> PersonaSpecV5: ...
    def profile_for(self, profile_revision: str) -> ChapterRelationshipProfileSpec: ...
    def make(
        self,
        *,
        persona_revision: str,
        profile_revision: str,
        chapter_id: str,
        assets: ChapterPromptAssets,
        prior_archives: tuple[ChapterDialogueArchive, ...],
        contract: ChapterContract | None = None,
        chapter_definition: ChapterDefinition | None = None,
        prompt_bundle: SplitPromptBundle | None = None,
    ) -> SplitModelPipeline: ...
```

`make` / `_clients_for` 본문은 현행과 byte-동일하게 옮긴다.

`poc_api/generation.py`는 다음만 남긴다:

```python
from relationship_quest_chat.application.pipeline import (
    DEFAULT_USER_PROFILE_DISPLAY_NAME,
    PipelineFactory as PocPipelineFactory,
    RoleClients as PocRoleClients,
    build_role_clients,
)
from relationship_quest_chat.application.pipeline import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
)

__all__ = [
    "ASSESSOR_MODEL_CONFIG_VERSION",
    "DEFAULT_USER_PROFILE_DISPLAY_NAME",
    "DIALOGUE_MODEL_CONFIG_VERSION",
    "FINAL_DIALOGUE_MODEL_CONFIG_VERSION",
    "PocPipelineFactory",
    "PocRoleClients",
    "build_role_clients",
]
```

이 순간 `application/pipeline.py`는 아직 `adapters.llm.factory.build_author_client`와 `dotenv`를 import한다. Task 5가 자른다.

- [ ] **Step 2: Point workers at application**

`chat_worker/loop.py`:

```python
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    pass_archive_of,
)
```

생성자 타입 힌트 `pipeline_factory: PocPipelineFactory` → `PipelineFactory`.

`chat_worker/__main__.py`:

```python
from relationship_quest_chat.application.pipeline import PipelineFactory
...
pipeline_factory = PipelineFactory(None, content_source=content_source)
```

`chat_generation_worker/dialogue.py`:

```python
from relationship_quest_chat.application.errors import AssessmentBarrierTimeout
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.run_support import (
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    FINAL_BARRIER_POLL_SECONDS,
    history_from_turns,
)
```

`PocFinalBarrierTimeout` 참조를 `AssessmentBarrierTimeout`으로, `_history_from_turns(...)`를 `history_from_turns(...)`로 바꾼다.

`chat_generation_worker/__main__.py`:

```python
from relationship_quest_chat.application.pipeline import PipelineFactory
...
pipeline_factory = PipelineFactory(None, content_source=content_source)
```

`tests/test_chat_generation_worker.py`의 `PocFinalBarrierTimeout` import를 `application.errors.AssessmentBarrierTimeout`으로 바꾸고, 테스트 안의 타입/except도 맞춘다.

- [ ] **Step 3: Include Task 1 test and run**

Run:

```bash
uv run pytest -q tests/test_hexagonal_boundaries.py::test_workers_do_not_import_poc_api \
  tests/test_chat_worker.py tests/test_chat_generation_worker.py tests/test_poc_generation.py
```

Expected: 전부 PASS. `test_workers_do_not_import_poc_api`가 초록.

- [ ] **Step 4: Confirm no poc_api string remains in worker packages**

Run: `rg "poc_api" src/relationship_quest_chat/chat_worker src/relationship_quest_chat/chat_generation_worker`

Expected: 매치 없음 (주석 포함). 주석에 `poc_api`가 있으면 “API와 같은 자산” 정도로 고친다.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/pipeline.py \
  src/relationship_quest_chat/poc_api/generation.py \
  src/relationship_quest_chat/chat_worker \
  src/relationship_quest_chat/chat_generation_worker \
  tests/test_hexagonal_boundaries.py \
  tests/test_chat_generation_worker.py
git commit -m "$(cat <<'EOF'
refactor(workers): stop importing poc_api

[왜]
생성·평가 워커가 HTTP 패키지에 묶여 배포 프로세스가 어댑터를 역참조한다.

[무엇을]
- PipelineFactory를 application으로 옮기고 poc_api.generation은 별칭만 남긴다
- 워커는 application.errors / assessment_input / pipeline / run_support만 본다
- 워커→poc_api 금지 테스트를 초록으로 만든다

[영향]
공개 API 없음. 팩토리는 아직 adapters.llm을 직접 부른다(다음 태스크).
EOF
)"
```

---

### Task 4: RoleClientFactory 포트

**Files:**
- Modify: `src/relationship_quest_chat/ports/author.py`
- Create: `src/relationship_quest_chat/adapters/llm/role_clients.py`
- Test: `tests/test_author_adapter_factory.py` 또는 신규 `tests/test_role_client_factory.py`

**Interfaces:**
- Consumes: 현행 `build_role_clients(source, bundle=None) -> PocRoleClients`
- Produces:

```python
# ports/author.py
@dataclass(frozen=True, slots=True)
class RoleClients:
    dialogue: StructuredAuthorClient
    assessor: StructuredAuthorClient
    final: StructuredAuthorClient

class RoleClientFactory(Protocol):
    def clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients: ...
```

`SplitPromptBundle`을 `ports/author.py`가 import하면 domain.prompting.bundles를 포트가 알게 된다. 이미 포트가 `ChatMessage`(domain)를 쓰므로 같은 수준이다.

```python
# adapters/llm/role_clients.py
class EnvRoleClientFactory:
    def __init__(self, source: ContentDefinitionSource) -> None: ...
    def clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients: ...
```

본문은 현행 `build_role_clients` + `_role_client`다 (`load_dotenv`, `apiKeyEnv`).

- [ ] **Step 1: Write the failing test**

`tests/test_role_client_factory.py`:

```python
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.ports.author import RoleClientFactory
from pathlib import Path


def test_env_factory_matches_role_client_factory_protocol() -> None:
    factory = EnvRoleClientFactory(FileContentSource(Path("data")))
    assert isinstance(factory, RoleClientFactory)
```

`RoleClientFactory`가 아직 없으면 FAIL.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest -q tests/test_role_client_factory.py`

Expected: FAIL — `RoleClientFactory` import 실패.

- [ ] **Step 3: Implement port and adapter**

`ports/author.py`에 `RoleClients`와 `RoleClientFactory`를 추가한다. `TYPE_CHECKING`으로 `SplitPromptBundle`을 가져오거나, `clients_for(self, bundle: object)`가 아니라 실제 타입을 쓴다.

`adapters/llm/role_clients.py`에 `poc_api/generation.py` / `application/pipeline.py`의 `build_role_clients` 본문을 옮긴다. `application/pipeline.py`의 `build_role_clients`는 이 어댑터를 **호출하지 않는다** — Task 5에서 제거한다. 이 태스크에서는 어댑터만 추가하고 `application/pipeline.py`는 그대로 둔다.

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q tests/test_role_client_factory.py tests/test_author_adapter_factory.py tests/test_poc_generation.py`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/ports/author.py \
  src/relationship_quest_chat/adapters/llm/role_clients.py \
  tests/test_role_client_factory.py
git commit -m "$(cat <<'EOF'
feat(ports): add RoleClientFactory for LLM client assembly

[왜]
파이프라인 조립이 dotenv와 apiKeyEnv를 application 안에서 읽고 있다.

[무엇을]
- ports.author에 RoleClients / RoleClientFactory를 둔다
- EnvRoleClientFactory가 기존 build_role_clients를 구현한다

[영향]
아직 PipelineFactory는 옛 경로를 쓴다. 다음 태스크에서 포트를 주입한다.
EOF
)"
```

---

### Task 5: PipelineFactory가 포트만 쓰게

**Files:**
- Modify: `src/relationship_quest_chat/application/pipeline.py`
- Modify: `src/relationship_quest_chat/poc_api/generation.py` (re-export 정리)
- Modify: `src/relationship_quest_chat/poc_api/app.py` (`_LazyPipelineFactory`, `_build_default_store`)
- Modify: `src/relationship_quest_chat/chat_worker/__main__.py`
- Modify: `src/relationship_quest_chat/chat_generation_worker/__main__.py`
- Modify: `tests/test_hexagonal_boundaries.py` — `test_application_does_not_import_adapters` 추가

**Interfaces:**
- Consumes: `RoleClientFactory.clients_for`
- Produces: `PipelineFactory.__init__(self, role_clients: RoleClientFactory, *, content_source, user_profile_display_name=...)`

생성자에서 `clients: RoleClients | None` 첫 인자를 없앤다. 조합 루트가 항상 `EnvRoleClientFactory(source)`를 넘긴다.

테스트 더블 `ScriptedPipelineFactory`는 `make` / `persona_for`만 있으면 되므로 생성자를 안 맞춘다.

- [ ] **Step 1: Write the failing application-import test**

`tests/test_hexagonal_boundaries.py`에 추가:

```python
def test_application_does_not_import_adapters_or_poc_api() -> None:
    imported = _imported_modules(SRC / "application")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.adapters")
        or name.startswith("relationship_quest_chat.poc_api")
    }
    assert leaked == set()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py::test_application_does_not_import_adapters_or_poc_api`

Expected: FAIL — `application/pipeline.py`가 `adapters.llm.factory` 또는 `dotenv`를 가져온다.

- [ ] **Step 3: Cut the leak**

`application/pipeline.py`에서 삭제:

- `from relationship_quest_chat.adapters.llm.factory import build_author_client`
- `from dotenv import load_dotenv`
- `import os` (키 조회용)
- `build_role_clients`, `_role_client`
- 모듈 레벨 `RoleClients` dataclass (포트 것을 쓴다)

`PipelineFactory.__init__`:

```python
def __init__(
    self,
    role_clients: RoleClientFactory,
    *,
    content_source: ContentDefinitionSource,
    user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
) -> None:
    self._role_clients = role_clients
    self._source = content_source
    self._user_display_name = user_profile_display_name
    self._personas: dict[str, PersonaSpecV5] = {}
    self._profiles: dict[str, ChapterRelationshipProfileSpec] = {}
    self._legacy_compiler = SplitPromptCompiler(writer_register="v2")
```

`_clients_for`:

```python
def _clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients:
    return self._role_clients.clients_for(bundle)
```

조합 루트:

```python
# poc_api/app.py _LazyPipelineFactory._ensure / _build_default_store
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.pipeline import PipelineFactory

PipelineFactory(EnvRoleClientFactory(content_source), content_source=content_source)
```

워커 `__main__.py` 두 곳도 동일.

`poc_api/generation.py`의 `build_role_clients` re-export는 `adapters.llm.role_clients`의 함수로 돌리거나 삭제한다. `tests/test_poc_generation.py`가 `poc_api.generation.build_role_clients`를 쓰면 어댑터 경로로 바꾼다.

`None`을 넘기던 `PocPipelineFactory(None, content_source=...)` 호출을 전부 고친다.

검색: `PocPipelineFactory(` 와 `PipelineFactory(None`

- [ ] **Step 4: Run tests**

Run:

```bash
uv run pytest -q tests/test_hexagonal_boundaries.py tests/test_role_client_factory.py \
  tests/test_poc_generation.py tests/test_poc_api_app.py tests/test_chat_worker.py \
  tests/test_chat_generation_worker.py tests/test_poc_live_generation.py
```

Expected: PASS. `test_application_does_not_import_adapters_or_poc_api` 초록.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/pipeline.py \
  src/relationship_quest_chat/poc_api/generation.py \
  src/relationship_quest_chat/poc_api/app.py \
  src/relationship_quest_chat/chat_worker/__main__.py \
  src/relationship_quest_chat/chat_generation_worker/__main__.py \
  tests/test_hexagonal_boundaries.py tests/test_poc_generation.py
git commit -m "$(cat <<'EOF'
refactor(application): inject RoleClientFactory into PipelineFactory

[왜]
application이 adapters.llm과 dotenv를 직접 읽어 헥사고날 화살표가 깨진다.

[무엇을]
- PipelineFactory는 RoleClientFactory.clients_for만 호출한다
- EnvRoleClientFactory는 app/워커 엔트리가 주입한다

[영향]
PocPipelineFactory(None, ...) 호출 형태가 사라진다. 공개 HTTP 불변.
EOF
)"
```

---

### Task 6: PocRunStore를 유스케이스 서비스로 분할

**Files:**
- Modify: `src/relationship_quest_chat/application/run_support.py` — `AppContext`, `RunRecord`, 재수화
- Create: `src/relationship_quest_chat/application/catalog.py`
- Create: `src/relationship_quest_chat/application/journey.py`
- Create: `src/relationship_quest_chat/application/turn_intake.py`
- Create: `src/relationship_quest_chat/application/chapter_close.py`
- Create: `src/relationship_quest_chat/application/run_query.py`
- Modify: `src/relationship_quest_chat/poc_api/service.py` — 위임 껍데기
- Test: 기존 `tests/test_poc_*` (시그니처 유지가 회귀 테스트)

**Interfaces:**
- Consumes: 현행 `PocRunStore` 공개 메서드
- Produces:

```python
# application/run_support.py
@dataclass
class AppContext:
    repository: SplitRunRepository
    pipeline_factory: PipelineFactory
    content_source: ContentDefinitionSource
    runtime: SplitChapterRuntime
    runs: dict[str, RunRecord]
    pending_assessments: dict[str, PendingAssessment]
    assessment_mode: str
    final_barrier_timeout_seconds: float
    include_debug: bool

class CatalogService:
    def __init__(self, ctx: AppContext) -> None: ...
    def list_characters(self) -> list[dict[str, Any]]: ...
    def character_catalog(self, character_id: str) -> dict[str, Any]: ...

class JourneyService:
    def create(self, *, character_id: str, chapter_id: str, ...) -> dict[str, Any]: ...
    def character_journey(self, character_id: str, *, user_id: str) -> dict[str, Any]: ...
    def resume_or_create_session(self, ...) -> dict[str, Any]: ...
    def carryover_options(self, ...) -> dict[str, Any]: ...
    def playthrough_history(self, ...) -> dict[str, Any]: ...
    def playthrough_runs(self, ...) -> dict[str, Any]: ...

class TurnIntake:
    def accept_message(self, run_id: str, user_message: str, *, user_id: str, client_message_id: str | None) -> dict[str, Any]: ...
    def send_message(self, run_id: str, user_message: str, *, user_id: str, client_message_id: str | None = None, on_sentence: Callable[[str], None] | None = None, allow_terminal_route: bool = True) -> dict[str, Any]: ...

class ChapterClose:
    def finalize(self, run_id: str, *, user_id: str, client_action_id: str) -> dict[str, Any]: ...

class RunQuery:
    def get(self, run_id: str, *, user_id: str) -> dict[str, Any]: ...
    def generation_events(self, run_id: str, *, user_id: str, after_event_id: int = 0) -> tuple[TurnOutputEvent, ...]: ...
    def latest_generation_job(self, run_id: str, *, user_id: str): ...
```

메서드 본문은 `PocRunStore`에서 **잘라 옮긴다.** 새로 짜지 않는다. `self._repository`는 `self._ctx.repository` (또는 서비스가 `ctx`를 필드로 들고 `self._repository` 프로퍼티)로 치환한다.

이동 표:

| 서비스 | `PocRunStore`에서 가져올 메서드 |
|---|---|
| `CatalogService` | `list_characters`, `character_catalog`, `_catalog_entry` |
| `JourneyService` | `create`, `character_journey`, `resume_or_create_session`, `_passed_predecessor_archives`, `_latest_passed_predecessor_id`, `_quest`, `_quest_with_release`, `_binding`, `_resolve_carryover`, `_has_eligible_carryover`, `_lineage_has_open_run`, `_lineage_chain`, `carryover_options`, `playthrough_history`, `playthrough_runs` |
| `TurnIntake` | `accept_message`, `send_message`, `_enqueued_turn_dto`, `_await_assessment_barrier`, `_replay`, `_retry_pending_assessment`, `_route` |
| `ChapterClose` | `finalize`, `_handle_final`, `_handle_final_enqueued`, `_retry_final`, `_resume_no_proposal_settlement`, `_resume_settlement`, `_complete_final` |
| `RunQuery` | `get`, `generation_events`, `latest_generation_job`, `_dto` |
| `run_support` | `RunRecord`, `PendingAssessment`, `opening_line_for`, `_require`, `_record`, `_sync`, `_rehydrate`, `_records_for`, `_resolve_meeting_context`, `_session_run_id`, `_axes`, `_generation_payload`, `_reaction`, `_poc_response_context`, `_archive_digest`, `_prompt_version_pins`, `_model_config_pins`, `_generation_pins`, `default_content_source`, `_pipeline_for` |

`TurnIntake`과 `ChapterClose`가 `_await_assessment_barrier` / `_resume_settlement`를 공유하면 `run_support`에 한 함수로 둔다. 복사하지 않는다.

`PocRunStore.__init__`는 `AppContext`와 서비스 다섯을 만들고, 공개 메서드는 한 줄 위임이다.

```python
def list_characters(self) -> list[dict[str, Any]]:
    return self._catalog.list_characters()

def accept_message(self, run_id: str, user_message: str, **kwargs) -> dict[str, Any]:
    return self._turns.accept_message(run_id, user_message, **kwargs)
```

새 분기를 껍데기에 넣지 않는다.

- [ ] **Step 1: Write a facade-delegation test first**

`tests/test_poc_store_facade.py`:

```python
from relationship_quest_chat.poc_api.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory, StubDialogue, StubAssessment, simple_assessment


def test_store_list_characters_still_returns_published_packs() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    ids = {row["characterId"] for row in store.list_characters()}
    assert "han-seoyun" in ids
    assert "wang-dagyeong" in ids
```

이 테스트는 옮기기 **전에도** 통과한다. 옮긴 뒤에도 통과해야 한다 (회귀 고정). 먼저 실행해 초록인 것을 확인한다.

Run: `uv run pytest -q tests/test_poc_store_facade.py`

Expected: PASS (현재 구현)

- [ ] **Step 2: Move shared handle code into `run_support`**

`RunRecord`, `PendingAssessment`, `_rehydrate`, `_require`, `_record`, `_sync`, `opening_line_for`, `_resolve_meeting_context`, `_pipeline_for`를 `run_support.py`로 옮긴다. `AppContext`를 도입하고 이 함수들이 `ctx`를 받게 한다. `service.py`는 잠시 `from application.run_support import *`로 컴파일되게 둔 다음, 다음 스텝에서 본문을 비운다.

중간 상태에서 스위트가 깨지면 그 파일만 고친다. 동작 변경 금지.

- [ ] **Step 3: Move one service at a time, keep the suite green**

순서: `catalog` → `run_query` → `journey` → `turn_intake` → `chapter_close`.

각 파일을 옮긴 뒤:

```bash
uv run pytest -q tests/test_poc_character_catalog.py tests/test_poc_api_service.py tests/test_wang_pack_runtime.py
```

`journey` 다음:

```bash
uv run pytest -q tests/test_poc_journey.py tests/test_poc_carryover_lineage.py tests/test_poc_chapter_lock.py
```

`turn_intake` / `chapter_close` 다음:

```bash
uv run pytest -q tests/test_poc_live_generation.py tests/test_async_turn_output_api.py tests/test_poc_api_app.py
```

- [ ] **Step 4: Run the broader suite**

Run:

```bash
uv run pytest -q tests/test_poc_store_facade.py tests/test_poc_*.py tests/test_wang_pack_runtime.py \
  tests/test_async_turn_output_api.py tests/test_chat_worker.py tests/test_hexagonal_boundaries.py
```

Expected: PASS. `service.py`의 공개 메서드 본문이 위임만 있는지 눈으로 확인한다.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/*.py \
  src/relationship_quest_chat/poc_api/service.py \
  tests/test_poc_store_facade.py
git commit -m "$(cat <<'EOF'
refactor(application): split PocRunStore into use-case services

[왜]
카탈로그·세션·턴·정산이 한 클래스에 있어 배포 조립층의 변경 반경이 항상 같다.

[무엇을]
- Catalog/Journey/TurnIntake/ChapterClose/RunQuery로 본문을 옮긴다
- PocRunStore는 같은 시그니처의 위임 껍데기다

[영향]
공개 HTTP 불변. 기존 test_poc_*는 껍데기를 그대로 부른다.
EOF
)"
```

---

### Task 7: 남은 경계 테스트와 전체 스위트

**Files:**
- Modify: `tests/test_hexagonal_boundaries.py`
- Modify: 스펙 상태 줄은 이미 APPROVED. 플랜 체크만.

**Interfaces:**
- Produces: `test_domain_does_not_import_outer_layers`, `test_storage_llm_content_do_not_import_poc_api`

- [ ] **Step 1: Write the remaining architecture tests**

```python
def test_domain_does_not_import_outer_layers() -> None:
    imported = _imported_modules(SRC / "domain")
    leaked = {
        name
        for name in imported
        if name.startswith("relationship_quest_chat.application")
        or name.startswith("relationship_quest_chat.poc_api")
        or name.startswith("relationship_quest_chat.adapters")
    }
    assert leaked == set()


def test_storage_llm_content_do_not_import_poc_api() -> None:
    imported = set()
    for name in ("storage", "llm", "content"):
        imported |= _imported_modules(SRC / "adapters" / name)
    leaked = {
        name
        for name in imported
        if name == "relationship_quest_chat.poc_api"
        or name.startswith("relationship_quest_chat.poc_api.")
    }
    assert leaked == set()
```

- [ ] **Step 2: Run architecture tests**

Run: `uv run pytest -q tests/test_hexagonal_boundaries.py`

Expected: PASS 4개. 실패하면 해당 import를 포트/application으로 고친다. 테스트를 느슨하게 만들지 않는다.

- [ ] **Step 3: Run the default suite**

Run: `uv run pytest -q && uv run ruff check .`

Expected: 전부 PASS.

- [ ] **Step 4: Confirm worker packages still have no poc_api**

Run: `rg "poc_api" src/relationship_quest_chat/chat_worker src/relationship_quest_chat/chat_generation_worker src/relationship_quest_chat/application`

Expected: `application`과 워커에 `poc_api` / `adapters` import 없음.

- [ ] **Step 5: Commit**

```bash
git add tests/test_hexagonal_boundaries.py
git commit -m "$(cat <<'EOF'
test(architecture): lock hexagonal import rules

[왜]
유스케이스 분할 뒤에도 워커·application이 poc_api/adapters를 다시 보면 경계가 무너진다.

[무엇을]
- domain / application / 워커 / storage·llm·content 금지 import를 테스트로 고정한다

[영향]
테스트만. 런타임 동작 없음.
EOF
)"
```

---

## Spec coverage

| 스펙 | 태스크 |
|---|---|
| §1 워커 → poc_api 금지 | 1, 3, 7 |
| §1 application → adapters/poc_api 금지 | 5, 7 |
| §1 domain 바깥 금지 | 7 |
| §1 storage/llm/content → poc_api 금지 | 7 |
| §4 유스케이스 모듈 | 6 |
| §5 RoleClientFactory | 4, 5 |
| §6 껍데기 PocRunStore | 6 |
| §7 워커 import 표 | 3, 5 |
| §8 콘텐츠 승격 안 함 | Global Constraints |
| §9 아키텍처 테스트 | 1, 5, 7 |
| §10 이전 순서 | Task 2→3→4→5→6 |
| §11 예외 의미 유지 | 2 |
| §12 완료 정의 | 7 |
