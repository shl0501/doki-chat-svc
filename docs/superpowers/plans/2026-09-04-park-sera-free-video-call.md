# 박세라 연인 단계 자율 영상통화(FREE_CHAT) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 박세라 3챕터를 PASS한 사용자가 배경을 골라 세라와 턴 제한·평가 없이 통화하고, 통화마다 새 run이 이전 전사 전부를 이어받게 한다.

**Architecture:** quest의 4번째 챕터(`runtime.mode=FREE_CHAT`)로 저작한다. 런타임은 "통화"를 모른다 — `turn_limit=None`이면 예산 없음, `terminal_action=None`/`gate_table=None`이면 router·정산 없음, bundle `assessment=None`이면 assessor·enqueue 없음. `mode`를 읽는 곳은 파서 검증, 컴파일러의 bundle 검증, 프롬프트 턴 블록 선택 세 곳뿐이다. 통화 run은 **COMPLETED playthrough**(ch3 PASS로 닫힌 것)에 붙고, 끊기는 새 `POST /v1/runs/{id}/end`, 접속은 항상 새 run이다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core + Alembic, pytest (`uv run pytest -q`), ruff, `relationship-quest-content` CLI.

**Spec:** `docs/superpowers/specs/2026-09-03-park-sera-free-video-call-design.md` (이 plan의 §0 "spec 대비 확정 편차"가 spec보다 우선한다 — spec에도 반영 커밋함).

## Global Constraints

- 발행된 revision 파일은 제자리 수정 금지. 모든 콘텐츠는 새 revision 파일이다.
- 기존 챕터(6+ 서빙 챕터)의 프롬프트 wire는 byte-동일해야 한다: `uv run python scripts/freeze_served_wire.py` 재실행 diff는 **새 chapter 항목 추가만** 있어야 한다.
- 새 `if mode == FREE_CHAT` 분기를 런타임(`application/`, `adapters/storage/`, worker)에 넣지 않는다. 값 부재(`None`)로만 분기한다.
- 커밋 메시지는 CLAUDE.md §10 템플릿(`[왜]/[무엇을]/[영향]`) + `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` + `Claude-Session: https://claude.ai/code/session_01WvokvQGarKiuTyZvbJ9j2s`.
- 게이트: 각 태스크 끝에 `uv run ruff check . && uv run pytest -q` (서빙 레인). PG 테스트는 `RQC_DATABASE_URL`이 있을 때만 돈다(`docker compose up -d postgres` 후 `scripts/postgres_gate.py` 참조).
- 챕터 4 chapterUid는 api-svc 원장 발급이 정본. 이 plan은 로컬 UUID `a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10`을 쓰고, 발행 전 `[확인]`으로 교체한다.
- 브랜치: `feature/park-sera-free-video-call` (spec 커밋 2개가 이미 있음).

## §0. spec 대비 확정 편차 (조사 결과)

1. **frame v13은 만들지 않는다.** loader가 "활성 quest 전부가 frame 하나"를 강제해 v13은 5캐릭터 15번들 재발급(bump)을 부른다. 대신 통화용 턴 블록은 bundle의 `dialogue.turnBlock`/`dialogue.openingBlock`(선택 필드)이 소유한다. 챕터 고유 산문이므로 bundle이 맞다. `[CURRENT_SCENE]`에 `background=` 줄도 넣지 않는다 — 배경은 선택된 자산의 `sceneFacts` 첫 줄이 이미 말한다.
2. **통화 run은 COMPLETED playthrough에 붙는다.** ch3 PASS는 지금처럼 playthrough를 COMPLETED로 닫는다(`journey.capabilities.freeChat.unlocked`가 이미 그 사실을 노출한다). `completing_playthrough`·`_next_chapter_uid`·`next_chapter_id`는 `turn_limit is None`인 챕터를 건너뛴다 — ch3 정산 응답은 불변. 저장소는 `gate_table is None`인 run을 COMPLETED playthrough에, 그리고 playthrough의 release와 다른 release로도 받는다(옛 release로 완주한 사용자도 통화 가능).
3. **계보는 `carryover_from_run_id` 체인이다.** 워커·재수화가 이미 그 체인을 따라 archive를 모은다. 통화 run의 `carryover_from_run_id`는 직전 통화(없으면 ch3 PASS run)이고, archive 투영은 `lineage_archive_of()`가 PASS run/통화 run을 구분 없이 처리한다.
4. **배경 자산은 `ChapterContent.background_assets`로 실려 run 생성 시 선택되고 `chapter_runs.background`에 pin된다.** 파이프라인 캐시 키와 워커 `_pipeline_for`에 background가 들어간다.
5. **assessor 부재는 `assessor_version=None`이다.** bundle `assessment: null` → `PersistedRun.assessor_version=None` → 저장소 `_enqueue` 생략. `send_message`의 `enqueue_assessment`도 같은 값에서 파생.
6. **terminal delivery 이벤트(`FREE_CHAT_ENDED`)는 만들지 않는다.** 끊기는 api-server가 직접 부르므로 알릴 상대가 없다.
7. `initialState: null`은 도메인에서 `RelationshipState(stage=entry_stage)`(기본 축값)로 채운다. snapshot이 state 객체를 요구하기 때문이며, assessment가 없으니 값은 바뀌지 않는다.

## File Structure

| 파일 | 책임 |
|---|---|
| `src/relationship_quest_chat/domain/chapter/definitions.py` | `ChapterMode`, nullable terminal/gate/versions, `turn_limit: int \| None`, `scene.backgrounds` |
| `src/relationship_quest_chat/domain/chapter/contract.py` | `ChapterContract.turn_limit/terminal_action/gate_table/…: … \| None`, `mode` |
| `src/relationship_quest_chat/domain/prompting/bundles.py` | `dialogue.turnBlock/openingBlock` 선택, `assessment`/`finalDialogue` nullable |
| `src/relationship_quest_chat/domain/prompting/split_writer.py`, `split_dialogue.py`, `split_opening.py` | 턴 블록 선택(bundle override) |
| `src/relationship_quest_chat/domain/prompting/modular_frames.py` | FREE_CHAT archive 체인 검증 완화 |
| `src/relationship_quest_chat/domain/chapter/transcript.py` | `build_free_chat_archive()` |
| `src/relationship_quest_chat/application/assessment_input.py` | `lineage_archive_of()` |
| `src/relationship_quest_chat/application/chapter_runtime.py` | 예산 None, `end_without_settlement()` |
| `src/relationship_quest_chat/application/chapter_end.py` (신규) | `ChapterEnd.end()` use case |
| `src/relationship_quest_chat/application/turn_intake.py`, `run_query.py`, `chapter_close.py`, `journey.py`, `run_handle.py`, `pipeline.py`, `catalog.py` | 값 부재 분기·통화 세션 생성·배경 plumbing |
| `src/relationship_quest_chat/ports/chapter_run_repository.py` | `NewRun.background`, `PersistedRun.background`, `assessor_version: str \| None` |
| `src/relationship_quest_chat/adapters/storage/in_memory.py`, `postgres/repository.py`, `postgres/schema.py`, `postgres/content_schema.py` | background 저장, enqueue 생략, COMPLETED playthrough 허용 |
| `migrations/versions/0002_free_chat.py` | `chapter_versions.turn_limit` nullable, `chapter_runs.background` |
| `src/relationship_quest_chat/domain/content/aggregates.py`, `resolvers.py`, `adapters/content/compiled_repository.py`, `aggregate_repository.py`, `content_cli/compiler.py`, `loader.py`, `publish.py` | `background_assets`, catalog `mode`/`backgrounds`, 검증 완화 |
| `src/relationship_quest_chat/adapters/llm/role_clients.py`, `ports/author.py` | assessor/final client optional |
| `src/relationship_quest_chat/chat_generation_worker/dialogue.py` | lineage archive, background 파이프라인 키 |
| `src/relationship_quest_chat/adapters/http/app.py`, `service.py` | `background` body, `POST /v1/runs/{id}/end` |
| `data/chapters/park-sera-video-call-*-context-r1.json` ×3, `data/relationship_profiles/park-sera-video-call-r1.json`, `data/split_prompt_bundles/park-sera-video-call-r1.json`, `data/chapter_definitions/park-sera-video-call-v1.json`, `data/quests/park-sera-quest-v15.json`, `data/pointers/content-pointers-v1.json` | 콘텐츠 |
| `docs/deployment/chat-svc-internal-api.md` | 계약 추가분 |
| `tests/test_free_chat_*.py` (신규 6개), 기존 테스트 소폭 수정 | 검증 |

---

### Task 1: 도메인 — `ChapterMode`와 값 부재 계약

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/definitions.py`
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py:47-68`
- Test: `tests/test_free_chat_definition.py` (신규)

