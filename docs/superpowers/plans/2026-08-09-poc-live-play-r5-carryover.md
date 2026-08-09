# POC 실배선(r5 라이브 플레이 + 계보형 carryover) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** POC를 실제 provider(gemini-3.6-flash)로 3챕터 라이브 플레이 가능하게 만들고, 챕터 시작 시 성공 세션(계보)을 선택해 r5 프롬프트에 기억을 주입할 수 있게 한다.

**Architecture:** 기존 `PocRunStore`(실물 runtime·라우팅·정산 + 합성 대사/assessment)의 합성 계층을 `SplitModelPipeline` 실호출로 교체한다. persona는 r5 고정, run별 pipeline 생성(prior archive에 의존), 프롬프트는 로컬 컴파일, provider 클라이언트 3종은 공유. 계보(lineage)는 `quest_session_id` 단위로 RunRecord에 in-memory 보관한다.

**Tech Stack:** Python 3.12 / FastAPI / pytest, React+Vite(apps/poc-web), gemini-3.6-flash(OpenAI-compatible adapter)

**Spec(정본):** `docs/superpowers/specs/2026-08-09-poc-live-play-r5-carryover-design.md`

## Global Constraints

- 작업 위치: `/Users/johnhuh619/.codex/worktrees/persona-r5-carryover`, **새 브랜치 `feat/poc-live-play`를 main에서 분기**해 시작한다.
- 테스트는 전부 오프라인: 네트워크·`.env` load·provider 호출 0회. **`GEMINI_API_KEY`를 import 시점에 읽지 않는다** — 지연 로딩만 허용. 기존 network/dotenv 차단 sentinel 테스트가 계속 통과해야 한다.
- `data/` 아래 versioned 자산, evaluation 로더, 레거시 코드 수정 금지. `poc_api`는 런타임에 `relationship_quest_chat.evaluation.*`을 import하지 않는다(테스트는 허용).
- 의존성 변경 금지.
- persona/프롬프트 구성 고정값:
  - persona revision: `han-seoyun-musical-r5`
  - 챕터 profile revision: `FIRST_MEETING_CAFE → han-seoyun-first-meeting-r1`, `FIRST_DATE_MUSICAL → han-seoyun-first-date-r1`, `SOME_DATE_YAJANG → han-seoyun-some-date-r1`
  - model config versions: dialogue `dialogue-gemini-3-6-flash-minimal-v1`, assessor `assessor-gemini-3-6-flash-low-v1`, final `final-dialogue-gemini-3-6-flash-minimal-v1`
  - carryover 정책: 기억 없음 = `NO_CARRYOVER_EVALUATION_POLICY`, 기억 있음 = 기본 정책(`successful-chapter-transcript-v1`)
- 테스트 실행: 대상 파일 먼저, 커밋 전에 전체
  `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` (시작 baseline: 691 passed)
  및 `.venv/bin/ruff check .`. front는 `cd apps/poc-web && npm run build`.
- 커밋 메시지는 한국어 템플릿: `<type>(<scope>): <50자 요약>` + `[왜]/[무엇을]/[영향]` 본문 + `Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>` trailer.
- 참조용 정확한 위치(구현 전 반드시 읽기):
  - r5 컨텍스트 조립 정본: `src/relationship_quest_chat/evaluation/cli.py` `_r5_chapter_arm_context` (859행 근처의 `_R5_CHAPTER_PROFILE_REVISIONS` 포함)
  - pipeline 시그니처: `src/relationship_quest_chat/application/split_generation.py:165-420`
  - runtime API: `src/relationship_quest_chat/application/split_runtime.py:141-435`
  - beat 해석 패턴: `src/relationship_quest_chat/evaluation/first_date_chapter_live.py:126-139`
  - final `response_context` 원본: `src/relationship_quest_chat/evaluation/split_chapter_live.py:1065` `_response_context`
  - stub author client 패턴: `tests/test_split_chapter_live.py`의 기존 fake 클라이언트
  - 세 출력 스키마 JSON 형태: `src/relationship_quest_chat/domain/split_contracts.py`

---

### Task 1: 챕터 카탈로그 — Ch3 포함 시작 상태 정본

**Files:**
- Create: `src/relationship_quest_chat/poc_api/chapters.py`
- Test: `tests/test_poc_chapter_catalog.py`

