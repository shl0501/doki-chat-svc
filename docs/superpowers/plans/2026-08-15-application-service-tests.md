# Application Service Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 파사드 없이 application 서비스를 조립하고, 공개 메서드를 직접 부르는 테스트를 몇 개 추가한다.

**Architecture:** `assemble_application`이 RunHandle·다섯 서비스 배선의 정본이다. `PocRunStore`는 adapter 기본값(파일 source, in-memory repo)만 고른 뒤 그 함수를 호출한다. 새 테스트는 `poc_api`를 import하지 않는다. 기존 `test_poc_*`는 그대로 둔다.

**Tech Stack:** 기존 `application/` 패키지, `InMemorySplitRunRepository`, `FileContentSource`, `ScriptedPipelineFactory`, pytest, AST 경계 테스트.

## Global Constraints

- 스펙: `docs/superpowers/specs/2026-08-15-application-service-tests-design.md`
- `test_poc_*` 일괄 이전·삭제 금지
- `PocRunStore` 공개 시그니처 불변 (`_repository` / `_runs` 별칭 포함)
- 공개 HTTP·DTO·SSE 불변
- `application` → `poc_api` / `adapters.*` import 금지
- `assemble_application`은 `repository`를 필수로 받는다. in-memory 기본값은 파사드에 남긴다
- 정산·배리어·replay 알고리즘 변경 금지
- `set_recovery` 유지 (조립 전용)
- 커밋 메시지: `.gitmessage`. `Refs:` 없음
- 작업 디렉터리: `.worktrees/hexagonal-application-boundary` (`feat/hexagonal-application-boundary`)

## File map

| 파일 | 책임 |
|---|---|
| `application/assembly.py` | `ApplicationServices`, `assemble_application` |
| `poc_api/service.py` | 기본 source/repo 선택 후 assemble 호출 |
| `tests/test_application_services.py` | 파사드 없이 catalog/journey/replay/finalize |
| `tests/test_hexagonal_boundaries.py` | 새 테스트 파일이 `poc_api`를 안 보는지 |

---

### Task 1: 조립을 application으로 옮긴다

**Files:**
- Create: `src/relationship_quest_chat/application/assembly.py`
- Modify: `src/relationship_quest_chat/poc_api/service.py` (`PocRunStore.__init__`)
- Test: `tests/test_application_services.py` (이 태스크에서 파일 생성 + catalog 1개)
- Test: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Consumes: 지금 `PocRunStore.__init__`이 만드는 배선 (`AppContext` → `RunHandle` → query/close/turns/catalog/journey, `close.set_recovery(turns)`)
- Produces:

```python
@dataclass(frozen=True, slots=True)
class ApplicationServices:
    ctx: AppContext
    handle: RunHandle
    catalog: CatalogService
    journey: JourneyService
    query: RunQuery
    turns: TurnIntake
    close: ChapterClose

def assemble_application(
    *,
    pipeline_factory: PipelineFactory,
    content_source: ContentDefinitionSource,
    repository: SplitRunRepository,
    assessment_mode: str = ASSESSMENT_MODE_INLINE,
    final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    include_debug: bool = True,
) -> ApplicationServices: ...
```

- [ ] **Step 1: 파사드 없이 카탈로그를 읽는 실패 테스트를 쓴다**

`tests/test_application_services.py`:

```python
from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemorySplitRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import CharacterNotFound
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    assessment_mode: str = "inline",
):
    source = FileContentSource(REPO / "data")
    repository = InMemorySplitRunRepository(content_source=source)
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_source=source,
        repository=repository,
        assessment_mode=assessment_mode,
    )


def test_catalog_lists_published_packs_without_poc_run_store() -> None:
    services = application_services()
    ids = [row["characterId"] for row in services.catalog.list_characters()]
    assert ids == ["han-seoyun", "wang-dagyeong"]
```

- [ ] **Step 2: 테스트가 실패하는지 확인한다**

Run: `uv run pytest tests/test_application_services.py::test_catalog_lists_published_packs_without_poc_run_store -v`

Expected: FAIL — `application.assembly` 모듈 없음

- [ ] **Step 3: `assemble_application`을 구현하고 파사드가 그걸 쓰게 한다**