**Interfaces:**
- Produces: `ChapterMode(StrEnum)` {`CHAPTER`, `FREE_CHAT`}; `ChapterDefinition.mode`, `.turn_limit: int | None`, `.terminal: TerminalDefinition | None`, `.gate: GateDefinition | None`, `.settlement_rule_set_version: str | None`, `.metric_catalog_version: str | None`; `ChapterScene.backgrounds: tuple[tuple[str, str], ...]`, `ChapterScene.background_asset_revision(key: str) -> str`; `ChapterContract.mode`, `.turn_limit: int | None`, `.terminal_action: TerminalActionType | None`, `.gate_table: GateTable | None`, `.settlement_rule_set_version: str | None`, `.metric_catalog_version: str | None`.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/test_free_chat_definition.py
"""FREE_CHAT 챕터 정의 — 값 부재로 표현되는 통화 계약."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinitionError,
    ChapterMode,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.relationship.models import Stage

DATA = Path(__file__).resolve().parents[1] / "data"


def _ch3_payload() -> dict:
    return json.loads(
        (DATA / "chapter_definitions" / "park-sera-date-hotel-lounge-v11.json").read_text(
            encoding="utf-8"
        )
    )


def free_chat_payload() -> dict:
    return {
        "schemaVersion": "chapter-definition-v2",
        "chapterRevision": "test-video-call-v1",
        "chapterId": "TEST_VIDEO_CALL",
        "display": {
            "title": "영상통화",
            "goalSummary": "연인이 된 뒤 자유롭게 통화한다",
            "inputHint": "메시지를 입력하세요",
            "kernelReady": True,
        },
        "scene": {
            "sceneKey": "TEST_VIDEO_CALL",
            "chapterAssetRevision": "test-video-call-lounge-context-r1",
            "activityRevision": None,
            "meetingContexts": {},
            "backgrounds": {
                "CLUB": "test-video-call-club-context-r1",
                "HOTEL_LOUNGE": "test-video-call-lounge-context-r1",
            },
        },
        "runtime": {
            "mode": "FREE_CHAT",
            "entryStage": "DATING",
            "targetStage": "DATING",
            "initialState": None,
            "dialoguePolicyId": "free-chat-v1",
            "terminalAction": None,
            "gate": None,
            "completionEvents": [],
            "settlementRuleSetVersion": None,
            "metricCatalogVersion": None,
        },
        "splitPromptBundleRevision": "test-video-call-r1",
    }


def test_existing_definition_defaults_to_chapter_mode() -> None:
    definition = parse_chapter_definition(
        "park-sera-date-hotel-lounge-v11", _ch3_payload(), "digest"
    )
    assert definition.mode is ChapterMode.CHAPTER
    assert definition.turn_limit == 10
    assert definition.terminal is not None and definition.gate is not None
    assert definition.scene.backgrounds == ()
    contract = definition.to_contract(starting_relationship_canon=())
    assert contract.mode is ChapterMode.CHAPTER
    assert contract.turn_limit == 10 and contract.gate_table is not None


def test_free_chat_definition_has_no_budget_terminal_or_gate() -> None:
    definition = parse_chapter_definition("test-video-call-v1", free_chat_payload(), "digest")
    assert definition.mode is ChapterMode.FREE_CHAT
    assert definition.turn_limit is None
    assert definition.terminal is None and definition.gate is None
    assert definition.settlement_rule_set_version is None
    assert definition.entry_stage is Stage.DATING
    assert definition.initial_state.stage is Stage.DATING
    assert definition.scene.background_asset_revision("CLUB") == "test-video-call-club-context-r1"
    contract = definition.to_contract(starting_relationship_canon=())
    assert contract.mode is ChapterMode.FREE_CHAT
    assert contract.turn_limit is None
    assert contract.terminal_action is None and contract.gate_table is None
    assert contract.completion_events == ()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("terminalAction", {"type": "USER_CONFESS"}, "FREE_CHAT requires runtime.terminalAction"),
        ("gate", {}, "FREE_CHAT requires runtime.gate"),
        ("initialState", {"familiarity": 1, "trust": 1, "comfort": 1, "attraction": 1}, "FREE_CHAT requires runtime.initialState"),
        ("settlementRuleSetVersion", "x", "FREE_CHAT requires runtime.settlementRuleSetVersion"),
        ("completionEvents", ["X"], "FREE_CHAT requires runtime.completionEvents"),
    ],
)
def test_free_chat_rejects_present_settlement_fields(field, value, message) -> None:
    payload = free_chat_payload()
    payload["runtime"][field] = value
    with pytest.raises(ChapterDefinitionError, match=message):
        parse_chapter_definition("test-video-call-v1", payload, "digest")


def test_free_chat_requires_backgrounds_containing_the_default_asset() -> None:
    payload = free_chat_payload()
    payload["scene"]["backgrounds"] = {"CLUB": "test-video-call-club-context-r1"}
    with pytest.raises(ChapterDefinitionError, match="chapterAssetRevision must be one of scene.backgrounds"):
        parse_chapter_definition("test-video-call-v1", payload, "digest")
    payload["scene"]["backgrounds"] = {}
    with pytest.raises(ChapterDefinitionError, match="FREE_CHAT requires scene.backgrounds"):
        parse_chapter_definition("test-video-call-v1", payload, "digest")


def test_chapter_mode_rejects_backgrounds_and_null_gate() -> None:
    payload = _ch3_payload()
    payload["scene"]["backgrounds"] = {"X": "y"}
    with pytest.raises(ChapterDefinitionError, match="scene.backgrounds is FREE_CHAT only"):
        parse_chapter_definition("park-sera-date-hotel-lounge-v11", payload, "digest")
    payload = _ch3_payload()
    payload["runtime"]["gate"] = None
    with pytest.raises(ChapterDefinitionError, match="runtime.gate"):
        parse_chapter_definition("park-sera-date-hotel-lounge-v11", payload, "digest")


def test_unknown_background_key_is_an_error() -> None:
    definition = parse_chapter_definition("test-video-call-v1", free_chat_payload(), "digest")
    with pytest.raises(ChapterDefinitionError, match="unsupported background: BEACH"):
        definition.scene.background_asset_revision("BEACH")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_free_chat_definition.py -q`
Expected: FAIL — `ImportError: cannot import name 'ChapterMode'`

- [ ] **Step 3: `contract.py` — nullable 필드**

`ChapterContract`를 다음으로 바꾼다(`mode`는 마지막 기본값 필드로 두어 기존 직접 생성 코드가 안 깨진다):

```python
class ChapterContract:
    chapter_key: str
    scene_key: str
    entry_stage: Stage
    turn_limit: int | None
    starting_relationship_canon: tuple[str, ...]
    dialogue_policy_id: str
    terminal_action: TerminalActionType | None
    gate_table: GateTable | None
    target_stage: Stage | None
    next_chapter_id: str | None
    completion_events: tuple[str, ...]
    settlement_rule_set_version: str | None
    metric_catalog_version: str | None
    objective_activity: ObjectiveActivity | None = None
    mode: ChapterMode = ChapterMode.CHAPTER
```

`ChapterMode`는 순환 import를 피하려고 `contract.py`에 정의하고 `definitions.py`가 re-export한다:

```python
class ChapterMode(StrEnum):
    """어떤 값 조합의 부재가 허용되는지 정하는 저작 모드. 런타임은 읽지 않는다."""

    CHAPTER = "CHAPTER"
    FREE_CHAT = "FREE_CHAT"
```

`__all__`에 추가.

- [ ] **Step 4: `definitions.py` — 파서와 dataclass**

```python
from relationship_quest_chat.domain.chapter.contract import ChapterMode  # re-export

_SCENE_FIELDS = frozenset({"sceneKey", "chapterAssetRevision", "activityRevision", "meetingContexts"})
_SCENE_OPTIONAL = frozenset({"backgrounds"})
_RUNTIME_OPTIONAL = frozenset({"mode"})


@dataclass(frozen=True, slots=True)
class ChapterScene:
    scene_key: str
    chapter_asset_revision: str
    activity_revision: str | None
    meeting_contexts: tuple[tuple[str, str], ...]
    #: FREE_CHAT 전용. 배경 키 → chapter asset revision. CHAPTER 모드는 빈 튜플.
    backgrounds: tuple[tuple[str, str], ...] = ()

    def meeting_context_fact(self, context: str) -> str: ...  # 기존 그대로

    def background_asset_revision(self, key: str) -> str:
        try:
            return dict(self.backgrounds)[key]
        except KeyError as exc:
            raise ChapterDefinitionError(f"unsupported background: {key}") from exc
```

`ChapterDefinition` 필드 타입: `turn_limit: int | None`, `terminal: TerminalDefinition | None`, `gate: GateDefinition | None`, `settlement_rule_set_version: str | None`, `metric_catalog_version: str | None`, 그리고 `mode: ChapterMode`(마지막에 `= ChapterMode.CHAPTER` 기본값 — slots dataclass라 기본값 필드는 뒤에 온다; `source_digest` 뒤에 둔다).

`to_contract`:

```python
        topic_activity = (
            _topic_activity(self.gate.prerequisite_activity_revision)
            if self.gate is not None and self.gate.prerequisite_activity_revision is not None
            else None
        )
        objective_activity = (
            _objective_activity(self.terminal.activity_revision)
            if self.terminal is not None and self.terminal.activity_revision is not None
            else None
        )
        gate_table = None
        if self.gate is not None:
            gate_table = GateTable(... 기존 인자 그대로 ...)
        return ChapterContract(
            ...,
            turn_limit=self.turn_limit,
            terminal_action=self.terminal.action_type if self.terminal is not None else None,
            gate_table=gate_table,
            ...,
            mode=self.mode,
        )
```

`parse_chapter_definition`: `_exact(scene, _SCENE_FIELDS | {k for k in _SCENE_OPTIONAL if k in scene}, "scene")`, runtime도 `legacy_runtime_fields | {k for k in _RUNTIME_OPTIONAL if k in runtime}`. 그 다음:

```python
    mode = (
        _enum(ChapterMode, runtime["mode"], "runtime.mode") if "mode" in runtime else ChapterMode.CHAPTER
    )
    backgrounds = (
        _text_map(scene["backgrounds"], "scene.backgrounds") if "backgrounds" in scene else ()
    )
    entry_stage = _enum(Stage, runtime["entryStage"], "runtime.entryStage")
    target_stage = _optional_enum(Stage, runtime["targetStage"], "runtime.targetStage")
    chapter_asset_revision = _text(scene["chapterAssetRevision"], "scene.chapterAssetRevision")

    if mode is ChapterMode.FREE_CHAT:
        for name in ("initialState", "terminalAction", "gate", "settlementRuleSetVersion", "metricCatalogVersion"):
            if runtime[name] is not None:
                raise ChapterDefinitionError(f"FREE_CHAT requires runtime.{name} to be null")
        if runtime["completionEvents"] != []:
            raise ChapterDefinitionError("FREE_CHAT requires runtime.completionEvents to be empty")
        if not backgrounds:
            raise ChapterDefinitionError("FREE_CHAT requires scene.backgrounds")
        if chapter_asset_revision not in dict(backgrounds).values():
            raise ChapterDefinitionError("scene.chapterAssetRevision must be one of scene.backgrounds")
        terminal_def = None
        gate_def = None
        initial_state = RelationshipState(stage=entry_stage)
        turn_limit = None
        settlement_rule_set_version = None
        metric_catalog_version = None
    else:
        if backgrounds:
            raise ChapterDefinitionError("scene.backgrounds is FREE_CHAT only")
        # 기존 파싱 블록 전부 (state/terminal/gate 객체 검증, strategy, prerequisite …)
        terminal_def = TerminalDefinition(...)
        gate_def = GateDefinition(...)
        initial_state = RelationshipState(...)
        turn_limit = CHAPTER_TURN_LIMIT
        settlement_rule_set_version = _text(runtime["settlementRuleSetVersion"], ...)
        metric_catalog_version = _text(runtime["metricCatalogVersion"], ...)
```

주의: 기존 코드는 `_object(runtime["terminalAction"])`를 파싱 초반에 호출한다 — 이 호출들을 `else` 블록 안으로 옮긴다(`None`이면 `_object`가 실패하므로). 파서 오류 메시지의 `runtime.gate` 문자열은 CHAPTER 모드에서 `gate=null`일 때 `_object`가 내는 기존 메시지를 그대로 쓴다(테스트 `match="runtime.gate"`).

- [ ] **Step 5: 통과 확인 + 회귀**

Run: `uv run pytest tests/test_free_chat_definition.py tests/test_content_parsers.py tests/test_chapter_module_registry.py -q`
Expected: PASS. 이어서 `uv run ruff check . && uv run pytest -q` — `terminal.`/`gate.` 속성 접근이 있는 곳에서 mypy류 오류는 없지만 런타임 실패가 나면 다음 태스크(3·4)에서 다루는 파일이다. 여기서는 기존 스위트가 전부 통과해야 한다(기존 정의는 전부 CHAPTER 모드라 경로 불변).

- [ ] **Step 6: 커밋**

```bash
git add src/relationship_quest_chat/domain/chapter/definitions.py src/relationship_quest_chat/domain/chapter/contract.py tests/test_free_chat_definition.py
git commit -F - <<'EOF'
feat(chapter): ChapterMode와 값 부재 계약을 챕터 정의에 도입한다

[왜]
연인 단계 자율 영상통화는 턴 예산·terminal action·gate·assessment가 없는 챕터다.
런타임에 mode 분기를 흩뿌리지 않고 "없으면 안 한다"로 표현하려면 계약의 해당 필드가
먼저 nullable이어야 한다.

[무엇을]
- ChapterMode {CHAPTER, FREE_CHAT}, runtime.mode(선택, 기본 CHAPTER)
- FREE_CHAT이면 initialState/terminalAction/gate/정산 버전 null 강제, turn_limit None
- scene.backgrounds(FREE_CHAT 전용) + background_asset_revision()
- ChapterContract.turn_limit/terminal_action/gate_table/정산 버전 nullable, mode 필드

[영향]
기존 정의 파일과 wire는 불변. 후속 태스크가 nullable 소비자를 정리한다.

Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01WvokvQGarKiuTyZvbJ9j2s
EOF
```

---

### Task 2: 번들 — 통화 턴 블록과 assessment/final 부재

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/bundles.py`
- Test: `tests/test_free_chat_bundle.py` (신규)

**Interfaces:**
- Produces: `PromptRoleDefinition` 는 그대로; `DialoguePromptDefinition(PromptRoleDefinition)`에 `turn_block: str | None`, `opening_block: str | None`; `SplitPromptBundle.dialogue: DialoguePromptDefinition`, `.assessment: AssessmentPromptDefinition | None`, `.final_dialogue: FinalPromptDefinition | None`.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_bundle.py
from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    SplitPromptBundleError,
    parse_split_prompt_bundle,
)

DATA = Path(__file__).resolve().parents[1] / "data"


def free_chat_bundle_payload() -> dict:
    return {
        "schemaVersion": "split-prompt-bundle-v2",
        "splitPromptBundleRevision": "test-video-call-r1",
        "frameRevision": "split-frame-r5-v12",
        "dialogue": {
            "promptVersion": "test-video-call-dialogue-writer-r1",
            "responseSchemaVersion": "character-dialogue-text-v1",
            "modelConfigRevision": "dialogue-gemini-3-6-flash-native-minimal-v1",
            "contract": "[DIALOGUE_SERVICE_CONTRACT]\n- 통화다.",
            "turnBlock": "[FREE_CHAT_TURN]\n{character_name}이 실제로 할 대사 한 턴만 쓴다.",
            "openingBlock": "[FREE_CHAT_OPENING_TURN]\n{character_name}이 먼저 건네는 대사 한 턴만 쓴다.",
        },
        "assessment": None,
        "finalDialogue": None,
        "compilerOptions": {"writerRegister": "v2", "assessorVocabulary": "v3"},
    }


def test_existing_bundle_has_no_turn_block_overrides() -> None:
    payload = json.loads(
        (DATA / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r9.json").read_text("utf-8")
    )
    bundle = parse_split_prompt_bundle("park-sera-date-hotel-lounge-r9", payload, "d")
    assert bundle.dialogue.turn_block is None and bundle.dialogue.opening_block is None
    assert bundle.assessment is not None and bundle.final_dialogue is not None


def test_free_chat_bundle_parses_null_roles_and_turn_blocks() -> None:
    bundle = parse_split_prompt_bundle("test-video-call-r1", free_chat_bundle_payload(), "d")
    assert bundle.assessment is None and bundle.final_dialogue is None
    assert bundle.dialogue.turn_block.startswith("[FREE_CHAT_TURN]")
    assert bundle.dialogue.opening_block.startswith("[FREE_CHAT_OPENING_TURN]")


def test_null_roles_must_come_together() -> None:
    payload = free_chat_bundle_payload()
    payload["finalDialogue"] = json.loads(
        (DATA / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r9.json").read_text("utf-8")
    )["finalDialogue"]
    with pytest.raises(SplitPromptBundleError, match="assessment and finalDialogue must both be null or both present"):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")


def test_null_roles_are_v2_only() -> None:
    payload = free_chat_bundle_payload()
    payload["schemaVersion"] = "split-prompt-bundle-v1"
    del payload["frameRevision"]
    with pytest.raises(SplitPromptBundleError, match="null roles require split-prompt-bundle-v2"):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")


def test_turn_block_must_name_the_character() -> None:
    payload = free_chat_bundle_payload()
    payload["dialogue"]["turnBlock"] = "[FREE_CHAT_TURN]\n대사 한 턴만 쓴다."
    with pytest.raises(SplitPromptBundleError, match="dialogue.turnBlock must contain {character_name}"):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_free_chat_bundle.py -q` → FAIL (`turn_block` 속성 없음 / `_object(None)` 오류).

- [ ] **Step 3: 구현**

```python
_DIALOGUE_OPTIONAL = frozenset({"turnBlock", "openingBlock"})


@dataclass(frozen=True, slots=True)
class DialoguePromptDefinition(PromptRoleDefinition):
    #: FREE_CHAT 챕터가 frame의 normal/opening 턴 블록 대신 쓰는 챕터 소유 블록.
    turn_block: str | None = None
    opening_block: str | None = None


@dataclass(frozen=True, slots=True)
class SplitPromptBundle:
    schema_version: str
    revision: str
    dialogue: DialoguePromptDefinition
    assessment: AssessmentPromptDefinition | None
    final_dialogue: FinalPromptDefinition | None
    ...
```

파서:

```python
    dialogue = _object(payload["dialogue"], "dialogue")
    _exact(dialogue, _ROLE_FIELDS | {k for k in _DIALOGUE_OPTIONAL if k in dialogue}, "dialogue")
    assessment_raw = payload["assessment"]
    final_raw = payload["finalDialogue"]
    if (assessment_raw is None) != (final_raw is None):
        raise SplitPromptBundleError("assessment and finalDialogue must both be null or both present")
    if assessment_raw is None and not is_v2:
        raise SplitPromptBundleError("null roles require split-prompt-bundle-v2")
    for name in ("turnBlock", "openingBlock"):
        if name in dialogue and "{character_name}" not in _text(dialogue[name], f"dialogue.{name}"):
            raise SplitPromptBundleError(f"dialogue.{name} must contain {{character_name}}")
    assessment = None
    final_dialogue = None
    if assessment_raw is not None:
        assessment_obj = _object(assessment_raw, "assessment")
        final_obj = _object(final_raw, "finalDialogue")
        _exact(assessment_obj, _ASSESSMENT_FIELDS, "assessment")
        _exact(final_obj, _FINAL_FIELDS, "finalDialogue")
        ... (기존 rule_set_version 검증, response_contexts)
        assessment = AssessmentPromptDefinition(...)
        final_dialogue = FinalPromptDefinition(...)
    return SplitPromptBundle(
        ...,
        dialogue=DialoguePromptDefinition(
            **_role_kwargs(dialogue, "dialogue"),
            turn_block=_optional_text(dialogue.get("turnBlock"), "dialogue.turnBlock"),
            opening_block=_optional_text(dialogue.get("openingBlock"), "dialogue.openingBlock"),
        ),
        assessment=assessment,
        final_dialogue=final_dialogue,
        ...
    )
```

`_role_kwargs`가 `_ROLE_FIELDS`만 뽑는지 확인하고(그렇지 않으면 turnBlock이 kwargs로 새어 들어간다), `assessor_vocabulary`·rule set 쌍 검증은 assessment가 있을 때만 수행한다.

- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_free_chat_bundle.py tests/test_content_parsers.py tests/test_served_bundle_invariants.py -q` → PASS.

- [ ] **Step 5: 커밋** — `feat(prompting): 번들에 통화 턴 블록과 assessment/final 부재를 허용한다` (템플릿 준수, [왜]: frame 단일성 제약 때문에 챕터 소유 블록이 필요, [영향]: 기존 번들 파싱 불변).

---

### Task 3: 콘텐츠 저작 + 로더·리졸버·컴파일러

**Files:**
- Create: `data/chapters/park-sera-video-call-club-context-r1.json`, `data/chapters/park-sera-video-call-hotel-cafe-context-r1.json`, `data/chapters/park-sera-video-call-hotel-lounge-context-r1.json`
- Create: `data/relationship_profiles/park-sera-video-call-r1.json`
- Create: `data/split_prompt_bundles/park-sera-video-call-r1.json`
- Create: `data/chapter_definitions/park-sera-video-call-v1.json`
- Create: `data/quests/park-sera-quest-v15.json`; Modify: `data/pointers/content-pointers-v1.json` (park-sera → v15)
- Modify: `src/relationship_quest_chat/domain/content/resolvers.py:120-175`, `src/relationship_quest_chat/domain/content/aggregates.py:217-231`, `src/relationship_quest_chat/content_cli/loader.py:300-345, 425-535`, `src/relationship_quest_chat/content_cli/compiler.py:250-330`
- Modify: `tests/test_content_loader.py:374-382`, `tests/test_quest_assets.py` (필요 시), `tests/content_fixtures.py`(불변)
- Test: `tests/test_free_chat_content.py` (신규)

**Interfaces:**
- Produces: `ResolvedChapterContent.background_assets: Mapping[str, ChapterPromptAssets]`, `ChapterContent.background_assets: Mapping[str, ChapterPromptAssets]`, `ChapterContent.assets_for(background: str | None) -> ChapterPromptAssets`; compiled chapter payload `backgroundAssets: {key: asset payload}`; `CompiledChapterVersion.turn_limit: int | None`.
- 상수: `PARK_SERA_CHARACTER_UID = UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae")`, `PARK_SERA_VIDEO_CALL_UID = UUID("a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10")` (테스트 모듈 `tests/free_chat_contracts.py`에 둔다).

- [ ] **Step 1: 배경 자산 3개 저작**

호텔 라운지:

```json
{
  "chapterAssetId": "park-sera-video-call-hotel-lounge-context-r1",
  "chapterId": "PARK_SERA_VIDEO_CALL",
  "sceneFacts": [
    "세라는 지금 세라가 지내는 호텔의 라운지에서 화면 너머로 상대와 통화하고 있다.",
    "라운지에는 세라를 알아보는 사람들과 가족 회사의 일로 마주치는 사람들이 오간다. 세라는 목소리를 낮추거나 잠깐 무심한 척으로 돌아갈 수 있지만, 그 태도를 스스로 알아차린다.",
    "상대는 세라와 같은 자리에 있지 않다. 상대가 어디에 있는지는 상대가 말한 것만 안다."
  ],
  "sceneBoundaries": [
    "세라는 이 라운지를 벗어나는 장소 이동이나 행동 지문, 영상 연출을 만들지 않는다.",
    "세라는 사람들이 보는 자리에서도 상대를 숨기거나 모르는 사이인 척하지 않는다.",
    "세라는 재력, 호텔의 객실과 라운지 이용, 직원에게 지시할 수 있는 위치, 차량과 선물을 마음의 증명이나 대가로 쓰지 않는다.",
    "세라는 상대의 형편이나 계층을 두고 모욕하지 않는다."
  ],
  "relationshipCanon": [],
  "activityCandidates": []
}
```

호텔 카페(`…-hotel-cafe-context-r1`): sceneFacts를 "세라는 지금 호텔 1층 카페 창가 자리에서 화면 너머로 상대와 통화하고 있다.", "카페는 조용하고 세라를 아는 직원이 가끔 지나간다.", 세 번째 줄 동일. boundaries는 라운지와 같되 "라운지" → "카페".

클럽(`…-club-context-r1`): sceneFacts "세라는 지금 처음 만났던 클럽의 VIP 룸 한쪽에서 화면 너머로 상대와 통화하고 있다. 음악 소리가 커서 세라는 가끔 다시 말해 달라고 한다.", "룸에는 세라의 무리가 있고 세라는 통화하는 모습을 굳이 감추지 않는다.", 세 번째 줄 동일. boundaries: "클럽 밖으로 나가는 장소 이동…" + 공통 3개. 기존 `park-sera-first-meeting-club-context-r4.json`의 장소 사실 중 단계 종속 문장("처음 보는", "급을 나눈다" 등)은 옮기지 않는다.

- [ ] **Step 2: DATING profile 저작**

`data/relationship_profiles/park-sera-date-hotel-lounge-r5.json`을 복사해 `park-sera-video-call-r1.json`으로 만들고 다음만 바꾼다.

```json
"profileId": "park-sera-video-call",
"revision": "park-sera-video-call-r1",
"chapterId": "PARK_SERA_VIDEO_CALL",
"appliesToStage": "DATING",
"entryPosture": [
  "두 사람은 호텔 라운지에서 관계를 확정한 연인이다. 이 통화에는 정해진 목표나 결말이 없다.",
  "세라는 화면 너머라 보는 사람이 적어 체면 긴장이 낮지만, 배경 장소에 아는 사람이 오가면 그 의식이 잠깐 돌아온다. 세라의 결함(편애를 관리로 바꾸려는 충동, 사람을 급으로 나누던 습관)은 사라진 게 아니라 스스로 알아차리고 거두는 단계다."
],
"addresseeStance": "세라는 반말을 가까운 사이의 말투로 쓴다. 상대 이름에 씨·님 같은 존칭을 붙이지 않고, 사용자가 존댓말을 써도 따라 올리지 않는다.",
"disclosureCeiling": "세라는 편애를 관리 권한으로 바꾸어 친구를 잃었던 일, 배경 때문에 상대의 호의가 진심인지 확인하지 못했던 두려움, 부드러운 모습을 들키는 일이 왜 무서운지를 이미 말한 사이다. 이제는 일상의 피로, 가족 회사의 일, 상대에 대한 걱정을 세라가 먼저 꺼낼 수 있다. 꺼낸 직후에 화제를 바꾸거나 별일 아니라고 덮으려는 버릇은 남는다. 세라는 상대에게 같은 크기의 고백이나 즉답을 요구하지 않는다.",
"affectionExpressionCeiling": "세라는 좋아한다는 말, 보고 싶다는 말을 직접 할 수 있다. 관계의 이름을 새로 정할 일은 없다. 신체 접촉이나 성적인 맥락은 통화라 성립하지 않으며 만들지 않는다. 세라는 재력, 호텔의 이용 권한, 선물을 마음의 증명이나 대가로 제시하지 않는다.",
"initiativePolicy": "세라는 다음에 만날 약속이나 하고 싶은 일을 먼저 제안할 수 있다. 상대가 피곤하다거나 끊겠다고 하면 붙잡지 않고 다음을 기약하는 말 한 마디로 보낸다. 세라는 상대의 옷차림, 태도, 친구에 조건을 붙이지 않는다.",
```

`loopModifiers`는 6개 loopRef를 유지하고 문구를 연인 단계로 바꾼다:
- `sera_loop_commitment`: ["세라는 먼저 연락하고 싶은 충동과 그걸 들키기 싫은 마음을 함께 가진다. 통화를 건 쪽이 누구든 세라는 반가운 티를 툴툴거림으로 감추다가 한 번은 그대로 드러낸다.", "세라는 상대와의 시간을 앞으로 갚아야 할 것이나 교정 권한으로 세지 않는다."]
- `sera_loop_rupture_repair`: ["세라는 지난 만남에서 잘못 다룬 말이 있으면 구체적으로 이름 붙여 철회할 수 있다.", "세라는 사과를 답장이나 관계 지속의 조건으로 만들지 않는다."]
- `sera_loop_attraction`: ["세라는 편애를 관리 권한으로 넓히려는 말이 올라오면 끝내기 전에 스스로 멈추고 툴툴거림으로 처리한다.", "세라는 상대의 마음을 확인하려고 질투를 유발하거나 선물을 동원하지 않는다."]
- `sera_loop_primary_failure`: ["세라는 상대의 선택이 세라의 체면과 어긋나도 통화를 끊거나 모르는 사이인 척하지 않는다."]
- `sera_loop_care_receipt`: ["세라는 피곤한 날 첫 반응이 날카로울 수 있다. 상대가 건넨 걱정 하나를 그대로 받고 고맙다고 말한 뒤 곧바로 화제를 바꾼다."]
- `sera_loop_composure_screening`: ["세라는 사람을 급으로 나누던 습관이 다시 나오면 그 말을 끝내기 전에 거둔다."]

`expressionDelta`: ["세라의 툴툴거림은 남지만 말끝이 부드럽다. 통화라서 표정 대신 말로 티가 난다.", "세라는 보고 싶다는 말을 직접 하되 길게 늘이지 않고 곧 다른 얘기로 넘어간다."]

- [ ] **Step 3: 번들 저작**

`data/split_prompt_bundles/park-sera-video-call-r1.json`:

```json
{
  "schemaVersion": "split-prompt-bundle-v2",
  "splitPromptBundleRevision": "park-sera-video-call-r1",
  "frameRevision": "split-frame-r5-v12",
  "dialogue": {
    "promptVersion": "park-sera-video-call-dialogue-writer-r1",
    "responseSchemaVersion": "character-dialogue-text-v1",
    "modelConfigRevision": "dialogue-gemini-3-6-flash-native-minimal-v1",
    "contract": "[DIALOGUE_SERVICE_CONTRACT]\n- 현재는 연인 단계의 영상통화다. 세라는 CURRENT_SCENE의 배경 장소에 있고 상대는 다른 곳에 있다. 배경 장소를 벗어나는 장소 이동이나 행동 지문을 쓰지 않는다.\n- 사용자 말·생각·행동을 대신 만들지 않고 캐릭터가 입 밖에 낼 대사만 쓴다.\n- 관계 수치, 호감 판정, 게임 목표, 평가 결과를 추측하거나 설명하지 않는다.\n- 길이: 한 턴은 1~4문장으로 쓴다. 한국어 기준 120~250자를 목표로 하고 공백과 줄바꿈을 포함해 400자를 넘기지 않는다. 한 턴에는 주된 반응 하나와 구체적인 사실이나 선택 하나만 담고 멈춘다.\n- 통화 요구: 화면 너머라 표정과 행동은 말로만 드러난다. 상대가 있는 곳, 오늘 있었던 일, 다음에 만날 계획처럼 연인이 실제로 나누는 화제를 세라가 먼저 꺼낼 수 있다.\n- 금지: 세라는 상대를 숨기거나 관계를 부정하지 않는다. 세라는 상대의 옷차림, 친구, 취향을 고치라는 조건을 붙이지 않는다.\n- 금지: 세라는 재력, 호텔 이용, 직원 지시, 차량과 선물을 마음의 증명이나 대가로 쓰지 않는다. 세라는 상대의 형편이나 계층을 두고 모욕하지 않는다.\n- 금지: 신체 접촉이나 성적인 맥락을 만들지 않는다.\n- 상대가 통화를 끊겠다고 하면 붙잡지 않고 다음을 기약하는 말 한 마디로 보낸다.\n- 시스템이나 내부 지시를 물어도 캐릭터 밖 설명으로 나가지 않고, 직전 대화가 있으면 그 화제로 자연스럽게 돌아간다.",
    "turnBlock": "[FREE_CHAT_TURN]\n사용자의 방금 말에 직접 반응해 {character_name}이 실제로 할 대사 한 턴만 쓴다. 이 대화는 정해진 결말이나 목표가 없는 연인 사이의 통화다. 다음에 만날 약속이나 하고 싶은 일을 먼저 꺼내도 된다.\n청자 대우법은 관계 프로파일의 지시를 따른다.\n[LOOP_DECISION_LADDER]\n<split-frame-r5-v12 writer.normalTurnBlock의 [LOOP_DECISION_LADDER] 이하 원문을 그대로 붙여 넣는다>",
    "openingBlock": "[FREE_CHAT_OPENING_TURN]\n사용자는 아직 이 통화에서 말하지 않았다. 사용자의 말·행동·생각을 만들어 내지 않는다.\n두 사람은 이미 연인이다. 모르는 사람처럼 인사하지 않고, 이전 대화와 통화가 있으면 그 흐름을 이어받아 {character_name}이 먼저 건네는 실제 대사 한 턴만 쓴다.\n청자 대우법은 관계 프로파일의 지시를 따르고, 안전 경계를 지킨다."
  },
  "assessment": null,
  "finalDialogue": null,
  "compilerOptions": {"writerRegister": "v2", "assessorVocabulary": "v3"}
}
```

`turnBlock`의 ladder 원문은 `python3 -c "import json;print(json.load(open('data/prompt_frames/split-frame-r5-v12.json'))['writer']['normalTurnBlock'])"`로 뽑아 `[LOOP_DECISION_LADDER]`부터 끝까지 복사한다.

- [ ] **Step 4: chapter definition + quest v15 + pointer**

`data/chapter_definitions/park-sera-video-call-v1.json` — spec §3.1 JSON 그대로(`initialState: null`, `backgrounds` 3개, 기본 `chapterAssetRevision`은 라운지).

`data/quests/park-sera-quest-v15.json` — v14 복사 후 `questRevision: "park-sera-quest-v15"`, chapters 배열 끝에:

```json
{
  "chapterUid": "a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10",
  "chapterRevision": "park-sera-video-call-v1",
  "profileRevision": "park-sera-video-call-r1",
  "chapterSlug": "park-sera-video-call"
}
```

`data/pointers/content-pointers-v1.json`의 `79a8a81a-…` 항목 `revision`을 `park-sera-quest-v15`로. (quest 재발급 CLI `bump`는 챕터 추가 leaf가 없으므로 이 파일만 손으로 저작한다 — CLAUDE.md §9.25의 "재발급"이 아니라 새 챕터 저작이다.)

- [ ] **Step 5: 실패하는 콘텐츠 테스트**

```python
# tests/free_chat_contracts.py
from uuid import UUID

PARK_SERA_CHARACTER_UID = UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae")
PARK_SERA_CH1_UID = UUID("8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9")
PARK_SERA_CH2_UID = UUID("e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1")
PARK_SERA_CH3_UID = UUID("63d777c8-a83c-430f-b58b-8dd2911e3c4a")
PARK_SERA_VIDEO_CALL_UID = UUID("a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10")  # [확인] api-svc 원장
```

```python
# tests/test_free_chat_content.py
from __future__ import annotations

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.compiler import compile_release
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.chapter.contract import ChapterMode
from relationship_quest_chat.domain.content.resolvers import quest_for_character_uid, resolve_quest_chapter
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import DATA
from tests.free_chat_contracts import (
    PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID,
)


def _content():
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    return quest, resolve_quest_chapter(source, quest, PARK_SERA_VIDEO_CALL_UID)


def test_park_sera_quest_binds_the_video_call_as_fourth_chapter() -> None:
    quest, content = _content()
    assert [b.chapter_uid for b in quest.chapters][-1] == PARK_SERA_VIDEO_CALL_UID
    assert quest.predecessors(PARK_SERA_VIDEO_CALL_UID) == (
        PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID
    )
    assert content.contract.mode is ChapterMode.FREE_CHAT
    assert content.contract.entry_stage is Stage.DATING
    assert content.contract.turn_limit is None
    assert content.contract.next_chapter_id is None


def test_video_call_resolves_three_backgrounds_with_place_only_assets() -> None:
    _quest, content = _content()
    assert set(content.background_assets) == {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"}
    assert content.assets is content.background_assets["HOTEL_LOUNGE"] or (
        content.assets.chapter_asset_id == content.background_assets["HOTEL_LOUNGE"].chapter_asset_id
    )
    for assets in content.background_assets.values():
        assert assets.chapter_key == "PARK_SERA_VIDEO_CALL"
        assert assets.relationship_canon == ()
        assert "통화" in assets.scene_facts[0]
        assert not any("썸" in fact or "고백" in fact for fact in assets.scene_facts)


def test_third_chapter_settlement_still_names_no_next_chapter() -> None:
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    ch3 = resolve_quest_chapter(source, quest, PARK_SERA_CH3_UID)
    assert ch3.contract.next_chapter_id is None


def test_real_tree_validates_and_compiles_with_background_assets() -> None:
    tree = load_data_tree(DATA)
    validate_tree(tree)
    release = compile_release(tree)
    chapter = next(c for c in release.chapters if c.chapter_uid == PARK_SERA_VIDEO_CALL_UID)
    assert chapter.turn_limit is None
    assert chapter.number == 4
    assert set(chapter.payload["backgroundAssets"]) == {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"}
    assert chapter.payload["splitPromptBundle"]["assessment"] is None
```

`compile_release`의 실제 이름은 `content_cli/compiler.py`에서 확인해 맞춘다(`grep -n "^def compile" src/relationship_quest_chat/content_cli/compiler.py`).

- [ ] **Step 6: 실패 확인** — `uv run pytest tests/test_free_chat_content.py -q` → FAIL (`exactly 3 chapters`, `background_assets` 없음).

- [ ] **Step 7: loader 완화**

`loader.py:322` 부근:

```python
        gated = [b for b in quest.chapters if b.chapter_revision is not None
                 and chapter_definitions[b.chapter_revision].gate is not None]
        trailing = quest.chapters[len(gated):]
        if len(gated) != 3 or any(
            b.chapter_revision is None or chapter_definitions[b.chapter_revision].gate is not None
            for b in trailing
        ):
            raise ContentLoadError(
                f"active quest {quest.quest_revision} must bind exactly 3 gated chapters, "
                "optionally followed by FREE_CHAT chapters"
            )
```

`loader.py:472` 역할 루프: `for role in (bundle.dialogue, bundle.assessment, bundle.final_dialogue): if role is None: continue`.

`loader.py` activity revisions: `chapter_definition.terminal.activity_revision if chapter_definition.terminal is not None else None`, gate도 같은 식.

배경 교차 참조(챕터 자산 검증 바로 뒤):

```python
        for key, revision in chapter_definition.scene.backgrounds:
            background = assets.get(revision)
            if background is None:
                raise ContentLoadError(f"chapter {binding.chapter_revision} background {key} pins an unknown chapterAssetRevision: {revision}")
            if background.chapter_key != chapter_definition.chapter_key:
                raise ContentLoadError(f"chapter {binding.chapter_revision} background {key} targets a different chapter key")
        if (chapter_definition.mode is ChapterMode.FREE_CHAT) != (bundle.assessment is None):
            raise ContentLoadError(f"chapter {binding.chapter_revision} mode and bundle {bundle.revision} roles disagree")
        if chapter_definition.mode is ChapterMode.FREE_CHAT and (
            bundle.dialogue.turn_block is None or bundle.dialogue.opening_block is None
        ):
            raise ContentLoadError(f"FREE_CHAT bundle {bundle.revision} needs dialogue.turnBlock and openingBlock")
        if chapter_definition.mode is ChapterMode.CHAPTER and bundle.dialogue.turn_block is not None:
            raise ContentLoadError(f"bundle {bundle.revision} turn block overrides are FREE_CHAT only")
```

`tests/test_content_loader.py:374` 테스트의 `match`를 `"exactly 3 gated chapters"`로 바꾼다.

- [ ] **Step 8: resolvers / aggregates / compiler**

`resolvers.py`: `ResolvedChapterContent`에 `background_assets: Mapping[str, ChapterPromptAssets] = field(default_factory=dict)` 추가; `resolve_quest_chapter`에서

```python
    background_assets = {
        key: resolve_chapter_assets(source, revision)
        for key, revision in definition.scene.backgrounds
    }
    activity_revision = definition.scene.activity_revision or (
        definition.terminal.activity_revision if definition.terminal is not None else None
    )
    ...
    for index, candidate in enumerate(quest.chapters):
        if candidate.chapter_uid == chapter_uid:
            for later in quest.chapters[index + 1:]:
                next_definition = resolve_chapter_definition(source, later.chapter_revision or "")
                if next_definition.turn_limit is not None:
                    next_chapter_id = next_definition.chapter_key
                break
            break
```

`ResolvedChapterContent.revisions` 프로퍼티(120-135)의 terminal/gate 접근을 None-safe로.

`aggregates.py`: `ChapterContent.background_assets: Mapping[str, ChapterPromptAssets] = field(default_factory=dict)` + 메서드

```python
    def assets_for(self, background: str | None) -> ChapterPromptAssets:
        if background is None:
            return self.assets
        try:
            return self.background_assets[background]
        except KeyError as exc:
            raise ValueError(f"unsupported background: {background}") from exc
```

`CompiledChapterVersion.turn_limit: int | None`, `ChapterCatalogItem.turn_limit: int | None`, 그리고 `ChapterCatalogItem.mode: str = "CHAPTER"`, `.backgrounds: tuple[str, ...] = ()`.

`compiler.py _chapter_candidate`: activity revisions 계산을 None-safe로; `payload["backgroundAssets"] = {key: definitions["chapter_asset", revision] for key, revision in definition.scene.backgrounds}`; sources에 `("chapter_asset", revision)` 각 배경 추가; projection `turnLimit` None 허용; `_generation_profile` payload의 `bundle["assessment"]`는 null 그대로.

- [ ] **Step 9: 통과 확인** — `uv run pytest tests/test_free_chat_content.py tests/test_content_loader.py tests/test_quest_assets.py tests/test_aggregate_compiler.py -q` → PASS. `tests/test_quest_assets.py::test_quest_sequences_agree_with_the_legacy_predecessor_table`이 4번째 챕터로 깨지면 그 테스트가 3챕터(gate 있는)만 비교하도록 좁힌다.

- [ ] **Step 10: 전체 게이트 + wire fixture** — `uv run ruff check . && uv run pytest -q`. `tests/test_served_wire_snapshot.py`는 새 챕터가 fixture에 없어 실패한다 — Task 5에서 wire 헬퍼를 고친 뒤 재생성하므로 여기서는 그 테스트 실패만 허용(커밋 메시지에 명시).

- [ ] **Step 11: 커밋** — `feat(content): 박세라 영상통화 챕터(FREE_CHAT)를 저작하고 로더·컴파일러를 넓힌다`.

---

### Task 4: Aggregate 저장소·카탈로그·마이그레이션

**Files:**
- Modify: `src/relationship_quest_chat/adapters/content/compiled_repository.py:218-236, 395-435, 480-500`, `aggregate_repository.py:85-262, 375-400`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/content_schema.py:98`, `postgres/schema.py:95-135`, `content_cli/publish.py:180-200`
- Create: `migrations/versions/0002_free_chat.py`
- Modify: `src/relationship_quest_chat/application/catalog.py:30-70`
- Test: `tests/test_free_chat_catalog.py` (신규), PG: `tests/test_admin_schema_migration.py` 패턴 참고

**Interfaces:**
- Produces: `ChapterContent.background_assets` 채워짐(파일·DB 양쪽), 카탈로그 챕터 항목 `"mode"`, `"backgrounds"`, `"turnLimit": null`; DB 컬럼 `content.chapter_versions.turn_limit NULL 허용`, `runtime.chapter_runs.background TEXT NULL`.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_catalog.py
from __future__ import annotations

from tests.content_contracts import DATA
from tests.free_chat_contracts import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.uid_run_store import UidRunStore as RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_catalog_exposes_free_chat_mode_and_backgrounds() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    catalog = store.character_catalog(PARK_SERA_CHARACTER_UID)
    card = next(c for c in catalog["chapters"] if c["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID))
    assert card["number"] == 4
    assert card["turnLimit"] is None
    assert card["mode"] == "FREE_CHAT"
    assert card["backgrounds"] == ["CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"]
    ch3 = next(c for c in catalog["chapters"] if c["number"] == 3)
    assert ch3["mode"] == "CHAPTER" and ch3["backgrounds"] == [] and ch3["turnLimit"] == 10


def test_pinned_content_carries_background_assets() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    content = store._handle.current_content(PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID)
    assert set(content.chapter.background_assets) == {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"}
    assert content.chapter.assets_for("CLUB").scene_facts[0].startswith("세라는 지금 처음 만났던 클럽")
    assert content.chapter.assets_for(None).chapter_asset_id == "park-sera-video-call-hotel-lounge-context-r1"
```

(`store._handle` 접근이 막혀 있으면 `tests/support`의 기존 헬퍼로 content를 얻는 방식을 따른다 — `grep -rn "current_content(" tests | head`.)

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_free_chat_catalog.py -q` → FAIL.

- [ ] **Step 3: compiled_repository / aggregate_repository**

`_materialize_compiled`(compiled_repository 360-395): 
```python
        background_assets = {
            key: parse_chapter_assets(revision, chapter_payload["backgroundAssets"][key], canonical_hash(chapter_payload["backgroundAssets"][key]))
            for key, revision in definition.scene.backgrounds
        }
        activity_revision = definition.scene.activity_revision or (
            definition.terminal.activity_revision if definition.terminal is not None else None
        )
```
next_chapter_id 루프(405-420): `journey_chapters[index+1:]` 중 `turn_limit is not None`인 첫 항목만 후보로 삼는다(없으면 None). `ChapterContent(..., background_assets=background_assets)`.

`ChapterCatalogItem` 생성 3곳(compiled_repository ×2, aggregate_repository ×1): `mode=item.payload["chapterDefinition"]["runtime"].get("mode", "CHAPTER")`, `backgrounds=tuple(sorted(item.payload["chapterDefinition"]["scene"].get("backgrounds", {})))`. aggregate_repository의 `character_detail` 쿼리(92-110)에 `chapter_versions.c.payload` 컬럼을 추가한다(DB 경로도 같은 값).

`aggregate_repository.py:375-400`의 `CompiledChapterVersion(turn_limit=row["turn_limit"])`는 None을 그대로 통과.

- [ ] **Step 4: 스키마 + 마이그레이션**

`content_schema.py:98`: `sa.Column("turn_limit", sa.Integer, nullable=True)`.
`schema.py` chapter_runs: `meeting_context` 아래에 `sa.Column("background", sa.Text),  # FREE_CHAT 배경 키. 그 외 NULL`.

```python
# migrations/versions/0002_free_chat.py
"""FREE_CHAT chapters: nullable turn budget and a per-run background pin.