**Interfaces:**
- Consumes: `first_meeting_contract`/`first_date_contract`/`some_date_contract` (`domain/chapter/contract.py`), `RelationshipState`/`Stage` (`domain/relationship/models.py`)
- Produces: `PocChapterSpec(chapter_id, contract_factory, initial_state, title, goal_summary)` frozen dataclass, `CHAPTERS: dict[str, PocChapterSpec]`, `chapter_spec(chapter_id: str) -> PocChapterSpec`(unknown이면 `ValueError`)

- [ ] **Step 1: 실패하는 테스트 작성**

```python
# tests/test_poc_chapter_catalog.py
import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.poc_api.chapters import CHAPTERS, chapter_spec

REPO = Path(__file__).resolve().parents[1]


def _pinned_initial(dataset_dir: str) -> dict:
    line = (REPO / "data" / "evaluation" / dataset_dir / "scenarios.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()[0]
    return json.loads(line)["initialRelationshipState"]


def test_catalog_has_three_chapters_with_contracts():
    assert set(CHAPTERS) == {
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    }
    for chapter_id, spec in CHAPTERS.items():
        assert spec.contract_factory().chapter_id == chapter_id


def test_ch2_initial_state_matches_pinned_golden():
    pinned = _pinned_initial("core-first-date-golden-v0.2.0")
    state = chapter_spec("FIRST_DATE_MUSICAL").initial_state
    assert state.stage is Stage.ACQUAINTANCE
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"], pinned["trust"], pinned["comfort"], pinned["attraction"]
    )


def test_ch3_initial_state_matches_pinned_golden():
    pinned = _pinned_initial("core-some-date-golden-v0.2.0")
    state = chapter_spec("SOME_DATE_YAJANG").initial_state
    assert state.stage is Stage.FLIRTING
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"], pinned["trust"], pinned["comfort"], pinned["attraction"]
    )


def test_unknown_chapter_rejected():
    with pytest.raises(ValueError):
        chapter_spec("UNKNOWN")
```

- [ ] **Step 2: 실패 확인** — Run: `.venv/bin/python -m pytest tests/test_poc_chapter_catalog.py -q` / Expected: import error (`chapters` 모듈 없음)

- [ ] **Step 3: 구현**

```python
# src/relationship_quest_chat/poc_api/chapters.py
"""POC chapter catalog — contract, canonical start state, display meta per chapter."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage


@dataclass(frozen=True, slots=True)
class PocChapterSpec:
    chapter_id: str
    contract_factory: Callable[[], ChapterContract]
    initial_state: RelationshipState
    title: str
    goal_summary: str


# 시작 상태 수치는 현행 Golden pin(ch2 v0.2.0 / ch3 v0.2.0)의 시나리오 정본과
# 일치해야 하며 tests/test_poc_chapter_catalog.py가 이를 고정한다.
CHAPTERS: dict[str, PocChapterSpec] = {
    "FIRST_MEETING_CAFE": PocChapterSpec(
        chapter_id="FIRST_MEETING_CAFE",
        contract_factory=first_meeting_contract,
        initial_state=RelationshipState(),
        title="카페 첫 만남",
        goal_summary="사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    ),
    "FIRST_DATE_MUSICAL": PocChapterSpec(
        chapter_id="FIRST_DATE_MUSICAL",
        contract_factory=first_date_contract,
        initial_state=RelationshipState(
            stage=Stage.ACQUAINTANCE, familiarity=35, trust=30, comfort=35, attraction=30
        ),
        title="뮤지컬 첫 데이트",
        goal_summary="상호 호감을 확인하고 썸 단계로 진입한다",
    ),
    "SOME_DATE_YAJANG": PocChapterSpec(
        chapter_id="SOME_DATE_YAJANG",
        contract_factory=some_date_contract,
        initial_state=RelationshipState(
            stage=Stage.FLIRTING, familiarity=55, trust=50, comfort=55, attraction=50
        ),
        title="야장 술자리",
        goal_summary="고백으로 연인 관계를 확정한다",
    ),
}


def chapter_spec(chapter_id: str) -> PocChapterSpec:
    try:
        return CHAPTERS[chapter_id]
    except KeyError as exc:
        raise ValueError(f"unknown chapterId: {chapter_id}") from exc
```

`RelationshipState()` 기본값이 STRANGER 시작 정본인지 `domain/relationship/models.py`에서 확인하고, ch2/ch3 수치가 pinned Golden과 다르면 **Golden 값을 따른다**(테스트가 알려준다).