`src/relationship_quest_chat/application/assembly.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.catalog import CatalogService
from relationship_quest_chat.application.chapter_close import ChapterClose
from relationship_quest_chat.application.journey import JourneyService
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_handle import AppContext, RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
)
from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.application.turn_intake import TurnIntake
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource
from relationship_quest_chat.ports.split_run_repository import SplitRunRepository


@dataclass(frozen=True, slots=True)
class ApplicationServices:
    ctx: AppContext
    handle: RunHandle
    catalog: CatalogService
    journey: JourneyService
    query: RunQuery
    turns: TurnIntake
    close: ChapterClose


def assemble_application(
    *,
    pipeline_factory: PipelineFactory,
    content_source: ContentDefinitionSource,
    repository: SplitRunRepository,
    assessment_mode: str = ASSESSMENT_MODE_INLINE,
    final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    include_debug: bool = True,
) -> ApplicationServices:
    if assessment_mode not in {ASSESSMENT_MODE_INLINE, ASSESSMENT_MODE_ENQUEUE}:
        raise ValueError(f"unknown assessment mode: {assessment_mode}")
    ctx = AppContext(
        repository=repository,
        pipeline_factory=pipeline_factory,
        content_source=content_source,
        runtime=SplitChapterRuntime(),
        runs={},
        pending_assessments={},
        assessment_mode=assessment_mode,
        final_barrier_timeout_seconds=final_barrier_timeout_seconds,
        include_debug=include_debug,
    )
    handle = RunHandle(ctx)
    query = RunQuery(handle)
    close = ChapterClose(handle, query)
    turns = TurnIntake(handle, query, settlement=close)
    close.set_recovery(turns)
    return ApplicationServices(
        ctx=ctx,
        handle=handle,
        catalog=CatalogService(handle),
        journey=JourneyService(handle, query),
        query=query,
        turns=turns,
        close=close,
    )
```

`PocRunStore.__init__`에서 서비스 생성 블록을 아래로 교체한다. `pipeline_factory is None` 검사, source 해석, `repository is None`이면 `InMemorySplitRunRepository` — 이 세 가지는 파사드에 남긴다. `assessment_mode` 검증은 assemble로 옮긴다(호출이 한 번이므로 파사드에서 중복하지 않는다).

```python
        self._app = assemble_application(
            pipeline_factory=pipeline_factory,
            content_source=resolved_source,
            repository=repository,
            assessment_mode=assessment_mode,
            final_barrier_timeout_seconds=final_barrier_timeout_seconds,
            include_debug=include_debug,
        )
        self._ctx = self._app.ctx
        self._handle = self._app.handle
        self._query = self._app.query
        self._close = self._app.close
        self._turns = self._app.turns
        self._catalog = self._app.catalog
        self._journey = self._app.journey
```

기존 `@property _repository` / `_runs` / `_pending_assessments` 는 `self._ctx`를 읽으므로 그대로 둔다.

`service.py` 상단에 `from relationship_quest_chat.application.assembly import assemble_application`를 추가한다.

- [ ] **Step 4: 새 테스트와 기존 파사드 테스트가 통과하는지 확인한다**

Run:

```bash
uv run pytest tests/test_application_services.py::test_catalog_lists_published_packs_without_poc_run_store tests/test_poc_store_facade.py tests/test_poc_api_service.py tests/test_hexagonal_boundaries.py -q
```

Expected: PASS. `test_application_does_not_import_adapters_or_poc_api`도 통과해야 한다 — `assembly.py`가 `adapters`/`poc_api`를 import하면 실패다.

- [ ] **Step 5: Commit**

```bash
git add src/relationship_quest_chat/application/assembly.py \
  src/relationship_quest_chat/poc_api/service.py \
  tests/test_application_services.py
git commit -m "$(cat <<'EOF'
refactor(application): extract assemble_application

[왜]
서비스 배선이 PocRunStore에만 있어 테스트가 파사드 없이
CatalogService를 만들 수 없다. 조립 정본이 adapter에 있으면
껍데기를 지울 때 테스트가 한꺼번에 끊긴다.

[무엇을]
- assemble_application을 application에 둔다
- PocRunStore는 기본 source/repo만 고른 뒤 그 함수를 호출한다

[영향]
공개 시그니처 불변. _repository/_runs 별칭 유지.
EOF
)"
```

---

### Task 2: journey 생성과 예외를 서비스에서 직접 고정한다