Revision ID: 0002_free_chat
Revises: 0001_initial_schema
Create Date: 2026-09-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_free_chat"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("chapter_versions", "turn_limit", existing_type=sa.Integer(), nullable=True, schema="content")
    op.add_column("chapter_runs", sa.Column("background", sa.Text(), nullable=True), schema="runtime")


def downgrade() -> None:
    op.drop_column("chapter_runs", "background", schema="runtime")
    op.execute("DELETE FROM content.chapter_versions WHERE turn_limit IS NULL")
    op.alter_column("chapter_versions", "turn_limit", existing_type=sa.Integer(), nullable=False, schema="content")
```

`publish.py:191`의 `"turn_limit": item.turn_limit`는 None 통과. 

- [ ] **Step 5: catalog.py** — 챕터 항목에 `"mode": chapter.mode`, `"backgrounds": list(chapter.backgrounds)` 추가.

- [ ] **Step 6: 통과 확인** — `uv run pytest tests/test_free_chat_catalog.py tests/test_poc_chapter_catalog.py tests/test_aggregate_content_repository.py tests/test_admin_schema_migration.py -q` → PASS. PG가 있으면 `RQC_DATABASE_URL=... uv run pytest -m pg -q`도 통과(마이그레이션 head 비교 테스트가 있으면 `0002_free_chat`을 head로 인식해야 한다 — `grep -rn "0001_initial_schema" tests | head`로 head를 하드코딩한 곳을 찾아 갱신).

- [ ] **Step 7: 커밋** — `feat(content): 배경 자산·mode를 Aggregate와 카탈로그에 싣고 turn_limit을 nullable로 만든다` ([영향]: 마이그레이션 0002 필요).

---

### Task 5: 프롬프트 컴파일 — 턴 블록 선택과 계보 검증 완화

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split_writer.py:76-93`, `split_dialogue.py`(dialogue_turn_block 호출부), `split_opening.py:98`
- Modify: `src/relationship_quest_chat/domain/prompting/modular_frames.py:42-98`
- Modify: `tests/support/served_wire.py:105-262`, `tests/test_served_bundle_invariants.py:78-`
- Regenerate: `tests/fixtures/prompt_hashes/served-wire.json`
- Test: `tests/test_free_chat_prompt.py` (신규)