- [ ] **Step 4: 통과 확인** — Run: `.venv/bin/python -m pytest tests/test_poc_chapter_catalog.py -q` / Expected: PASS
- [ ] **Step 5: 커밋** — `git add src/relationship_quest_chat/poc_api/chapters.py tests/test_poc_chapter_catalog.py && git commit` (type `feat(poc)`)

---

### Task 2: 생성 조립 계층 — `poc_api/generation.py`

**Files:**
- Create: `src/relationship_quest_chat/poc_api/generation.py`
- Test: `tests/test_poc_generation.py`

**Interfaces:**
- Consumes: `chapter_spec` (Task 1), `SplitModelPipeline`/`R5SplitGenerationContext` (`application/split_generation.py`), `LocalPersonaRegistry` (`domain/prompting/registry.py:91`), `LocalRelationshipProfileRegistry` (`domain/prompting/relationship_profiles.py:114`), `LocalModelConfigRegistry` (`domain/model_config.py:33`), `build_author_client` (`adapters/llm/factory.py`), `load_chapter_assets` (`domain/chapter/template_assets.py`), `NO_CARRYOVER_EVALUATION_POLICY` (`domain/prompting/modular_frames.py` — 정확한 export 위치는 `evaluation/cli.py`의 import 문에서 확인)
- Produces:
  - `PocRoleClients(dialogue, assessor, final)` frozen dataclass (`StructuredAuthorClient` 3종)
  - `build_role_clients(api_key: str) -> PocRoleClients` — `LocalModelConfigRegistry`로 3개 config resolve 후 `build_author_client(config=..., api_key=..., langfuse_tracing=False)`
  - `default_role_clients() -> PocRoleClients` — **호출 시점에** `dotenv.load_dotenv()` + `os.environ["GEMINI_API_KEY"]`(없으면 `RuntimeError`에 안내 메시지)
  - `PocPipelineFactory(clients)` — persona r5·챕터 profile·contract·assets를 생성자에서 로드/캐시. 메서드:
    - `persona` property → `PersonaSpecV5`
    - `make(chapter_id: str, prior_archives: tuple[ChapterDialogueArchive, ...]) -> SplitModelPipeline` — `carryover_policy`는 `prior_archives`가 비면 `NO_CARRYOVER_EVALUATION_POLICY`, 아니면 기본 정책. contract/assets는 `chapter_spec(chapter_id).contract_factory()` / `load_chapter_assets(chapter_id)`

- [ ] **Step 1: 실패하는 테스트 작성** — 테스트 파일에 공용 헬퍼 두 개를 만든다(뒤 Task들이 재사용):

```python
# tests/test_poc_generation.py
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.relationship.models import Stage
# ChatMessage/ChatRole import 경로는 transcript.py 상단의 import를 그대로 따른다


class NeverCalledClient:
    """제작 단계 테스트에서 provider가 절대 호출되지 않음을 고정한다."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline construction")


def make_pass_archive(chapter_id: str, resulting_stage: Stage, quest_session_id: str = "quest_test") -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=f"run_{chapter_id.lower()}",
        chapter_id=chapter_id,
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(role=ChatRole.USER, content="안녕하세요"),
            ChatMessage(role=ChatRole.ASSISTANT, content="안녕하세요, 반가워요"),
        ),
    )
```

테스트 케이스:
1. `test_factory_builds_pipeline_for_each_chapter` — `PocPipelineFactory(clients)`(NeverCalledClient 3개)로 3챕터 `make(chapter_id, ())` 성공, 반환형 `SplitModelPipeline`, `pipeline.contract.chapter_id == chapter_id`
2. `test_memoryless_pipeline_forbids_archives` — `make("FIRST_DATE_MUSICAL", ())` 뒤 그 pipeline의 `r5_context.carryover_policy == NO_CARRYOVER_EVALUATION_POLICY`; archive를 넣은 `R5SplitGenerationContext(..., carryover_policy=NO_CARRYOVER_EVALUATION_POLICY)` 직접 생성은 `ValueError`
3. `test_carryover_pipeline_accepts_matching_chain` — ch2에 `(make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),)`, ch3에 ch1(ACQUAINTANCE)+ch2(FLIRTING) 체인으로 `make` 성공, 정책이 기본 정책
4. `test_carryover_pipeline_rejects_wrong_chain` — ch3에 ch1 archive 하나만 → `ValueError`
5. `test_profile_revision_map_matches_evaluation_arm` — `poc_api.generation.R5_CHAPTER_PROFILE_REVISIONS == evaluation.cli._R5_CHAPTER_PROFILE_REVISIONS` (테스트에서만 evaluation import 허용)
6. `test_default_role_clients_requires_api_key_lazily` — 모듈 import만으로는 env 접근 없음; `monkeypatch.delenv("GEMINI_API_KEY", raising=False)` + dotenv 차단 상태에서 `default_role_clients()` 호출 시 `RuntimeError`