**Files:**
- Modify: `tests/test_application_services.py`
- Modify: `tests/test_hexagonal_boundaries.py`

**Interfaces:**
- Consumes: Task 1의 `application_services()`, `ApplicationServices.journey`
- Produces: `test_journey_create_returns_chapter_dto`, `test_journey_unknown_character_is_character_not_found`, `test_application_service_tests_do_not_import_poc_api`

- [ ] **Step 1: 실패 테스트를 추가한다**

`tests/test_application_services.py`에:

```python
def test_journey_create_returns_chapter_dto() -> None:
    services = application_services()
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    assert created["characterId"] == "han-seoyun"
    assert created["chapter"]["chapterId"] == "FIRST_MEETING_CAFE"
    assert created["runId"]


def test_journey_unknown_character_is_character_not_found() -> None:
    services = application_services()
    try:
        services.journey.create(
            character_id="no-such-character",
            chapter_id="FIRST_MEETING_CAFE",
        )
    except CharacterNotFound as exc:
        assert "no-such-character" in str(exc)
    else:
        raise AssertionError("expected CharacterNotFound")
```

`tests/test_hexagonal_boundaries.py` 끝에:

```python
def test_application_service_tests_do_not_import_poc_api() -> None:
    imported = _imported_modules(
        Path(__file__).resolve().parent / "test_application_services.py"
    )
    leaked = {
        name
        for name in imported
        if name == "relationship_quest_chat.poc_api"
        or name.startswith("relationship_quest_chat.poc_api.")
    }
    assert leaked == set()
```

`_imported_modules`는 디렉터리를 받는다. 파일 하나면 그 함수를 파일에도 쓰이게 고친다.

```python
def _imported_modules(root: Path) -> set[str]:
    found: set[str] = set()
    paths = [root] if root.is_file() else root.rglob("*.py")
    for path in paths:
        tree = ast.parse(path.read_text(), filename=str(path))
        ...
```

기존 `test_workers_do_not_import_poc_api` 등은 디렉터리를 넘기므로 `rglob` 분기가 그대로 동작해야 한다.

- [ ] **Step 2: 테스트를 돌린다**

Run:

```bash
uv run pytest tests/test_application_services.py tests/test_hexagonal_boundaries.py -q
```

Expected: `test_journey_*` PASS (`assemble`가 이미 journey를 만든다). `test_application_service_tests_do_not_import_poc_api`는 `_imported_modules`가 파일을 받을 수 있게 고친 뒤에 PASS. `test_application_services.py`에 `from relationship_quest_chat.poc_api`가 있으면 FAIL — 헬퍼는 `application.assembly`만 쓴다.

- [ ] **Step 3: `_imported_modules`가 파일을 받도록 고친다 (Step 1에 포함). 통과를 확인한다**

Run: `uv run pytest tests/test_hexagonal_boundaries.py tests/test_application_services.py -q`

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add tests/test_application_services.py tests/test_hexagonal_boundaries.py
git commit -m "$(cat <<'EOF'
test(application): call JourneyService without PocRunStore

[왜]
create/404가 파사드를 통해서만 검증되면 CharacterNotFound가
다시 KeyError로 바뀌어도 HTTP 테스트가 아니면 안 들킨다.

[무엇을]
- journey.create와 CharacterNotFound를 서비스에서 직접 고정한다
- test_application_services가 poc_api를 import하지 못하게 잠근다

[영향]
테스트만. 제품 동작 없음.
EOF
)"
```

---

### Task 3: replay와 finalize를 공개 메서드로 직접 부른다

**Files:**
- Modify: `tests/test_application_services.py`

**Interfaces:**
- Consumes: `ApplicationServices.turns.replay`, `ApplicationServices.close.finalize`, `ApplicationServices.handle.require`
- Produces: `test_turn_replay_returns_stored_dialogue_without_new_turn`, `test_finalize_replays_the_same_client_action_id`

- [ ] **Step 1: 실패 테스트를 추가한다**

```python
def test_turn_replay_returns_stored_dialogue_without_new_turn() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )
    run_id = created["runId"]
    sent = services.turns.send_message(
        run_id,
        "오늘 날씨가 참 좋네요.",
        client_message_id="cmid-replay-1",
    )
    rec = services.handle.require(run_id)
    replayed = services.turns.replay(rec, "cmid-replay-1")
    missing = services.turns.replay(rec, "cmid-never")

    assert sent["characterDialogue"] == "저도 그 생각 자주 해요."
    assert replayed is not None
    assert replayed["characterDialogue"] == sent["characterDialogue"]
    assert replayed["turn"]["used"] == sent["turn"]["used"]
    assert all(delta == 0 for delta in replayed["relationship"]["deltas"].values())
    assert missing is None
    assert pipeline.dialogue_prompt_inputs  # send만 소비. replay는 provider를 안 부름
    assert len(pipeline.dialogue_prompt_inputs) == 1