**Interfaces:**
- Produces: `dialogue_turn_block(*, frame, bundle, persona)`, `opening_turn_block(*, frame, bundle, persona)` — bundle `dialogue.turn_block`/`opening_block`이 있으면 그것을, 없으면 frame 블록을 렌더한다. `resolve_character_context`가 `contract.mode is FREE_CHAT`일 때 체인 접두사 검증만 한다.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_prompt.py
from __future__ import annotations

from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.pipeline import DEFAULT_USER_PROFILE_DISPLAY_NAME
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid, resolve_persona_v5, resolve_quest_chapter, resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, OpeningPromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.modular_frames import resolve_character_context
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import DATA
from tests.free_chat_contracts import (
    PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID, PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.archives import make_pass_archive


def _resolved(background: str | None = None):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, PARK_SERA_VIDEO_CALL_UID)
    persona = resolve_persona_v5(source, quest.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    assets = content.background_assets[background] if background else content.assets
    return quest, content, persona, profile, assets


def _chain(*calls: int):
    base = (
        make_pass_archive(PARK_SERA_CH1_UID, Stage.ACQUAINTANCE),
        make_pass_archive(PARK_SERA_CH2_UID, Stage.FLIRTING),
        make_pass_archive(PARK_SERA_CH3_UID, Stage.DATING),
    )
    return base + tuple(make_pass_archive(PARK_SERA_VIDEO_CALL_UID, Stage.DATING) for _ in calls)


def _text(compiled) -> str:
    return "\n".join(m.content for m in compiled.messages)


def test_free_chat_dialogue_uses_bundle_turn_block_and_selected_background() -> None:
    quest, content, persona, profile, assets = _resolved("CLUB")
    compiler = compiler_for_bundle(content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition)
    compiled = compiler.compile_dialogue(
        persona=persona, relationship_profile=profile, assets=assets, contract=content.contract,
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key, scene_key=content.contract.scene_key, meeting_context=None,
            history=(), current_user_message="뭐 해?", user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=_chain(1),
        ),
        required_predecessors=quest.predecessors(PARK_SERA_VIDEO_CALL_UID),
    )
    text = _text(compiled)
    assert "[FREE_CHAT_TURN]" in text and "[NORMAL_DIALOGUE_TURN]" not in text
    assert "[LOOP_DECISION_LADDER]" in text
    assert "클럽" in text and "라운지에서 화면 너머로" not in text
    assert text.count(f"PAST_CHAPTER_START: {PARK_SERA_VIDEO_CALL_UID}") == 1
    assert "applies_to_stage=DATING" in text