- [ ] **Step 2: 실패 확인** — Run: `.venv/bin/python -m pytest tests/test_poc_generation.py -q` / Expected: import error
- [ ] **Step 3: 구현** — Interfaces 블록 그대로. `R5_CHAPTER_PROFILE_REVISIONS`와 model config version dict는 Global Constraints의 고정값을 모듈 상수로 둔다. `make()` 내부는 `SplitModelPipeline(dialogue_client=..., assessor_client=..., final_dialogue_client=..., contract=..., assets=..., r5_context=R5SplitGenerationContext(persona=self._persona, relationship_profile=self._profiles[chapter_id], prior_chapter_transcripts=prior_archives, carryover_policy=...))` 한 개 식이다. 검증 로직을 직접 쓰지 마라 — 잘못된 체인 거부는 `resolve_character_context`가 pipeline 생성자 안에서 이미 수행한다.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS
- [ ] **Step 5: 커밋** — `feat(poc): r5 생성 조립 계층` 형식

---

### Task 3: 계보 모델 — RunRecord 확장, PASS archive, carryover 자격

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py`
- Test: `tests/test_poc_carryover_lineage.py`

**Interfaces:**
- Consumes: `build_successful_chapter_archive`, `required_predecessor_chapter_ids` (`domain/chapter/transcript.py:102,113`), Task 1의 `chapter_spec`
- Produces (Task 4·5가 의존):
  - `RunRecord` 필드 추가: `quest_session_id: str`, `prior_archives: tuple[ChapterDialogueArchive, ...] = ()`, `pass_archive: ChapterDialogueArchive | None = None`, `carryover_from_run_id: str | None = None`
  - `PocRunStore.create(..., carryover_from_run_id: str | None = None)`
  - `PocRunStore.carryover_options(chapter_id: str) -> dict` — `{"chapterId", "options": [{"runId", "questSessionId", "chapterId", "resultingStage", "turnCount", "eligible": true}...], "ineligible": [{"runId", "reason"}...]}`
  - 내부 `_resolve_carryover(chapter_id, from_run_id) -> tuple[str, tuple[ChapterDialogueArchive, ...]]`

이 Task는 아직 합성 대사/assessment 경로 위에서 동작한다(실배선은 Task 4). 기존 합성 흐름으로 ch1 PASS를 만들 수 있으므로 그대로 테스트에 쓴다. `create`의 챕터 분기(hardcode)는 이 Task에서 `chapter_spec` 사용으로 교체하고 Ch3 차단(`chapter not wired`)을 제거한다 — Ch3 합성 PASS는 불가능해도 create/일반 턴은 동작한다.

- [ ] **Step 1: 실패하는 테스트 작성** — 케이스:
1. `test_fresh_run_opens_new_quest_session` — ch1 create 두 번 → 서로 다른 `quest_session_id`(DTO `debug.questSessionId`로 노출)
2. `test_ch1_pass_records_archive` — 합성 흐름으로 ch1 PASS 완주(기존 `tests/test_poc_api_service.py`의 PASS 유도 시퀀스를 재사용) → 내부 record의 `pass_archive`가 `chapter_id=FIRST_MEETING_CAFE`, `resulting_stage=ACQUAINTANCE`, messages에 최종 proposal/final 대사 포함
3. `test_ch2_create_with_carryover_inherits_lineage` — 2의 PASS run id로 ch2 create → 새 record의 `quest_session_id`가 동일, `prior_archives == (ch1_archive,)`, DTO `debug.carryover == {"fromRunId":..., "priorChapterIds": ["FIRST_MEETING_CAFE"]}`
4. `test_carryover_rejects_non_pass_run` — 진행 중 ch1 run id로 ch2 create → `ValueError`
5. `test_carryover_rejects_wrong_predecessor` — ch1 PASS run id로 **ch3** create → `ValueError`(체인이 (ch1)이라 ch3 요구 (ch1,ch2) 미충족)
6. `test_carryover_rejects_for_ch1` — ch1 create에 carryover 지정 → `ValueError`
7. `test_carryover_options_lists_eligible_and_reasons` — ch1 PASS 하나·진행 중 ch1 하나가 있는 store에서 `carryover_options("FIRST_DATE_MUSICAL")` → PASS run만 eligible, 진행 중 run은 ineligible(사유 문자열); `carryover_options("SOME_DATE_YAJANG")`에서 기억 없이 PASS한 ch2 run은 ineligible(`"체인 불완전"` 계열 사유) — 이 케이스는 record를 직접 조립해 store에 주입해도 된다(내부 dict 접근 허용)
- [ ] **Step 2: 실패 확인** — Run: `.venv/bin/python -m pytest tests/test_poc_carryover_lineage.py -q`
- [ ] **Step 3: 구현** — `_resolve_carryover` 골격:

```python
def _resolve_carryover(
    self, chapter_id: str, from_run_id: str
) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
    required = required_predecessor_chapter_ids(chapter_id)
    if not required:
        raise ValueError("this chapter does not accept carryover")
    rec = self._runs.get(from_run_id)
    if rec is None:
        raise ValueError("carryover run not found")
    if rec.pass_archive is None:
        raise ValueError("carryover run is not a PASS run")
    chain = (*rec.prior_archives, rec.pass_archive)
    if tuple(a.chapter_id for a in chain) != required:
        raise ValueError(
            "carryover chain does not satisfy required predecessors: "
            f"expected={required}, actual={tuple(a.chapter_id for a in chain)}"
        )
    return rec.quest_session_id, chain