def test_finalize_replays_the_same_client_action_id() -> None:
    pipeline = ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 같이 뮤지컬 보러 가실래요?")],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )
    run_id = created["runId"]
    first = services.close.finalize(run_id, client_action_id="action-1")
    second = services.close.finalize(run_id, client_action_id="action-1")

    assert first["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."
    assert second["characterDialogue"] == first["characterDialogue"]
    assert first["settlement"] is not None
    assert second["settlement"]["digest"] == first["settlement"]["digest"]
    assert len(pipeline.user_final_calls) == 1
    assert len(pipeline.final_prompt_inputs) == 1
```

DTO 키 `characterDialogue` / `turn.used` / `relationship.deltas` / `settlement.digest`는 지금 `RunQuery._dto`와 `test_poc_live_generation.py`가 쓰는 키다. 새 키를 만들지 않는다.

첫 턴 없이 `finalize`하는 것은 현재 `ChapterClose.finalize` 계약이다 (`test_poc_live_generation.py`의 one-click finalize와 같다).

- [ ] **Step 2: 테스트를 돌려 실패 또는 통과를 본다**

Run: `uv run pytest tests/test_application_services.py::test_turn_replay_returns_stored_dialogue_without_new_turn tests/test_application_services.py::test_finalize_replays_the_same_client_action_id -v`

Expected: 구현이 이미 공개 메서드이므로 **PASS**여야 한다. FAIL이면 DTO 키를 추측으로 고치지 말고 `send_message`/`finalize` 실제 반환을 print하지 말고 `tests/test_poc_live_generation.py`의 같은 경로 assertion을 본다.

`finalize`가 첫 턴 없이 HOLD/FAIL로 닫히더라도 `characterDialogue`와 멱등은 유지돼야 한다. 대사가 비면 `test_poc_live_generation.py`의 `test_finalize_route_passes_one_click_action_id` / live finalize 테스트를 기준으로 키를 맞춘다. 정산 결과를 PASS로 바꾸려고 assessor 스크립트를 늘리지 않는다 — 이 테스트의 대상은 **직접 호출과 멱등**이지 Golden outcome이 아니다.

- [ ] **Step 3: 전체 회귀**

Run:

```bash
uv run ruff check src tests
uv run pytest -q
```

Expected: ruff 통과, 기존 스위트 + 새 테스트 전부 PASS (`test_poc_*` 삭제 없음).

- [ ] **Step 4: Commit**

```bash
git add tests/test_application_services.py
git commit -m "$(cat <<'EOF'
test(application): call replay and finalize on services

[왜]
replay/handle_final이 send_message/finalize 안에서만 호출되면
프로토콜 공개 메서드가 깨져도 파사드 테스트가 우회한다.

[무엇을]
- TurnIntake.replay를 require한 rec로 직접 부른다
- ChapterClose.finalize 멱등을 파사드 없이 고정한다

[영향]
테스트만. 제품 동작 없음.
EOF
)"
```

---

## Spec coverage

| 스펙 | 태스크 |
|---|---|
| `assemble_application` + `ApplicationServices` | Task 1 |
| `PocRunStore`가 assemble만 호출, 별칭 유지 | Task 1 |
| catalog 직접 호출 | Task 1 |
| journey create + `CharacterNotFound` | Task 2 |
| 새 테스트가 `poc_api`를 import하지 않음 | Task 2 |
| `turns.replay` 직접 호출 | Task 3 |
| `close.finalize` 멱등 | Task 3 |
| `test_poc_*` 유지 | 전 태스크 (삭제 단계 없음) |
| application → adapters/poc_api 금지 | Task 1 Step 4, Task 2 경계 테스트 |