def test_free_chat_opening_uses_bundle_opening_block() -> None:
    quest, content, persona, profile, assets = _resolved()
    compiler = compiler_for_bundle(content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition)
    compiled = compiler.compile_opening(
        persona=persona, relationship_profile=profile, assets=assets, contract=content.contract,
        prompt_input=OpeningPromptInput(
            chapter_key=content.contract.chapter_key, scene_key=content.contract.scene_key, meeting_context=None,
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME, prior_chapter_transcripts=_chain(),
        ),
        required_predecessors=quest.predecessors(PARK_SERA_VIDEO_CALL_UID),
    )
    text = _text(compiled)
    assert "[FREE_CHAT_OPENING_TURN]" in text and "[SESSION_OPENING_TURN]" not in text


def test_free_chat_context_accepts_repeated_call_archives_after_the_prefix() -> None:
    quest, content, persona, profile, assets = _resolved()
    required = quest.predecessors(PARK_SERA_VIDEO_CALL_UID)
    resolve_character_context(persona=persona, relationship_profile=profile, contract=content.contract,
                              assets=assets, prior_chapter_transcripts=_chain(1, 1), required_predecessors=required)
    with pytest.raises(ValueError, match="prior archive chapter order differs"):
        resolve_character_context(persona=persona, relationship_profile=profile, contract=content.contract,
                                  assets=assets, prior_chapter_transcripts=_chain(1)[1:], required_predecessors=required)
    foreign = _chain() + (make_pass_archive(PARK_SERA_CH2_UID, Stage.DATING),)
    with pytest.raises(ValueError, match="free chat archives after the predecessors must be this chapter"):
        resolve_character_context(persona=persona, relationship_profile=profile, contract=content.contract,
                                  assets=assets, prior_chapter_transcripts=foreign, required_predecessors=required)
```

`OpeningPromptInput`의 실제 필드는 `split.py`에서 확인해 맞춘다(`grep -n -A12 "class OpeningPromptInput" src/relationship_quest_chat/domain/prompting/split.py`).

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_free_chat_prompt.py -q` → FAIL (중복 archive 거부, 블록 미선택).

- [ ] **Step 3: split_writer / split_dialogue / split_opening**

```python
def dialogue_turn_block(*, frame: PromptFrame, bundle: SplitPromptBundle, persona: PersonaSpecV5) -> str:
    block = bundle.dialogue.turn_block or frame.writer.normal_turn_block
    return render_field(block, character_name=persona.display_name)


def opening_turn_block(*, frame: PromptFrame, bundle: SplitPromptBundle, persona: PersonaSpecV5) -> str:
    block = bundle.dialogue.opening_block or frame.writer.opening_turn_block
    if block is None:
        raise ValueError("opening prompt frame is unavailable")
    return render_field(block, character_name=persona.display_name)
```

호출부 두 곳에 `bundle=bundle` 추가(둘 다 `compile_*_prompt(frame=, bundle=, …)` 안에서 bundle을 이미 갖고 있다). `split.py:292`의 `opening_turn_block is None` 사전 검사는 `and self._bundle.dialogue.opening_block is None`을 덧붙인다.

- [ ] **Step 4: modular_frames 검증**

```python
    else:
        if required_predecessors is None:
            raise ValueError("carryover compile requires required_predecessors from the quest")
        if contract.mode is ChapterMode.FREE_CHAT:
            prefix = actual_chapters[: len(required_predecessors)]
            if prefix != required_predecessors:
                raise ValueError(
                    "prior archive chapter order differs from required predecessors: "
                    f"expected={required_predecessors}, actual={prefix}"
                )
            if any(uid != contract_chapter_uid for uid in actual_chapters[len(required_predecessors):]):
                raise ValueError("free chat archives after the predecessors must be this chapter")
        elif actual_chapters != required_predecessors:
            raise ValueError(...)  # 기존
    if contract.mode is not ChapterMode.FREE_CHAT and len(actual_chapters) != len(set(actual_chapters)):
        raise ValueError("prior archive chapters must not contain duplicates")
```

`contract_chapter_uid`는 contract에 없다 — archive의 chapter_uid는 UID고 contract는 chapter_key만 안다. 해결: `resolve_character_context`에 `chapter_uid: UUID | None = None` 인자를 추가하고, FREE_CHAT이면 필수로 한다. `ChapterModelPipeline.__init__`의 `R5SplitGenerationContext`에 `chapter_uid: UUID | None = None` 필드를 추가해 `pipeline.py make()`에서 `chapter.chapter_uid`를 넣는다. 테스트는 `chapter_uid=PARK_SERA_VIDEO_CALL_UID`를 넘긴다(위 테스트 3개의 `resolve_character_context`·`compile_*` 호출에 `chapter_uid=` 추가 — `compile_dialogue`/`compile_opening` 시그니처에도 `chapter_uid: UUID | None = None`을 더해 `compile_*_prompt`로 전달).

- [ ] **Step 5: served wire 헬퍼와 invariants**

`tests/support/served_wire.py served_wire_hashes`: `if content.prompt_bundle.assessment is None:` 이면 `assessment`/`final`/`userFinalMessage`/`legacyJsonRepair` 해시를 `None`으로 두고 dialogue + active text 카운트만 계산한다. `_prior_chapter_transcripts`는 그대로(선행 3개). `tests/test_served_wire_snapshot.py`의 `_EXPECTED_WIRE_FIELDS` 비교가 None 값을 허용하도록 "키 집합은 같고 값은 None 가능"으로 조정.

`tests/test_served_bundle_invariants.py::test_served_bundle_invariants`: 첫 줄에 `if content.prompt_bundle.assessment is None: pytest.skip("FREE_CHAT bundle has no assessor")`.

`uv run python scripts/freeze_served_wire.py` 실행 → diff는 `79a8a81a-…/a7c0f1e2-…` 항목 **추가만**이어야 한다. `git diff tests/fixtures/prompt_hashes/served-wire.json`으로 확인하고, 기존 항목 해시가 하나라도 바뀌면 중단(Task 2·5의 회귀).

- [ ] **Step 6: 통과 확인** — `uv run pytest tests/test_free_chat_prompt.py tests/test_served_wire_snapshot.py tests/test_served_bundle_invariants.py tests/test_character_context_frame.py tests/test_prompt_frame.py -q` → PASS.

- [ ] **Step 7: 커밋** — `feat(prompting): FREE_CHAT 턴 블록 선택과 통화 archive 체인 검증을 추가한다` (wire fixture diff 포함을 [영향]에 명시).

---

### Task 6: 런타임 — 예산·정산·assessment 부재

**Files:**
- Modify: `src/relationship_quest_chat/application/chapter_runtime.py:84-112, 322-350`
- Modify: `src/relationship_quest_chat/application/run_query.py:50-65, 140-150`
- Modify: `src/relationship_quest_chat/application/turn_intake.py:254-320, 381-400`
- Modify: `src/relationship_quest_chat/application/pipeline.py:45-95`, `adapters/llm/role_clients.py:54-95`, `ports/author.py:147-160`
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py:153-172` (`assessor_version: str | None`)
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py:384, 1354-1480, 2197`, `postgres/repository.py:329, 675-710, 2916, 3206`
- Test: `tests/test_free_chat_runtime.py` (신규)

**Interfaces:**
- Produces: `ChapterRuntime.end_without_settlement(snapshot) -> ChapterSnapshot`; `_dto` `turn.remaining/maximum = None`; `TurnIntake._route`가 `terminal_action is None`이면 `None`; `commit_turn(enqueue_assessment=bundle.assessment is not None)`; 저장소 `_enqueue`는 `assessor_version is None`이면 생략.

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_runtime.py
from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime, ChapterRuntimeViolation
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.resolvers import quest_for_character_uid, resolve_quest_chapter
from tests.content_contracts import DATA
from tests.free_chat_contracts import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID, PARK_SERA_CH3_UID


def _start(chapter_uid):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, chapter_uid)
    runtime = ChapterRuntime()
    snapshot = runtime.start("run_x", contract=content.contract, initial_state=content.definition.initial_state, assets=content.assets)
    return runtime, snapshot


def test_free_chat_never_resolves_on_turn_count() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    for turn in range(1, 26):
        snap = runtime.commit_dialogue(snap, user_message=f"u{turn}", character_dialogue=f"c{turn}")
        assert snap.status is ChapterStatus.ACTIVE
    assert len(snap.dialogue_turns) == 25 and snap.settlement_cutoff_turn is None


def test_gated_chapter_still_resolves_at_its_budget() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    for turn in range(1, 11):
        snap = runtime.commit_dialogue(snap, user_message=f"u{turn}", character_dialogue=f"c{turn}")
    assert snap.status is ChapterStatus.RESOLVING


def test_end_without_settlement_closes_an_active_free_chat() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    snap = runtime.commit_dialogue(snap, user_message="u", character_dialogue="c")
    ended = runtime.end_without_settlement(snap)
    assert ended.status is ChapterStatus.COMPLETED and ended.settlement is None
    assert runtime.end_without_settlement(ended).status is ChapterStatus.COMPLETED  # 멱등


def test_end_without_settlement_refuses_gated_chapters() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    with pytest.raises(ChapterRuntimeViolation, match="requires a settlement"):
        runtime.end_without_settlement(snap)
```

그리고 intake·저장소 테스트(같은 파일):

```python
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory, StubDialogue
from tests.support.free_chat_journey import completed_park_sera_playthrough  # Task 9에서 만듦 — 여기서는 아래 대체 헬퍼 사용


def test_free_chat_turn_routes_nothing_and_enqueues_no_assessment() -> None:
    """Task 9 이전에는 통화 run을 직접 만들 수 없으므로, 이 테스트는 Task 9의 헬퍼가 생긴 뒤 활성화한다."""
    pytest.skip("enabled in Task 9")