```

PASS archive 생성은 `_handle_final`에서 `complete` 직후 `snap.settlement.outcome`이 PASS일 때 `build_successful_chapter_archive(snap, rec.quest_session_id)` 한 줄. `carryover_options`는 store 순회로 위 검증을 재사용해 eligible/ineligible을 나눈다(검증 로직 중복 금지 — `_resolve_carryover`를 try/except로 호출).
- [ ] **Step 4: 통과 확인** — 신규 + 기존 `tests/test_poc_api_service.py` 모두 PASS
- [ ] **Step 5: 커밋**

---

### Task 4: 일반 턴 실배선 — 실제 dialogue/assessment + 실패 처리

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py`
- Test: `tests/test_poc_live_generation.py`, Modify: `tests/test_poc_api_service.py`(합성 전제 테스트를 stub-pipeline 주입으로 전환)

**Interfaces:**
- Consumes: Task 2 `PocPipelineFactory`, `DialoguePromptInput`/`AssessmentPromptInput` (`domain/prompting/split.py:112,132`), `SplitOutputInvalidAfterRepair` (`application/split_generation.py:99`)
- Produces (Task 5가 의존):
  - `PocRunStore.__init__(self, *, pipeline_factory: PocPipelineFactory | None = None)` — None이면 기존 합성 경로가 아니라 **명시적 RuntimeError**(합성 경로는 이 Task에서 삭제된다). 테스트/앱 모두 factory를 주입한다.
  - `RunRecord` 필드 추가: `pipeline: SplitModelPipeline`, `pending_assessment: PendingAssessment | None = None` (`PendingAssessment(turn_no, user_message, character_dialogue)` frozen dataclass)
  - `class PocGenerationFailure(RuntimeError)`: `stage: str`("DIALOGUE"|"ASSESSMENT"|"FINAL_DIALOGUE"), `turn_unchanged: bool`

동작 계약:
1. `create`가 run별 pipeline을 `pipeline_factory.make(chapter_id, prior_archives)`로 만들어 record에 보관한다.
2. 일반 턴: history는 `snap.dialogue_turns`를 `(user, assistant)` 순 `ChatMessage` 튜플로 변환(변환 코드는 `evaluation/split_chapter_live.py`의 턴 루프가 하는 방식을 그대로 따른다 — 구현 전 640-700행을 읽어라). `pipeline.generate_dialogue(persona=factory.persona, prompt_input=DialoguePromptInput(chapter_id=..., scene_key=snap.contract.scene_key, meeting_context=..., history=..., current_user_message=..., prior_chapter_transcripts=rec.prior_archives))` → `runtime.commit_dialogue` → `pipeline.assess_turn(...)`(AssessmentPromptInput, `character_dialogue=` 생성 대사) → `runtime.submit_assessment`.
3. `meeting_context`: ch1 create의 문자열을 `MeetingContext` 값으로 매핑한다. `MeetingContext` 타입 정의는 `domain/prompting/split.py` 상단 import를 따라가 확인하고, API 문자열은 그 enum의 value/name과 1:1로 받는다. 미지정이면 기존 합성 시절 기본값에 해당하는 값(우연한 초면)을 쓴다. ch2/ch3는 `None`.
4. **dialogue 단계 실패**(`SplitOutputInvalidAfterRepair`): 아무것도 커밋하지 않고 `PocGenerationFailure(stage="DIALOGUE", turn_unchanged=True)`.
5. **assessment 단계 실패**: 대사는 이미 커밋됨. `rec.pending_assessment`에 기록하고 `PocGenerationFailure(stage="ASSESSMENT", turn_unchanged=False)`. 다음 `send_message` 진입 시(그리고 Task 5의 final 진입 시) pending이 있으면 **먼저 재시도**하고, 성공하면 지우고 계속, 실패하면 다시 같은 실패를 던진다.
6. 합성 `_stub_dialogue`/`_synthetic_assessment`/`_STUB_REPLIES`는 삭제한다.

- [ ] **Step 1: 실패하는 테스트 작성** — stub pipeline은 `PocPipelineFactory`를 흉내 내는 테스트 더블(`make()`가 스크립트된 `generate_dialogue`/`assess_turn`/`generate_final_dialogue`를 가진 객체 반환)로 주입한다. 실제 `SplitModelPipeline` + 스크립트된 author client 조합은 Task 7 수용 테스트에서 쓴다. 케이스:
1. `test_normal_turn_commits_generated_dialogue` — 스크립트 대사가 DTO `characterDialogue`와 messages에 실림, assessment가 project되어 axes 변화 반영
2. `test_dialogue_failure_leaves_state_unchanged` — `generate_dialogue`가 `SplitOutputInvalidAfterRepair` → `PocGenerationFailure`(stage DIALOGUE, turn_unchanged True), `snap.dialogue_turns` 길이 불변, 같은 메시지 재전송 성공
3. `test_assessment_failure_then_retry_on_next_send` — 1턴에서 assess 실패 → stage ASSESSMENT; 2번째 send에서 스크립트가 성공으로 바뀌면 pending부터 재시도되어 `assessedThroughTurn`이 따라잡음
4. `test_prior_archives_flow_into_prompt_input` — carryover ch2 run에서 stub `generate_dialogue`가 받은 `prompt_input.prior_chapter_transcripts`가 record의 archive 튜플과 동일(`is` 비교)
- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 구현** (위 동작 계약 1-6)
- [ ] **Step 4: 통과 확인** — 신규 + 수정된 기존 POC 테스트 전체
- [ ] **Step 5: 커밋**

---

### Task 5: 종결 실배선 — Ch2 beat + final dialogue + app.py

**Files:**
- Modify: `src/relationship_quest_chat/poc_api/service.py`, `src/relationship_quest_chat/poc_api/app.py`
- Test: `tests/test_poc_live_generation.py`(추가), `tests/test_poc_api_app.py`(신규 또는 기존 app 테스트 확장)

**Interfaces:**
- Consumes: `runtime.resolve_beat` (`split_runtime.py:230`), beat 패턴 (`first_date_chapter_live.py:126-139`), `FinalDialoguePromptInput` (`split.py:153`), `_response_context` 원본 (`split_chapter_live.py:1065`)
- Produces:
  - service: beat 분기·final 실배선·`_final_line` 삭제, `_response_context` 사본 `_poc_response_context(settlement)`(원본과 문자 그대로 동일 — parity 테스트로 고정)
  - app: `CreateRunBody.carryoverFromRunId: str | None = None`, `GET /v1/carryover-options?chapterId=`, `PocGenerationFailure → 502 {"error": {"code": "GENERATION_FAILED", "stage": ..., "retryable": true, "turnUnchanged": ...}}`
  - app 조립: `_store = PocRunStore(pipeline_factory=None)` 금지 — module 전역은 `_build_default_store()`가 지연 factory(`PocPipelineFactory(default_role_clients())`를 **첫 create 시점**에 구성)로 만든다. import 시 env 접근 0. 테스트는 `app._store`를 stub store로 교체한다.