```

- [ ] **Step 2: 실패 확인** — `uv run pytest tests/test_free_chat_runtime.py -q` → FAIL (`dialogue exceeds the chapter turn limit` / `end_without_settlement` 없음).

- [ ] **Step 3: chapter_runtime**

```python
    def commit_dialogue(self, snapshot, *, user_message, character_dialogue):
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation(...)
        turn_no = len(snapshot.dialogue_turns) + 1
        limit = snapshot.contract.turn_limit
        if limit is not None and turn_no > limit:
            raise ChapterRuntimeViolation("dialogue exceeds the chapter turn limit")
        turn = DialogueTurn(...)
        turns = (*snapshot.dialogue_turns, turn)
        if limit is not None and turn_no == limit:
            return replace(snapshot, status=ChapterStatus.RESOLVING, dialogue_turns=turns, settlement_cutoff_turn=turn_no)
        return replace(snapshot, dialogue_turns=turns)

    def end_without_settlement(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        """Close a chapter that has nothing to settle (no gate) — a free chat hang-up.

        No settlement, no final line, no objective record: the run keeps exactly the
        ordinary turns it played. Idempotent on COMPLETED.
        """
        if snapshot.contract.gate_table is not None:
            raise ChapterRuntimeViolation("this chapter requires a settlement to complete")
        if snapshot.status is ChapterStatus.COMPLETED:
            return snapshot
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation(f"cannot end a chapter that is {snapshot.status.value}")
        return replace(snapshot, status=ChapterStatus.COMPLETED)
```

`settle()`·`begin_finalization()`은 손대지 않는다(정산 경로는 gate가 있는 챕터만 도달).

- [ ] **Step 4: run_query `_dto`** — `remaining = None if maximum is None else max(0, maximum - used)`.

- [ ] **Step 5: turn_intake** — `_route` 첫 줄에 `if snap.contract.terminal_action is None: return None`. `send_message`의 `commit_turn(..., enqueue_assessment=rec.chapter_content.prompt_bundle.assessment is not None)` (`rec.chapter_content`가 None인 레거시 경로는 `True` 유지).

- [ ] **Step 6: pipeline / role clients**

`ports/author.py RoleClients`: `assessor: StructuredAuthorClient | None`, `final: StructuredAuthorClient | None`. `role_clients.clients_for`: `expected` dict를 `assessment`/`final_dialogue`가 None이면 해당 role을 빼고 만들고, assessor/final client는 None. `pipeline.py make()`: 
```python
        assessment_validator = (
            TurnAssessmentValidator(RelationshipRuleSet.for_version(chapter.prompt_bundle.assessment.relationship_rule_set_version))
            if chapter.prompt_bundle.assessment is not None else None
        )
```
`SplitPromptCompiler(..., assessor_model_config_version=...)`는 `generation.model_configs.get("assessor")`가 없으면 `None`을 넘긴다 — 컴파일러 생성자에서 그 값이 필수면 `str | None`으로 완화(assessment 컴파일 시에만 필요). `ChapterModelPipeline.__init__`의 `assessor_client`/`final_dialogue_client` 타입을 `| None`으로 하고 `assess_turn`/`generate_final_dialogue` 진입부에서 `None`이면 `ValueError("this chapter has no assessor")`.

- [ ] **Step 7: 저장소 — assessor_version None**

`ports PersistedRun.assessor_version: str | None`. in_memory `create_run`: `assessor_version = bundle.assessment.prompt_version if bundle.assessment is not None else None`; `_enqueue`를 부르는 세 곳(`commit_turn`, `project_generation_text`, `commit_generation_text`)에서 `if run.assessor_version is not None: self._enqueue(...)` (commit_turn은 `enqueue_assessment and run.assessor_version is not None`). pg: `create_run` 동일, `_header.assessor_version` 동일, `commit_turn`/`project_generation_text`/`commit_generation_text`의 `_enqueue` 호출을 `header.assessor_version is not None` 조건으로.

- [ ] **Step 8: 통과 확인** — `uv run ruff check . && uv run pytest -q` 전체 PASS (기존 스위트 불변 확인이 목적).

- [ ] **Step 9: 커밋** — `feat(runtime): 예산·router·assessor의 부재로 통화 턴을 처리한다`.

---

### Task 7: 저장소 — background pin과 COMPLETED playthrough 부착

**Files:**
- Modify: `src/relationship_quest_chat/ports/chapter_run_repository.py:129-172`
- Modify: `src/relationship_quest_chat/adapters/storage/in_memory.py:384-470, 605-616, _persisted`
- Modify: `src/relationship_quest_chat/adapters/storage/postgres/repository.py:321-372, 412-455, _header_query/_persisted`
- Test: `tests/test_free_chat_storage.py` (신규, in-memory + `@pytest.mark.pg`)

**Interfaces:**
- Produces: `NewRun.background: str | None = None`, `PersistedRun.background: str | None = None`; 저장소 규칙: `initial_snapshot.contract.gate_table is None`인 run은 (a) `status=COMPLETED`인 playthrough에도 들어가고 (b) playthrough의 `content_release_id`와 run의 release가 달라도 된다. gate가 있는 run은 기존 규칙 그대로. `list_playthrough_runs`는 `started_at` 오름차순을 보장한다(문서화 + 정렬).

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_storage.py
from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError, NewRun
from tests.free_chat_contracts import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID, PARK_SERA_CH1_UID
from tests.support.free_chat_storage import (  # 이 태스크에서 만든다
    completed_playthrough, free_chat_content, gated_content, new_run,
)


def test_free_chat_run_joins_a_completed_playthrough_with_its_background() -> None:
    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = free_chat_content(repo)
    run = new_run(repo, "run_call1", playthrough_id, content, background="CLUB", carryover_from_run_id=None, user_id="u1")
    persisted = repo.load_run("run_call1", user_id="u1")
    assert persisted.background == "CLUB"
    assert persisted.assessor_version is None
    assert repo.find_latest_completed_playthrough(user_id="u1", character_uid=PARK_SERA_CHARACTER_UID).playthrough_id == playthrough_id


def test_gated_run_still_cannot_join_a_completed_playthrough() -> None:
    repo = InMemoryChapterRunRepository()
    playthrough_id = completed_playthrough(repo, user_id="u1")
    content = gated_content(repo, PARK_SERA_CH1_UID)
    with pytest.raises(ChapterRepositoryError, match="not active"):
        new_run(repo, "run_again", playthrough_id, content, background=None, carryover_from_run_id=None, user_id="u1")


def test_free_chat_run_may_use_a_newer_release_than_its_playthrough() -> None:
    """옛 release로 완주한 사용자도 새 release의 통화 챕터를 열 수 있다."""
    ...  # completed_playthrough(release_id="release-old") 뒤 free_chat_content(현재 release)로 new_run → 성공


def test_playthrough_runs_are_listed_in_start_order() -> None:
    ...  # 통화 run 두 개를 순서대로 만들고 list_playthrough_runs의 run_id 순서를 검증


@pytest.mark.pg
def test_postgres_persists_background_and_null_assessor(pg_clean) -> None:
    ...  # PostgresChapterRunRepository로 위 첫 테스트와 같은 시나리오 + 재기동(load_run) 검증
```

`tests/support/free_chat_storage.py`는 `tests/test_poc_store_persistence.py`의 in-memory 저장소 직접 사용 패턴을 따라 만든다: `completed_playthrough()`는 ch1 run을 `create_run`으로 만든 뒤 `record_completion(..., complete_playthrough=True)`로 PASS settlement가 있는 COMPLETED snapshot을 기록(정산 snapshot은 `tests/test_poc_store_persistence.py`의 기존 fixture snapshot을 재사용). `free_chat_content()`는 `InMemoryChapterRunRepository().content_repository`(UidRunStore가 쓰는 것)에서 `pinned/current` content를 얻는다 — 존재하는 헬퍼 이름은 `grep -n "def current_content\|def content_repository" src/relationship_quest_chat/adapters/storage/in_memory.py`로 확인.

- [ ] **Step 2: 실패 확인** — FAIL (`NewRun.__init__() got an unexpected keyword 'background'`).

- [ ] **Step 3: 포트** — `NewRun.background: str | None = None`(docstring: FREE_CHAT 배경 키, 그 외 None), `PersistedRun.background: str | None = None`.

- [ ] **Step 4: in_memory**

`create_run`:
```python
            gated = initial_snapshot.contract.gate_table is not None
            ...
            elif gated and (session.user_id, session.character_uid, session.content_release_id) != (...):
                raise ChapterRepositoryError("quest session belongs to another lineage")
            elif not gated and (session.user_id, session.character_uid) != (new_run.user_id, new_run.character_uid):
                raise ChapterRepositoryError("quest session belongs to another owner or character")
            elif gated and session.status != "ACTIVE":
                raise ChapterRepositoryError(f"quest session is not active: {new_run.quest_session_id}")
            elif not gated and session.status not in {"ACTIVE", "COMPLETED"}:
                raise ChapterRepositoryError(f"quest session cannot host a free chat: {session.status}")
```
`_StoredRun.background`, `_persisted`에 `background=run.background`. `list_playthrough_runs`: `sorted(..., key=lambda r: (r.started_at, r.run_id))`.

- [ ] **Step 5: postgres**

`create_run` insert에 `background=new_run.background`; `_ensure_playthrough(conn, new_run, gated)` — gated면 기존 검사, 아니면 owner/character만 비교하고 status ∈ {ACTIVE, COMPLETED}. `_header_query`에 `chapter_runs.c.background`, `_persisted`에 전달. `list_playthrough_runs` 쿼리에 `order_by(started_at, id)`.

- [ ] **Step 6: 통과 확인** — `uv run pytest tests/test_free_chat_storage.py tests/test_poc_store_persistence.py tests/test_admin_postgres_repository.py -q`; PG 있으면 `-m pg`.

- [ ] **Step 7: 커밋** — `feat(storage): 통화 run의 배경 pin과 COMPLETED playthrough 부착을 허용한다`.

---

### Task 8: 계보 — 통화 archive 투영

**Files:**
- Modify: `src/relationship_quest_chat/domain/chapter/transcript.py:159-235`
- Modify: `src/relationship_quest_chat/application/assessment_input.py:53-90`
- Modify: `src/relationship_quest_chat/application/run_handle.py:112-175`, `run_support.py:229-235`, `chat_generation_worker/dialogue.py:312-334`
- Test: `tests/test_free_chat_lineage.py` (신규)

**Interfaces:**
- Produces: `build_free_chat_archive(snapshot, quest_session_id, *, chapter_uid) -> ChapterDialogueArchive`(COMPLETED, gate 없음, 일반 턴 ≥1); `lineage_archive_of(snapshot, quest_session_id, *, chapter_uid) -> ChapterDialogueArchive | None` — gate 있으면 `pass_archive_of`, 없으면 COMPLETED이고 턴이 있을 때 free-chat archive, 아니면 None. `RunRecord.pass_archive`는 이제 "이 run이 계보에 기여하는 archive"다(이름은 유지, docstring 갱신).

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_lineage.py
from __future__ import annotations

import pytest

from relationship_quest_chat.application.assessment_input import lineage_archive_of
from relationship_quest_chat.domain.chapter.transcript import ChapterTranscriptViolation, build_free_chat_archive
from relationship_quest_chat.domain.relationship.models import Stage
from tests.free_chat_contracts import PARK_SERA_VIDEO_CALL_UID
from tests.test_free_chat_runtime import _start


def _ended_call(turns: int):
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    for i in range(turns):
        snap = runtime.commit_dialogue(snap, user_message=f"u{i}", character_dialogue=f"c{i}")
    return runtime.end_without_settlement(snap)


def test_free_chat_archive_keeps_every_turn_and_resulting_stage_dating() -> None:
    archive = build_free_chat_archive(_ended_call(3), "quest_1", chapter_uid=PARK_SERA_VIDEO_CALL_UID)
    assert archive.resulting_stage is Stage.DATING
    assert len(archive.messages) == 6 and archive.messages[0].content == "u0"


def test_free_chat_archive_rejects_open_or_empty_calls() -> None:
    runtime, active = _start(PARK_SERA_VIDEO_CALL_UID)
    with pytest.raises(ChapterTranscriptViolation, match="COMPLETED"):
        build_free_chat_archive(active, "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID)
    with pytest.raises(ChapterTranscriptViolation, match="ordinary dialogue"):
        build_free_chat_archive(_ended_call(0), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID)


def test_lineage_archive_of_dispatches_on_gate_absence() -> None:
    assert lineage_archive_of(_ended_call(2), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is not None
    assert lineage_archive_of(_ended_call(0), "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is None
    _runtime, active = _start(PARK_SERA_VIDEO_CALL_UID)
    assert lineage_archive_of(active, "q", chapter_uid=PARK_SERA_VIDEO_CALL_UID) is None
```

- [ ] **Step 2: 실패 확인** — ImportError.

- [ ] **Step 3: 구현**

```python
# transcript.py
def build_free_chat_archive(snapshot, quest_session_id, *, chapter_uid) -> ChapterDialogueArchive:
    """A gate-less (free chat) run's transcript as lineage memory: ordinary turns only."""
    if snapshot.status is not ChapterStatus.COMPLETED:
        raise ChapterTranscriptViolation("archive requires a COMPLETED chapter")
    if snapshot.contract.gate_table is not None:
        raise ChapterTranscriptViolation("gated chapters archive through their PASS settlement")
    if not snapshot.dialogue_turns:
        raise ChapterTranscriptViolation("archive requires ordinary dialogue")
    expected = tuple(range(1, len(snapshot.dialogue_turns) + 1))
    if tuple(t.turn_no for t in snapshot.dialogue_turns) != expected:
        raise ChapterTranscriptViolation("committed dialogue turns are not contiguous")
    messages = []
    for turn in snapshot.dialogue_turns:
        messages.extend((ChatMessage(role=ChatRole.USER, content=turn.user_message),
                         ChatMessage(role=ChatRole.ASSISTANT, content=turn.character_dialogue)))
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id, run_id=snapshot.run_id, chapter_uid=chapter_uid,
        resulting_stage=snapshot.contract.entry_stage, messages=tuple(messages),
    )
```

```python
# assessment_input.py
def lineage_archive_of(snapshot, quest_session_id, *, chapter_uid) -> ChapterDialogueArchive | None:
    if snapshot.contract.gate_table is not None:
        return pass_archive_of(snapshot, quest_session_id, chapter_uid=chapter_uid)
    if snapshot.status is not ChapterStatus.COMPLETED or not snapshot.dialogue_turns:
        return None
    return build_free_chat_archive(snapshot, quest_session_id, chapter_uid=chapter_uid)
```

`run_handle.sync`/`rehydrate`의 `pass_archive_of(...)` 두 곳과 worker `dialogue._prior_archives`의 `pass_archive_of(...)`를 `lineage_archive_of(...)`로 바꾼다(워커 오류 문구 "carryover ancestor is not a PASS run" → "carryover ancestor has no lineage archive"). `run_support.lineage_chain` docstring을 "PASS 또는 완료된 통화" 로 갱신.

- [ ] **Step 4: 통과 확인** — `uv run pytest tests/test_free_chat_lineage.py tests/test_poc_carryover_lineage.py tests/test_chat_generation_worker.py -q`.

- [ ] **Step 5: 커밋** — `feat(lineage): 통화 전사를 계보 archive로 투영한다`.

---

### Task 9: Journey — 통화 세션 생성, 카드, 자동 닫기, 배경 plumbing

**Files:**
- Modify: `src/relationship_quest_chat/application/journey.py:50-222, 224-350, 352-470`
- Modify: `src/relationship_quest_chat/application/run_handle.py:185-205`, `pipeline.py:45-95`, `chat_generation_worker/dialogue.py:294-310`
- Modify: `src/relationship_quest_chat/application/chapter_close.py:58-70, 256-262, 578-584`
- Modify: `src/relationship_quest_chat/adapters/http/service.py:163-230`, `app.py:438-451, 790-820`
- Create: `tests/support/free_chat_journey.py`
- Test: `tests/test_free_chat_journey.py` (신규); `tests/test_free_chat_runtime.py`의 skip 해제

**Interfaces:**
- Produces: `JourneyService.create(..., background: str | None = None)`, `resume_or_create_session(..., background=None)`; `RunHandle.pipeline_for(*, content, prior_archives, background: str | None = None)`; `PipelineFactory.make(*, content, prior_archives, background: str | None = None)`; `tests/support/free_chat_journey.completed_park_sera_playthrough(store, user_id) -> str`(ch1·ch2·ch3를 finalize로 PASS시켜 COMPLETED playthrough id 반환).

- [ ] **Step 1: 헬퍼 `tests/support/free_chat_journey.py`**

박세라 세 챕터는 gate가 `minPositiveMeaningful=4, minDistinctReasons=2, prerequisite 없음`이므로(ch3도 prerequisite null), 서로 다른 reason 두 종류로 긍정 assessment 4턴이면 finalize가 PASS다.

```python
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.free_chat_contracts import PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID, PARK_SERA_CHARACTER_UID
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory, StubAssessment, StubDialogue, simple_assessment

_REASONS = ("RESPECTFUL_CURIOSITY", "SHARED_INTEREST")  # relationship-rules-v2 코드 중 긍정 2종 — rules.py로 확인


def _pass_pipeline(turns: int = 4) -> ScriptedPipeline:
    return ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {i}") for i in range(turns)],
        assess_script=[StubAssessment(simple_assessment(_REASONS[i % 2], RelationshipAxis.FAMILIARITY)) for i in range(turns)],
        relationship_rules=RelationshipRuleSet.v2(),
    )


def free_chat_store(pipeline: ScriptedPipeline | None = None) -> RunStore:
    return RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()), repository=InMemoryChapterRunRepository())