동작 계약:
1. **beat**: `snap.contract.beats`가 비어 있지 않고 다음 캐릭터 응답 번호가 `beat.trigger_response_no`와 같으면, dialogue 생성 **직전에** `runtime.resolve_beat(snap, beat_id=beat.beat_id)` → 반환 resolution의 `variant`/`todays_activity`를 `generate_dialogue(beat_variant=..., todays_activity=...)`로 전달. POC는 동기 assessment라 T4가 이미 project된 상태가 정상이지만, `pending_assessment`가 있으면 beat resolve 전에 Task 4의 재시도를 먼저 수행한다(assessment barrier 유지).
2. **final**: `begin_final_proposal` → pending 재시도 → `settle` → `required_character_act`가 있으면 `FinalDialoguePromptInput(chapter_id, scene_key, meeting_context, history, user_proposal=message, outcome=settlement.outcome, required_character_act=..., response_context=_poc_response_context(settlement), prior_chapter_transcripts=rec.prior_archives)`로 `generate_final_dialogue` → `runtime.complete`. 실패는 `PocGenerationFailure(stage="FINAL_DIALOGUE", turn_unchanged=False)` — proposal은 이미 수리됐으므로 재호출 시 final만 재시도하는 `pending_final: bool` 플래그를 record에 둔다(같은 send_message 재호출로 재시도). act가 없는 HOLD는 기존 replace 경로에서 final 대사 없이 종결한다(합성 `_final_line` 문구 제거).
3. PASS 시 Task 3의 archive 생성이 실제 생성 대사로 동작함을 유지한다.

- [ ] **Step 1: 실패하는 테스트 작성** — 케이스:
1. `test_ch2_beat_turn_passes_variant_to_dialogue` — ch2 run에서 4번째 턴에 OPTION_SELECTED가 project되도록 스크립트한 뒤 5번째 send에서 stub `generate_dialogue`가 `beat_variant="WITH_SELECTION"`(및 todays_activity 후보)을 받는지; 선택이 없으면 `DEFAULT_PICK`
2. `test_final_pass_uses_engine_pinned_act` — 정산 PASS 경로에서 stub `generate_final_dialogue`가 받은 `prompt_input.required_character_act`가 settlement의 act와 동일, DTO settlement/PASS·unlocked 채워짐
3. `test_final_dialogue_failure_is_retryable` — final 생성 실패 → stage FINAL_DIALOGUE; 같은 메시지 재전송 시 proposal 재수리 없이 final만 재시도되어 완결
4. `test_response_context_matches_evaluation_source` — `_poc_response_context`와 `evaluation.split_chapter_live._response_context`(테스트에서만 import)가 대표 settlement 3종(PASS/HOLD/FAIL)에서 동일 문자열
5. app 테스트 — carryover-options 200/유효성 400, GENERATION_FAILED 502 매핑, `import relationship_quest_chat.poc_api.app`이 `GEMINI_API_KEY` 없이 성공
- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — POC 테스트 전체 + `.venv/bin/ruff check .`
- [ ] **Step 5: 커밋**

---

### Task 6: Front — 시작 화면 세션 선택 + 로딩/오류 표시

**Files:**
- Modify: `apps/poc-web/src/pages/ChapterSelectPage.tsx`, `apps/poc-web/src/pages/ChatPage.tsx`, `apps/poc-web/src/api/runs.ts`, `apps/poc-web/src/types/api.ts`, `apps/poc-web/src/api/mock/handlers.ts`

**Interfaces:**
- Consumes: Task 5의 `GET /v1/carryover-options?chapterId=`, `POST /v1/runs`(+`carryoverFromRunId`), 502 `GENERATION_FAILED` 오류 형태
- Produces: 사용자 플로우 — 챕터 선택 화면에서 Ch2/Ch3일 때 세션 선택 UI가 보이고, 선택값이 create에 실린다

구현 전 다섯 파일을 전부 읽고 기존 스타일(타입 선언 방식, fetch 래퍼, mock 스위치)을 따른다. 요구 동작:
1. `types/api.ts`에 `CarryoverOptionsResponse`(Task 5 JSON 형태 그대로)와 `CreateRunBody.carryoverFromRunId?: string` 추가.
2. `api/runs.ts`에 `fetchCarryoverOptions(chapterId: string)` 추가, mock handlers에도 같은 형태의 목 응답 추가(eligible 1개 + ineligible 1개 예시).
3. `ChapterSelectPage`: Ch2/Ch3 카드 선택 시 options를 조회해 라디오 그룹 표시 — 기본 선택 **"기억 없이 시작"**, eligible 항목은 `runId · 결과 stage · 턴 수` 라벨, ineligible 항목은 비활성 + `reason` 텍스트. 시작 버튼이 선택값을 `carryoverFromRunId`로 전달. Ch1은 기존 그대로.
4. `ChatPage`: 전송 중 입력 비활성 + "서윤이 생각 중…" 로딩 표시(기존에 있으면 유지), 502 `GENERATION_FAILED` 수신 시 입력을 지우지 않고 "생성에 실패했어요. 다시 보내주세요." 안내(오류 응답의 `turnUnchanged`가 false여도 동일 안내 — 재전송이 재시도다).

- [ ] **Step 1: 다섯 파일 읽기** — 기존 패턴 파악
- [ ] **Step 2: 타입·API·mock 추가**
- [ ] **Step 3: ChapterSelectPage/ChatPage 구현**
- [ ] **Step 4: 빌드 검증** — Run: `cd apps/poc-web && npm run build` / Expected: 성공(타입 오류 0)
- [ ] **Step 5: 커밋** — `feat(poc-web)` 형식

---

### Task 7: 통합 수용 테스트 — 3챕터 오프라인 완주 + 전체 검증

**Files:**
- Test: `tests/test_poc_live_play_acceptance.py`

**Interfaces:**
- Consumes: Task 1-5 전부. 여기서는 stub-pipeline이 아니라 **실제 `SplitModelPipeline` + 스크립트된 author client**를 쓴다(스크립트 payload는 세 스키마의 실제 JSON 형태 — `tests/test_split_chapter_live.py`의 기존 fake 클라이언트와 `domain/split_contracts.py` 참조).

시나리오(모두 오프라인, 대본은 테스트 파일에 고정):
1. **Ch1 PASS** — 대사 스크립트에 뮤지컬 preference 공개 문장 포함, assessor 스크립트가 그 부분문자열을 evidence로 `PREFERENCE_DISCLOSED/CHARACTER` topic event + 4턴 이상 positive impact(서로 다른 reason 2종 이상) 산출 → explicit 제안 발화(라우터 통과 문구는 `data/evaluation/core-split-chapter-golden-v5.3.1/scenarios.jsonl`의 PASS 시나리오 제안 발화를 그대로 사용) → PASS/`ACCEPT_WITH_CONDITION`
2. **carryover-options** — ch2 options에 1의 run이 eligible로 노출
3. **Ch2 (기억 있음) PASS** — 1의 run 선택 create, T4에 `OPTION_SELECTED` 산출 스크립트, 5번째 응답 `WITH_SELECTION` 확인, affection 공개 후 confirm 발화(문구는 ch2 v0.2.0 PASS 시나리오에서) → PASS/`ACCEPT`/FLIRTING; 이 run의 대사 프롬프트 입력에 ch1 archive가 실려 있었음을 확인
4. **Ch3 (체인) PASS** — 3의 run 선택 create(자동으로 ch1+ch2 체인), vulnerability 공개 + 고백 발화(ch3 v0.2.0 PASS 시나리오 문구) → PASS/`ACCEPT`/DATING, `unlockedChapterId` 확인
5. **부정 경로** — 기억 없이 PASS한 ch2 run이 ch3 options에서 ineligible; ch1에서 preference 공개 없는 대본 + 제안 → FAIL/`DECLINE`
- [ ] **Step 1: 수용 테스트 작성** (RED — 앞 Task가 전부 끝났다면 GREEN일 수 있다; GREEN이면 그 자체가 수용 증거)
- [ ] **Step 2: 전체 검증** — Run: `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q` Expected: 전체 PASS(기존 691 + 신규 전부) / `.venv/bin/ruff check .` clean / `cd apps/poc-web && npm run build` 성공
- [ ] **Step 3: 커밋**

---

## 완료 후 (계획 밖, 사용자와 함께)

- `.env`에 `GEMINI_API_KEY` 준비 후 `uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010` + `cd apps/poc-web && npm run dev`로 실플레이 스모크(일반 턴 ≈ 2콜, final 턴 3콜, repair 시 +1). provider 비용이 발생하므로 사용자가 직접 수행·판단한다.
- 실플레이에서 R1(Ch3 화계)·R2(Ch2 호칭) 회귀가 보이는 것은 알려진 상태다(수정은 별도 사이클).