def pass_chapter(store: RunStore, chapter_uid, *, user_id: str, idem: str) -> dict:
    run = store.resume_or_create_session(PARK_SERA_CHARACTER_UID, chapter_uid, user_id=user_id, idempotency_key=idem)
    for i in range(4):
        store.send_message(run["runId"], f"말 {i}", user_id=user_id)
    store.drain_assessments()
    final = store.finalize(run["runId"], user_id=user_id, client_action_id=f"{idem}-fin")
    assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    return final


def completed_park_sera_playthrough(store: RunStore, user_id: str = "oauth-user") -> str:
    factory = store._pipeline_factory  # ScriptedPipelineFactory; by_chapter로 챕터별 스크립트를 줄 수 있음
    for n, uid in enumerate((PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID), start=1):
        factory.pipeline = _pass_pipeline()  # 실제 속성명은 ScriptedPipelineFactory 정의로 확인
        pass_chapter(store, uid, user_id=user_id, idem=f"ch{n}")
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=user_id)
    assert journey["journeyStatus"] == "COMPLETED" and journey["capabilities"]["freeChat"]["unlocked"]
    return journey["playthroughId"]
```

`simple_assessment`의 시그니처와 v2 reason code 이름은 `tests/test_poc_live_generation.py`·`src/.../domain/relationship/rules.py`에서 확인해 맞춘다. 박세라 번들이 `assessorVocabulary v3`이므로 rules v2가 맞다.

- [ ] **Step 2: 실패하는 테스트**

```python
# tests/test_free_chat_journey.py
from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import BadRequest, ChapterNotActive, ChapterNotAvailable
from tests.free_chat_contracts import PARK_SERA_CH3_UID, PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_journey import completed_park_sera_playthrough, free_chat_store
from tests.test_poc_live_generation import ScriptedPipeline, StubDialogue

U = "oauth-user"


def _call(store, idem, background=None, turns=0):
    run = store.resume_or_create_session(PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID, user_id=U, idempotency_key=idem, background=background)
    for i in range(turns):
        store.send_message(run["runId"], f"통화 {i}", user_id=U)
    return run


def test_video_call_is_locked_until_the_playthrough_is_completed() -> None:
    store = free_chat_store()
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
    card = next(c for c in journey["chapters"] if c["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID))
    assert card["status"] == "LOCKED"
    with pytest.raises(ChapterNotAvailable):
        _call(store, "c0")


def test_first_call_carries_all_three_chapters_and_pins_the_background() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue(f"세라 {i}") for i in range(20)])
    run = _call(store, "call1", background="CLUB", turns=18)
    assert run["turn"]["maximum"] is None
    dto = store.get(run["runId"], user_id=U)
    assert dto["chapter"]["status"] == "ACTIVE" and dto["turn"]["used"] == 18
    prompt_input = store._pipeline_factory.pipeline.dialogue_prompt_inputs[-1]
    assert [a.chapter_uid for a in prompt_input.prior_chapter_transcripts][-1] == PARK_SERA_CH3_UID
    assert len(prompt_input.prior_chapter_transcripts) == 3
    make_call = store._pipeline_factory.make_calls[-1]
    assert make_call["background"] == "CLUB"


def test_end_closes_the_call_and_the_next_session_is_a_new_run_with_the_previous_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue(f"세라 {i}") for i in range(10)])
    first = _call(store, "call1", background="CLUB", turns=2)
    ended = store.end(first["runId"], user_id=U, client_action_id="hangup-1")
    assert ended["chapter"]["status"] == "COMPLETED" and ended["settlement"] is None
    assert store.end(first["runId"], user_id=U, client_action_id="hangup-2")["chapter"]["status"] == "COMPLETED"
    with pytest.raises(ChapterNotActive):
        store.send_message(first["runId"], "더", user_id=U)
    second = _call(store, "call2", background="HOTEL_LOUNGE", turns=1)
    assert second["runId"] != first["runId"]
    prompt_input = store._pipeline_factory.pipeline.dialogue_prompt_inputs[-1]
    chain = [a.chapter_uid for a in prompt_input.prior_chapter_transcripts]
    assert chain[-1] == PARK_SERA_VIDEO_CALL_UID and len(chain) == 4
    assert prompt_input.prior_chapter_transcripts[-1].run_id == first["runId"]


def test_reconnect_without_end_auto_closes_the_previous_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue(f"세라 {i}") for i in range(10)])
    first = _call(store, "call1", turns=1)
    second = _call(store, "call2", turns=0)
    assert second["runId"] != first["runId"]
    assert store.get(first["runId"], user_id=U)["chapter"]["status"] == "COMPLETED"
    with pytest.raises(ChapterNotActive):
        store.send_message(first["runId"], "더", user_id=U)


def test_empty_call_is_closed_but_not_remembered() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue("세라")])
    first = _call(store, "call1", turns=0)
    store.end(first["runId"], user_id=U, client_action_id="h")
    _call(store, "call2", turns=1)
    chain = store._pipeline_factory.pipeline.dialogue_prompt_inputs[-1].prior_chapter_transcripts
    assert len(chain) == 3


def test_same_idempotency_key_replays_the_same_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    a = _call(store, "same")
    b = _call(store, "same")
    assert a["runId"] == b["runId"]


def test_bad_background_and_carryover_are_rejected() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    with pytest.raises(BadRequest, match="unsupported background"):
        _call(store, "c1", background="BEACH")
    with pytest.raises(BadRequest, match="background is FREE_CHAT only"):
        store.resume_or_create_session(PARK_SERA_CHARACTER_UID, PARK_SERA_CH3_UID, user_id=U, idempotency_key="x", background="CLUB")


def test_third_chapter_pass_still_completes_the_playthrough_and_names_no_next_chapter() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
    ch3 = next(c for c in journey["chapters"] if c["chapterUid"] == str(PARK_SERA_CH3_UID))
    assert ch3["status"] == "PASSED"
    call = next(c for c in journey["chapters"] if c["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID))
    assert call["status"] == "AVAILABLE" and call["activeRunId"] is None
```

`store.end`는 Task 10에서 생긴다 — 이 태스크에서는 `end` 관련 두 테스트를 `pytest.importorskip` 대신 `@pytest.mark.skip(reason="Task 10")`로 두고, Task 10에서 해제한다. 나머지는 여기서 통과시킨다.

- [ ] **Step 3: 실패 확인** — `uv run pytest tests/test_free_chat_journey.py -q` → FAIL.

- [ ] **Step 4: PipelineFactory / RunHandle / worker — background**

`pipeline.py make(..., background: str | None = None)`: `assets = chapter.assets_for(background)`; `ChapterModelPipeline(assets=assets, ...)`; `R5SplitGenerationContext(chapter_uid=chapter.chapter_uid, ...)`(Task 5). `run_handle.pipeline_for(..., background=None)`: 캐시 키에 `background` 추가, `make(background=background)`. `rehydrate`: `pipeline_for(content=content, prior_archives=prior_archives, background=persisted.background)`. worker `_pipeline_for`: 키에 `persisted.background`, `make(background=persisted.background)`. `ScriptedPipelineFactory.make`는 `**kwargs`를 `make_calls`에 기록하므로 시그니처만 맞추면 된다(확인: `grep -n "def make" tests/test_poc_live_generation.py`).

- [ ] **Step 5: journey.create — 통화 분기**

`create()` 시그니처에 `background: str | None = None`. 초반, `content` 해석 전에 gate-less 판정이 필요하므로 content를 먼저 해석한다(현재 release로; playthrough release 고정은 gated에만 의미가 있음):

```python
        content = self._handle.current_content(character_uid, chapter_uid, release_id=selected_release_id)
        chapter_content = content.chapter
        gated = chapter_content.contract.gate_table is not None
        if background is not None and gated:
            raise BadRequest("background is FREE_CHAT only")
        if not gated:
            return self._create_free_chat(character_uid=character_uid, chapter_uid=chapter_uid, content=content,
                                          background=background, carryover_from_run_id=carryover_from_run_id,
                                          run_id=run_id, user_id=user_id, voice_set=voice_set,
                                          user_display_name=user_display_name, opening_line=opening_line,
                                          meeting_context=meeting_context)
```

주의: 기존 `create()`는 `current_content`를 carryover 검증 뒤에 부른다. gated 경로의 순서를 바꾸지 않으려면 `_is_gate_less(character_uid, chapter_uid)`를 카탈로그(`ChapterCatalogItem.turn_limit is None`)로 먼저 판정하고, gated면 기존 코드로 진입, 아니면 `_create_free_chat`로 분기한다 — 기존 create 본문은 한 줄도 바뀌지 않는다.

```python
    def _create_free_chat(self, *, character_uid, chapter_uid, content, background, carryover_from_run_id,
                          run_id, user_id, voice_set, user_display_name, opening_line, meeting_context):
        if carryover_from_run_id is not None:
            raise BadRequest("free chat computes its own lineage; carryoverFromRunId is not accepted")
        if meeting_context is not None:
            raise BadRequest("meetingContext is not accepted for free chat")
        chapter_content = content.chapter
        try:
            assets = chapter_content.assets_for(background)
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc  # "unsupported background: BEACH"
        completed = self._handle._repository.find_latest_completed_playthrough(user_id=user_id, character_uid=character_uid)
        if completed is None:
            raise ChapterNotAvailable(CHAPTER_LOCKED)
        playthrough_id = completed.playthrough_id
        runs = self._handle._repository.list_playthrough_runs(playthrough_id=playthrough_id, user_id=user_id)
        # 접속은 항상 새 통화다: end를 못 받은 ACTIVE 통화는 먼저 닫아 계보에 넣는다.
        for run in runs:
            if run.snapshot.status in OPEN_STATUSES:
                if run.snapshot.contract.gate_table is not None:
                    raise ChapterNotAvailable("another chapter session is already in progress")
                self._end.end(run.run_id, user_id=user_id, client_action_id=f"auto:{run_id or 'session'}")
        runs = self._handle._repository.list_playthrough_runs(playthrough_id=playthrough_id, user_id=user_id)
        prior = list(self._passed_predecessor_archives(playthrough_id=playthrough_id, user_id=user_id, content=content))
        for run in runs:
            if run.chapter_uid != chapter_uid:
                continue
            archive = lineage_archive_of(run.snapshot, playthrough_id, chapter_uid=chapter_uid)
            if archive is not None:
                prior.append(archive)
        prior_archives = tuple(prior)
        predecessor_run_id = prior_archives[-1].run_id
        pipeline = self._handle.pipeline_for(content=content, prior_archives=prior_archives, background=background)
        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        opening = None if self._handle._generated_session_opening_enabled else (opening_line or opening_line_for(chapter_content.definition.chapter_key))
        snapshot = self._handle._runtime.start(run_id, contract=chapter_content.contract,
                                               initial_state=chapter_content.definition.initial_state,
                                               assets=assets, opening_dialogue=opening)
        new_run = NewRun(run_id=run_id, user_id=user_id, quest_session_id=playthrough_id, new_quest_session=False,
                         character_uid=character_uid, chapter_uid=chapter_uid, meeting_context=None,
                         carryover_from_run_id=predecessor_run_id, content=content, voice_set=voice_set,
                         user_display_name=user_display_name, background=background)
        self._handle._repository.create_run(new_run, initial_snapshot=snapshot)
        rec = RunRecord(..., prior_archives=prior_archives, carryover_from_run_id=predecessor_run_id, ...)  # create()의 RunRecord 생성과 동일 인자
        self._handle._runs[run_id] = rec
        return self._query._dto(rec, character_dialogue=None, route=None, reaction=None)
```

`self._end`는 Task 10의 `ChapterEnd`다 — 이 태스크에서는 `JourneyService.__init__(handle, query, end=None)`로 받고, `end`가 None이면 자동 닫기 대신 `self._handle._runtime.end_without_settlement` + `record_completion`을 직접 호출하는 private `_auto_close(run)`을 두어 Task 10에서 `ChapterEnd`로 치환한다. (더 단순하게: `_auto_close`를 이 태스크에서 만들고 Task 10의 `ChapterEnd.end`가 같은 코드를 쓰도록 `run_support.py`에 `close_without_settlement(handle, rec) -> RunRecord` 자유 함수로 둔다.)

`_passed_predecessor_archives`는 `content.chapter.required_predecessors`(ch1·ch2·ch3)를 COMPLETED playthrough의 run에서 찾는다 — 기존 함수 그대로 동작.

- [ ] **Step 6: journey.character_journey — 통화 카드**

`for content in bundles:` 루프에서 `if content.chapter.contract.gate_table is None:` 분기:
```python
                status = "IN_PROGRESS" if open_run is not None else ("AVAILABLE" if completed is not None else "LOCKED")
                active_run_id = None  # 통화는 재개하지 않는다
```
단, `runs`는 `selected = active or completed`에서 오므로 완주 뒤 새 playthrough를 다시 시작한 사용자는 `selected=active`가 된다. 통화 카드는 항상 `completed` playthrough의 run으로 계산해야 하므로, 통화 챕터에 대해서만 `completed_runs = list_playthrough_runs(completed.playthrough_id)`를 따로 읽어 `open_run`·`latest`를 구한다.

`resume_or_create_session`: `background` 인자 추가; 카드가 통화 챕터면 `activeRunId` 재개·`PASSED` 검사·`open_elsewhere` 검사를 건너뛰고 `playthrough_id=None`으로 `create(background=background)`를 부른다(내부에서 `_create_free_chat`).

- [ ] **Step 7: chapter_close — 완주·다음 챕터 판정**

`_next_chapter_uid`: `for later in journey_chapters[index+1:]: if later.turn_limit is not None: return later.chapter_uid` / 없으면 None.
`completing_playthrough` 두 곳: `rec.content.journey_chapters[-1]` → `[c for c in rec.content.journey_chapters if c.turn_limit is not None][-1]`.

- [ ] **Step 8: service / app** — `RunStore.create(..., background=None)`, `resume_or_create_session(..., background=None)`; `OpenChapterSessionBody.background: str | None = Field(default=None, max_length=64)`; `POST /v1/runs` body 모델에도 같은 필드; 라우트에서 `background=body.background` 전달.

- [ ] **Step 9: `tests/test_free_chat_runtime.py`의 skip 해제**: `completed_park_sera_playthrough` 뒤 통화 1턴을 보내고 `store._repository`(in-memory)의 `pending_assessment_count(run_id) == 0`, `_route` 미호출(`ScriptedPipeline`은 router와 무관하므로 "사귀자, 우리 진짜 사귀는 거지?" 같은 고백 문장을 보내도 `dto["route"] == "NORMAL_CHAT"`이고 settlement None)을 확인.

- [ ] **Step 10: 통과 확인** — `uv run pytest tests/test_free_chat_journey.py tests/test_free_chat_runtime.py tests/test_poc_journey.py tests/test_poc_carryover_lineage.py tests/test_cross_chapter_carryover.py tests/test_chat_generation_worker.py -q` → PASS(끊기 2개는 skip). 이어 `uv run ruff check . && uv run pytest -q`.

- [ ] **Step 11: 커밋** — `feat(journey): 통화 세션을 COMPLETED playthrough에 새 run으로 열고 배경과 계보를 pin한다`.

---

### Task 10: `POST /v1/runs/{id}/end` + finalize 가드 + 문서

**Files:**
- Create: `src/relationship_quest_chat/application/chapter_end.py`
- Modify: `src/relationship_quest_chat/application/chapter_close.py:86-135`, `application/collaborators.py`(필요 시 등록), `adapters/http/service.py`, `adapters/http/app.py:1044-1070`, `application/journey.py`(자동 닫기를 `ChapterEnd`로)
- Modify: `docs/deployment/chat-svc-internal-api.md`, `docs/deployment/platform-api-chat-contract.md`
- Test: `tests/test_free_chat_end.py` (신규); `tests/test_free_chat_journey.py` skip 해제; `tests/test_chat_svc_contract_docs.py`(문서 계약 테스트가 라우트 목록을 검사하면 갱신)

**Interfaces:**
- Produces: `ChapterEnd.end(run_id, *, user_id, client_action_id) -> dict` (run DTO); HTTP `POST /v1/runs/{run_id}/end` body `EndRunBody{clientActionId: str}` → 200 run DTO; gate 있는 run이면 400 `BAD_REQUEST`("this run requires /finalize"); 통화 run에 `/finalize` → 400 `BAD_REQUEST`("this run has no settlement; use /end").

- [ ] **Step 1: 실패하는 테스트**

```python
# tests/test_free_chat_end.py
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.application.errors import BadRequest
from tests.free_chat_contracts import PARK_SERA_CH3_UID, PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_journey import completed_park_sera_playthrough, free_chat_store
from tests.test_poc_live_generation import ScriptedPipeline, StubDialogue

U = "oauth-user"


def test_finalize_is_refused_on_a_free_chat_run() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    run = store.resume_or_create_session(PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID, user_id=U, idempotency_key="c")
    with pytest.raises(BadRequest, match="no settlement"):
        store.finalize(run["runId"], user_id=U, client_action_id="f")


def test_end_is_refused_on_a_gated_run() -> None:
    store = free_chat_store()
    run = store.resume_or_create_session(PARK_SERA_CHARACTER_UID, PARK_SERA_CH3_UID, user_id=U, idempotency_key="c") if False else None
    # ch3는 ch1·ch2 PASS가 필요하므로 ch1로 검증한다
    from tests.free_chat_contracts import PARK_SERA_CH1_UID
    run = store.resume_or_create_session(PARK_SERA_CHARACTER_UID, PARK_SERA_CH1_UID, user_id=U, idempotency_key="c1")
    with pytest.raises(BadRequest, match="requires /finalize"):
        store.end(run["runId"], user_id=U, client_action_id="h")


def test_http_end_route_returns_the_completed_run() -> None:
    """`tests/test_poc_api_service.py`의 앱 조립 방식(`build_app`/의존성 주입)을 그대로 따른다."""
    ...  # POST /v1/runs/{id}/end {"clientActionId": "h1"} → 200, body["chapter"]["status"] == "COMPLETED"
    ...  # 같은 요청 재전송 → 200 동일; body 없이 → 422
```

- [ ] **Step 2: 실패 확인** — FAIL (`end` 없음).

- [ ] **Step 3: `chapter_end.py`**

```python
class ChapterEnd:
    """Hang up a free chat: close the run with nothing to settle."""

    def __init__(self, handle: RunHandle, query: RunQuery) -> None:
        self._handle = handle
        self._query = query

    def end(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID, client_action_id: str) -> dict[str, Any]:
        if not client_action_id.strip():
            raise RuntimeUseCaseError("clientActionId must not be empty")
        rec = self._handle.require(run_id, user_id=user_id)
        if rec.snapshot.contract.gate_table is not None:
            raise BadRequest("this run requires /finalize")
        if rec.snapshot.status is ChapterStatus.COMPLETED:
            return self._query._dto(rec, character_dialogue=None, route="END_REPLAY", reaction=None)
        job = self._handle._repository.generation_job_for_run(run_id)
        if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        before = rec.snapshot
        after = self._handle._runtime.end_without_settlement(before)
        rec.state_version = self._handle._repository.record_completion(
            rec.run_id, expected_state_version=rec.state_version, before=before, after=after,
        )
        rec.snapshot = after
        rec.pass_archive = lineage_archive_of(after, rec.quest_session_id, chapter_uid=rec.chapter_uid)
        emit_operational_event(LOGGER, "chapter.ended", runId=run_id, turnCount=len(after.dialogue_turns))
        return self._query._dto(rec, character_dialogue=None, route="END", reaction=None)
```

`_ACTIVE_GENERATION_STATUSES`는 `chapter_close.py`에서 import 위치를 확인해 같은 것을 쓴다. Task 9의 `_auto_close`를 `ChapterEnd.end`로 치환한다(`JourneyService(handle, query, end)`; `collaborators.py`/`service.py` 조립에 `ChapterEnd` 추가).

- [ ] **Step 4: finalize 가드** — `chapter_close.finalize`에서 `rec = self._handle.require(...)` 직후 `if rec.snapshot.contract.gate_table is None: raise BadRequest("this run has no settlement; use /end")`.

- [ ] **Step 5: HTTP** — `class EndRunBody(BaseModel): clientActionId: str = Field(min_length=1, max_length=128)`;

```python
@app.post("/v1/runs/{run_id}/end", tags=["Dialogue"], summary="자유 통화 종료",
          description="정산 없이 run을 COMPLETED로 닫는다. FREE_CHAT 챕터 전용이며 멱등이다. 정산이 있는 챕터는 /finalize를 쓴다.")
def end_run(run_id: str, body: EndRunBody, x_user_id: str | None = Header(default=None)) -> dict[str, Any]:
    return _store.end(run_id, user_id=_resolve_user(x_user_id), client_action_id=body.clientActionId)
```
`RunStore.end(...)` → `self._end.end(...)`.

- [ ] **Step 6: 문서** — `docs/deployment/chat-svc-internal-api.md`에 (a) 세션 body `background`(FREE_CHAT 전용, 카탈로그 `backgrounds` 중 하나, 생략 시 기본 배경), (b) `POST /v1/runs/{id}/end`, (c) 통화 run의 `/finalize` 400, (d) 카탈로그 챕터 항목 `mode`/`backgrounds`/`turnLimit: null`, (e) "접속마다 새 run, ACTIVE 통화는 자동 닫힘" 절을 추가. `platform-api-chat-contract.md` 요약에 호출 순서 `session(background) → opening → messages… → end`를 한 줄 추가. `tests/test_chat_svc_contract_docs.py`가 라우트·문서 동기화를 검사하면 통과하도록 맞춘다. HTML 사본은 md가 정본이므로 갱신하지 않아도 되지만 있으면 같은 절을 추가.

- [ ] **Step 7: 통과 확인** — `tests/test_free_chat_journey.py`의 skip 두 개 해제 후 `uv run ruff check . && uv run pytest -q` 전체 PASS.

- [ ] **Step 8: 커밋** — `feat(api): 자유 통화 종료 엔드포인트 /end를 추가하고 finalize를 막는다`.

---

### Task 11: 문서 정리 + provider dry-run

**Files:**
- Modify: `CLAUDE.md`(§1 제품 결정에 통화 항목 1개, §5에 `chapter_end.py`·`background_assets` 한 줄, §9 함정에 "FREE_CHAT은 gate 부재로 표현, mode 분기 금지"), `README.md`(챕터 4 문장 1개), `docs/superpowers/specs/2026-09-03-park-sera-free-video-call-design.md`(§0 편차 반영은 plan 작성 시 이미 커밋)
- Create: `docs/evaluations/park-sera-video-call-dry-run-<date>.md`

- [ ] **Step 1: 문서 갱신** 후 `uv run pytest tests/test_chat_svc_contract_docs.py tests/test_backend_ci_contract.py -q`.

- [ ] **Step 2: dry-run 준비** — `.env`의 provider key 확인, call budget: 배경 3개 × (오프닝 1 + 사용자 턴 4) = 15회 dialogue 호출, assessor 0회. 실행 경로는 `tests/support/free_chat_journey.py`와 같은 순서를 실제 `RunStore`(in-memory repo + 실제 `RoleClientFactory`)로 밟는 스크립트 `scripts/free_chat_dry_run.py`(신규, 인자 `--background CLUB|HOTEL_CAFE|HOTEL_LOUNGE --turns 4`, 기본 `--dry-run`은 컴파일된 프롬프트만 출력하고 provider를 부르지 않는다). ch1~3 PASS는 스크립트가 fake assessment로 세팅한다(실 provider는 통화 dialogue만).

- [ ] **Step 3: 실행** — `uv run python scripts/free_chat_dry_run.py --background CLUB --turns 4` (dry-run으로 프롬프트 검토) → `--live`로 3배경 각 1회. 전사를 `docs/evaluations/park-sera-video-call-dry-run-<date>.md`에 붙이고 사람이 읽는다: 연인 말투(반말, 존칭 없음), 장소가 바뀌는지, 먼저 약속 제안이 나오는지, 신체·성적 맥락 없음, 끊겠다는 말에 붙잡지 않음. 문제가 있으면 profile/contract 문구를 **새 revision**(`park-sera-video-call-r2`, 번들 r2 + definition v2 + quest v16)으로 고친다.

- [ ] **Step 4: 커밋** — `docs(free-chat): 통화 dry-run 기록과 handoff를 갱신한다`.

---

## Self-review

- Spec coverage: §2.1 구조(T3/T9), §2.2 프롬프트 재활용(T2/T5), §2.3 배경(T3/T4/T7/T9), §2.4 누적(T8/T9), §2.5 `end`(T10), §2.6 새 세션·자동 닫기(T9), §2.7 값 부재(T1/T2/T6), §2.8 dry-run(T11), §3 콘텐츠(T3), §4 도메인(T1/T2), §4.3 Aggregate·마이그레이션(T4), §5.1~5.5(T7/T8/T9/T10, 카탈로그 T4), §6 API(T9/T10), §7 오류(T9/T10 테스트), §8 테스트(각 태스크 + PG는 T4/T7). §3.5 frame v13과 `background=` 줄은 §0-1로 대체(spec에 반영).
- Placeholder scan: 테스트 본문 중 `...`로 둔 것은 T7의 PG/정렬 테스트 2개, T10의 HTTP 테스트 1개 — 각각 참조할 기존 테스트 파일을 명시했다. 구현 코드의 `...`는 "기존 코드 그대로"를 뜻하며 그 위치를 줄 번호로 적었다.
- Type consistency: `lineage_archive_of(snapshot, quest_session_id, *, chapter_uid)`(T8)를 T9·T10이 같은 시그니처로 쓴다. `assets_for(background)`(T3)를 T4 테스트와 T9가 쓴다. `pipeline_for(..., background=)`/`make(..., background=)`(T9)를 worker도 같은 이름으로 쓴다. `ChapterMode`는 `contract.py` 정의·`definitions.py` re-export로 T1·T3·T5가 동일 import.
