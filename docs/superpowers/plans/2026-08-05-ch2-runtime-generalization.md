# ch2 Runtime 일반화 + FIRST_DATE_MUSICAL Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 챕터 계약을 데이터로 일반화하고(ch1 의미 등가), persona를 ByStage 단일 스키마(r4)로 재구조화하며, FIRST_DATE_MUSICAL runtime을 로컬 실행 가능 상태까지 구현한다.

**Architecture:** Phase A(일반화: ChapterContract·정산 인터프리터·라우터 레지스트리·persona ByStage·컴파일러 템플릿화) → Phase B(ch2 자산: 챕터 템플릿·프롬프트 3종) → Phase C(ch2 runtime: topic 이벤트·beat·라우터·정산·loader·SDD). 각 태스크 종료 시 전체 스위트 green. live는 Phase D(범위 밖).

**Tech Stack:** Python 3.12, dataclasses(frozen), pytest, uv, ruff.

**Spec:** `docs/superpowers/specs/2026-08-05-ch2-runtime-generalization-design.md` (binding). PRD Draft v0.18 "챕터 계약 공통 골격"·"챕터 2·3 초기 계약"이 계약 SSOT.

## Global Constraints

- ch1 정산 결정·라우팅·게이트 값은 **의미 등가 유지** — 기존 settlement/runtime/judge/router 테스트는 무수정 green이어야 한다(§A 성공 기준). wire·persona 관련 테스트만 의도된 기대값 갱신 허용.
- 성격 불변 규범: persona ByStage 영역은 성격을 재정의할 수 없다 — 노출 범위·표현 강도·거리만 기술한다.
- r4의 STRANGER/ACQUAINTANCE 내용은 r3의 **의미 보존 재배치**만 허용(새 의미 추가 금지). 신규 저작은 FLIRTING·취약성 정본·호감 수신 reaction에 한정.
- r3 파일·기존 Golden dataset(v5.2.0 이하)·기존 프롬프트 자산은 제자리 수정 금지. 새 버전 파일로만.
- 관계 점수·meaningful count·objective pacing은 여전히 writer/assessor 프롬프트 비입력. 시작 관계 정본은 정성 사실만.
- live provider 호출 금지(stub adapter만). Langfuse mirror 금지(Phase D).
- 각 태스크 종료 시 `uv run pytest -q` 전체 green + `uv run ruff check .` 통과. 커밋 메시지는 `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`로 끝난다.
- 신설 식별자(스펙·PRD와 일치 필수): `TerminalActionType.USER_PROPOSE_ACTIVITY|USER_CONFIRM_MUTUAL_INTEREST|USER_CONFESS`, `TopicEventKind.AFFECTION_DISCLOSED|OPTION_SELECTED`, `Stage.FLIRTING`, beat `SHOW_BEGINS`(variant `WITH_SELECTION|DEFAULT_PICK`), ch2 reason codes = PRD v0.18 ch2 집합, persona `han-seoyun-musical-r4`, 챕터 자산 `first-meeting-cafe-v2`/`first-date-musical-v1`, Golden `core-split-chapter-golden-v5.3.0`, 프롬프트 `first-date-{dialogue-writer|turn-assessor|final-dialogue-writer}-v1`.

---

### Task A1: ChapterContract 모델 + ch1 인스턴스 + 정산 인터프리터

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/contract.py`
- Modify: `src/relationship_quest_chat/domain/chapter/settlement.py`
- Test: `tests/test_chapter_contract.py` (신규), 기존 `tests/test_split_chapter_runtime.py`·`tests/test_chapter_judge.py` 무수정 green

**Interfaces:**
- Consumes: `Stage`(relationship/models), `ObjectiveAct`(objective/models), `TopicEventKind`/`TopicActivity`(topic/models), 기존 `FinalSettlementMetrics`·`FinalSettlementDecision`.
- Produces: `ChapterContract`, `GateTable`, `PhaseGate`, `BeatDefinition`, `TerminalActionType`, `first_meeting_contract()`, `ChapterSettlementJudge.decide(*, contract, state_before_proposal, evidence_ledger, topic_ledger, proposal_present, assessed_through_turn, settlement_cutoff_turn) -> FinalSettlementDecision`. `FinalSettlementJudge`는 ch1 contract를 미리 바인딩한 호환 래퍼로 유지(기존 시그니처 불변).

- [ ] **Step 1: contract.py 작성**

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.domain.topic.models import TopicActivity, TopicEventKind


class TerminalActionType(StrEnum):
    USER_PROPOSE_ACTIVITY = "USER_PROPOSE_ACTIVITY"
    USER_CONFIRM_MUTUAL_INTEREST = "USER_CONFIRM_MUTUAL_INTEREST"
    USER_CONFESS = "USER_CONFESS"


@dataclass(frozen=True, slots=True)
class BeatDefinition:
    beat_id: str
    trigger_response_no: int
    selection_window_last_turn: int


@dataclass(frozen=True, slots=True)
class PhaseGate:
    max_proposal_turn: int
    hold_reason_code: str


@dataclass(frozen=True, slots=True)
class GateTable:
    terminal_blockers: frozenset[str]
    fail_blocker_code: str
    phase_gate: PhaseGate | None
    prerequisite_kind: TopicEventKind
    prerequisite_activity: TopicActivity | None
    fail_prerequisite_code: str
    min_positive_meaningful: int
    min_distinct_reasons: int
    required_reason_code: str | None
    hold_readiness_code: str
    hold_no_proposal_code: str
    pass_codes: tuple[str, ...]
    pass_act: ObjectiveAct


@dataclass(frozen=True, slots=True)
class ChapterContract:
    chapter_id: str
    scene_key: str
    entry_stage: Stage
    turn_limit: int
    starting_relationship_canon: tuple[str, ...]
    dialogue_policy_id: str
    beats: tuple[BeatDefinition, ...]
    terminal_action: TerminalActionType
    gate_table: GateTable
    target_stage: Stage | None
    next_chapter_id: str | None
    completion_events: tuple[str, ...]
    settlement_rule_set_version: str
    metric_catalog_version: str


def first_meeting_contract() -> ChapterContract:
    return ChapterContract(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        entry_stage=Stage.STRANGER,
        turn_limit=15,
        starting_relationship_canon=(),
        dialogue_policy_id="first-meeting-v1",
        beats=(),
        terminal_action=TerminalActionType.USER_PROPOSE_ACTIVITY,
        gate_table=GateTable(
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=None,
            prerequisite_kind=TopicEventKind.PREFERENCE_DISCLOSED,
            prerequisite_activity=TopicActivity.MUSICAL,
            fail_prerequisite_code="FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",
            min_positive_meaningful=4,
            min_distinct_reasons=2,
            required_reason_code=None,
            hold_readiness_code="HOLD_RELATIONSHIP_READINESS_UNMET",
            hold_no_proposal_code="HOLD_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_PROPOSAL",
                "PASS_MUSICAL_PREFERENCE_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ),
            pass_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        target_stage=Stage.ACQUAINTANCE,
        next_chapter_id="FIRST_DATE_MUSICAL",
        completion_events=(
            "USER/PROPOSE:MUSICAL",
            "CHARACTER/ACCEPT_WITH_CONDITION:MUSICAL",
            "NEXT_DATE_CONFIRMED:MUSICAL",
        ),
        settlement_rule_set_version="first-meeting-settlement-rules-v2",
        metric_catalog_version="first-meeting-success-metrics-v5",
    )
```

주의: `starting_relationship_canon`은 ch1에서 빈 튜플이다 — ch1의 시작 관계는 기존 meeting_context 경로가 계속 소유하며(A4에서 통합 렌더), contract에 중복하지 않는다. ch1의 prerequisite/topic 조회 방식은 settlement.py 기존 구현(`MUSICAL_PREFERENCE_DISCLOSED in topic_ledger.topic_keys`)을 인터프리터에서 kind+activity로 일반화한다 — topic_keys의 키 형식을 먼저 읽고(`domain/topic/` 확인) 같은 판정이 나오게 구현한다.

- [ ] **Step 2: 실패 테스트 작성 (`tests/test_chapter_contract.py`)**

```python
from __future__ import annotations

from relationship_quest_chat.domain.chapter.contract import (
    TerminalActionType,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    FinalSettlementJudge,
)


def test_first_meeting_contract_mirrors_legacy_judge_constants() -> None:
    contract = first_meeting_contract()
    judge = FinalSettlementJudge()
    assert contract.gate_table.terminal_blockers == judge.terminal_blockers
    assert (
        contract.gate_table.min_positive_meaningful
        == judge.minimum_positive_meaningful_turns
    )
    assert (
        contract.gate_table.min_distinct_reasons
        == judge.minimum_distinct_positive_reasons
    )
    assert contract.settlement_rule_set_version == FINAL_SETTLEMENT_RULE_SET_VERSION
    assert contract.metric_catalog_version == FINAL_SETTLEMENT_METRIC_CATALOG_VERSION
    assert contract.terminal_action is TerminalActionType.USER_PROPOSE_ACTIVITY
```

- [ ] **Step 3: 실패 확인** — Run: `uv run pytest tests/test_chapter_contract.py -v` / Expected: ImportError(contract 모듈 없음).

- [ ] **Step 4: 정산 인터프리터 전환**

`settlement.py`에 `ChapterSettlementJudge`를 추가한다. `decide()`는 기존 `FinalSettlementJudge.decide`(85~145행 흐름)와 동일 순서를 gate_table로 해석한다:

```text
1. blockers = state.blockers ∩ gate.terminal_blockers → FAIL/DECLINE(proposal 없으면 act None), codes=(fail_blocker_code,)
2. not proposal_present → HOLD/None, codes=(hold_no_proposal_code,)
3. gate.phase_gate and proposal_turn <= max_proposal_turn → HOLD/DEFER, codes=(hold_reason_code,)
   (proposal_turn = settlement_cutoff_turn + 1)
4. prerequisite 미충족(kind+activity로 topic_ledger 조회) → FAIL/DECLINE, codes=(fail_prerequisite_code,)
5. len(positive_records) < min_positive_meaningful OR len(positive_reasons) < min_distinct_reasons
   OR (required_reason_code and required_reason_code not in positive_reasons)
   → HOLD/DEFER, codes=(hold_readiness_code,)
6. 그 외 → PASS/gate.pass_act, codes=pass_codes
```

completion action·target_stage·next_chapter_id·버전 필드는 contract에서 읽는다. metrics 계산(88~112행)은 그대로 재사용하되 terminal_blockers를 contract에서 받는다. `FinalSettlementJudge`는 `first_meeting_contract()`를 바인딩해 `ChapterSettlementJudge`에 위임하는 래퍼로 재작성한다 — 클래스 속성(`terminal_blockers`, `minimum_*`)은 기존 테스트 호환을 위해 contract 값으로 유지한다.

- [ ] **Step 5: 전체 green 확인** — Run: `uv run pytest -q && uv run ruff check .` / Expected: 기존 전체 + 신규 1 테스트 green (ch1 정산 무수정 테스트가 등가성 증명).

- [ ] **Step 6: Commit** — `git add src/relationship_quest_chat/domain/chapter/ tests/test_chapter_contract.py && git commit -m "refactor: introduce ChapterContract and gate-table settlement interpreter"` (+ trailer)

---

### Task A2: 터미널 액션 라우터 레지스트리

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/router_registry.py`
- Test: `tests/test_router_registry.py` (신규), `tests/test_final_proposal_router.py` 무수정 green

**Interfaces:**
- Consumes: `TerminalActionType`(A1), `FinalProposalRouter`·`ProposalRouteDecision`(proposal_router.py).
- Produces: `TerminalActionRouter` Protocol(`route(message: str) -> ProposalRouteDecision`, `version: str`), `ROUTER_REGISTRY: dict[TerminalActionType, TerminalActionRouter]`, `router_for(action: TerminalActionType) -> TerminalActionRouter`(미등록 시 KeyError). C3가 `USER_CONFIRM_MUTUAL_INTEREST`를 등록한다.

- [ ] **Step 1: 실패 테스트**

```python
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for


def test_first_meeting_router_registered() -> None:
    router = router_for(TerminalActionType.USER_PROPOSE_ACTIVITY)
    decision = router.route("다음에 같이 뮤지컬 보러 가실래요?")
    assert decision.route is ProposalRoute.FINAL_PROPOSAL
```

- [ ] **Step 2: 실패 확인** — Run: `uv run pytest tests/test_router_registry.py -v` / Expected: ImportError.
- [ ] **Step 3: 구현** — Protocol + registry dict + `router_for`. `FinalProposalRouter` 인스턴스를 `USER_PROPOSE_ACTIVITY`로 등록. `split_runtime.py`의 라우터 사용처가 있으면 registry 경유로 바꾸되 동작 불변.
- [ ] **Step 4: green** — `uv run pytest -q && uv run ruff check .`
- [ ] **Step 5: Commit** — `refactor: add terminal action router registry` (+ trailer)

---

### Task A3: Persona ByStage 스키마 전환 + r4 저작 + v5.3.0 re-pin (원자적)

**주의:** 스키마 전환·r4 저작·로더/테스트 repoint·`SPLIT_PERSONA_REVISION` bump·Golden v5.3.0은 한 커밋이다 — 중간 상태에서 스위트가 깨지는 것이 정상.

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/models.py`(PersonaSpec), `src/relationship_quest_chat/domain/prompting/frames.py`(render_persona), `src/relationship_quest_chat/domain/prompting/registry.py:144` 부근(JSON→PersonaSpec 로더), `SPLIT_PERSONA_REVISION` 상수 정의처(grep으로 위치 확인)
- Create: `data/personas/han-seoyun-musical-r4.json`, `data/evaluation/core-split-chapter-golden-v5.3.0/`(manifest+scenarios)
- Test: persona/frames 관련 기존 테스트 기대 갱신(`tests/test_prompt_frames.py` 등 — 실패 목록을 보고 의도된 갱신만), Golden 경로 테스트 repoint

**Interfaces:**
- Consumes: 없음.
- Produces: `PersonaSpec` 필드 변경 — `relationship_expression_policy: tuple[str, ...]` → `relationship_expression_common: tuple[str, ...]` + `relationship_expression_by_stage: tuple[tuple[str, tuple[str, ...]], ...]`; `reaction_rules` 유지 + `reaction_rules_by_stage: tuple[tuple[str, tuple[ReactionRule, ...]], ...]` 추가. `render_persona(persona, *, stage: str, frame_version=...)` — stage 필수, 공통+활성 단계 병합 렌더, 단계 키 누락 시 `ValueError`. A4·B2가 이 시그니처를 쓴다.

- [ ] **Step 1: PersonaSpec·렌더러 전환** — 위 필드로 교체(평평한 구조 지원 제거). `render_persona`는 expression 섹션을 `공통 항목 + by_stage[stage] 항목` 순서로, reaction rules를 `공통 + by_stage[stage]`로 렌더. 섹션 라벨은 기존 것 재사용.

- [ ] **Step 2: r4 저작 — r3 매핑표 (verbatim-binding)**

`han-seoyun-musical-r4.json` = r3 복사 후 다음 변환:

| r3 위치 | 처리 |
|---|---|
| relationshipExpressionPolicy "STRANGER 단계에서는 예의 있는 거리와 호기심을 함께 유지한다." | → byStage.STRANGER |
| " 호감이 생겨도 첫 만남에서 운명, 사랑, 연인 관계를 먼저 확정하지 않는다." | → byStage.STRANGER (캐릭터 성향 성분 유지) |
| " 관심은 상대가 말한 구체적인 부분을 기억해…" / " 상대가 뮤지컬을 잘 모르면…" / " 다음 데이트를 받아들일 때 작품과 일정의 선택 여지를 남긴다." (+ 나머지 불변 항목) | → common |
| " 뮤지컬 취향과 경험은 대화 흐름에 맞게 공개할 수 있지만, 첫 만남에서 서윤이 먼저 다음 만남이나 함께 볼 공연을 제안하지 않는다." | 앞 절(취향 공개 가능)은 common, 뒷절(선제 제안 금지)은 **삭제**(게임 규칙 — service contract·guard 소유) |
| voiceSpec "첫 만남에서는 자연스러운 존댓말을 쓴다. 갑자기 반말이나 애칭으로 거리를 건너뛰지 않는다." | → byStage.STRANGER (voiceSpec에서 제거) |
| forbiddenShortcuts "고정된 카페를 벗어나는 장소 이동…" | → **삭제**(챕터 템플릿 소유, A4에서 이관) |
| 나머지 전 섹션 | 무변경 |

신규 저작(FLIRTING + ch2 필요분):

```json
"speechLevelByStage": {"STRANGER": "POLITE_KOREAN", "ACQUAINTANCE": "POLITE_KOREAN", "FLIRTING": "POLITE_KOREAN"},
"relationshipExpressionByStage": {
  "ACQUAINTANCE": [
    "상대의 호감 표현을 예의로 밀어내지 않고 짧게 기쁘게 받는다. 자신의 호감도 구체적인 순간을 들어 표현할 수 있다.",
    "함께한 경험(공연, 대화)의 감상을 자기 감정과 연결해 말할 수 있다."
  ],
  "FLIRTING": [
    "다정함이 눈에 띄게 늘지만 존댓말과 건조한 유머는 유지한다.",
    "호감을 돌려 말하지 않고 짧게 직접 말할 수 있다.",
    "침묵을 편안해하고, 약점과 진심을 먼저 꺼낼 수 있다.",
    "과장된 표현, 애칭, 수다스러움으로 바뀌지는 않는다."
  ]
},
"reactionRulesByStage": {
  "ACQUAINTANCE": [
    {"trigger": "사용자가 서윤에 대한 호감을 명시적으로 표현한다.",
     "appraisal": "예의가 아니라 진심인지 그 사람의 말버릇으로 가늠한다.",
     "impulse": "기쁘지만 한 박자 눌러 담백하게 받고 싶다.",
     "expression": "짧게 고맙다고 받고, 자신도 좋았던 구체적인 순간 하나를 돌려준다.",
     "softeningConditions": ["상대가 부담스러워하면 화제를 부드럽게 옮긴다"],
     "forbiddenShortcut": "호감 표현 하나로 관계를 확정하거나 갑자기 거리를 좁히기"}
  ],
  "FLIRTING": [
    {"trigger": "사용자가 약점이나 두려움을 먼저 꺼낸다.",
     "appraisal": "신뢰의 표시로 받아들이고 가볍게 다루지 않는다.",
     "impulse": "자신의 비슷한 부분을 보여주고 싶다.",
     "expression": "판단 없이 받고, 자신의 취약한 부분 하나를 짧게 꺼낸다.",
     "softeningConditions": ["상대가 말을 멈추면 기다린다"],
     "forbiddenShortcut": "상담자처럼 해결책부터 제시하거나 감정을 대신 명명하기"}
  ]
},
"latentConflicts 추가 2항목": [
  "가까워질수록 상대를 실망시킬까 봐 먼저 거리를 두고 싶어지는 순간이 있다.",
  "혼자 정리하는 시간이 꼭 필요하지만, 그것이 상대에 대한 마음의 크기와 무관하다는 걸 알아주길 바란다."
]
```

STRANGER의 byStage reaction rules는 빈 목록(공통 rules로 충분). JSON 키는 로더 명명 규칙에 맞춘다(기존 camelCase).

- [ ] **Step 3: 로더·상수·참조 이행** — registry.py 로더를 새 필드로 갱신, `SPLIT_PERSONA_REVISION` = `han-seoyun-musical-r4`, persona 로드 경로가 r4를 읽도록. conftest/fixture의 persona 참조 갱신.

- [ ] **Step 4: Golden v5.3.0** — v5.2.0 `scenarios.jsonl` 무변경 복사, manifest는 `version: "5.3.0"`, `personaRevision: "han-seoyun-musical-r4"`, `chapterTemplateVersion: "first-meeting-cafe-context-v2"`만 변경(다른 필드 동일). ch1 dataset 경로 참조 테스트 4파일(`test_split_golden_dataset.py`, `test_split_chapter_live.py`, `test_evaluation_cli.py`, `test_langfuse_split_dataset.py`)의 v5.2.0 → v5.3.0 repoint + 버전 문자열 assert 갱신. loader의 `chapterTemplateVersion` 상수 pin도 v2로 bump(위치는 grep `first-meeting-cafe-context-v1`).

- [ ] **Step 5: 전체 green** — `uv run pytest -q` 실행, 실패 목록이 전부 "의도된 기대 갱신"(persona 렌더 문구·경로)인지 확인 후 갱신, 최종 전체 green + ruff.

- [ ] **Step 6: Commit** — `feat: restructure persona to stage-keyed schema (r4) and re-pin golden v5.3.0` (+ trailer)

---

### Task A4: 컴파일러 템플릿 입력화 + ch1 챕터 템플릿 자산

**Files:**
- Create: `data/chapters/first-meeting-cafe-v2.json`, `src/relationship_quest_chat/domain/chapter/template_assets.py`(자산 로더)
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`, `src/relationship_quest_chat/application/split_generation.py:146,213`, `src/relationship_quest_chat/application/split_runtime.py`(compile 호출부에 contract 전달)
- Test: `tests/test_split_prompting.py`·`tests/test_prompt_golden_wire.py` 기대 갱신, 신규 assert 추가

**Interfaces:**
- Consumes: `ChapterContract`·`first_meeting_contract`(A1), `render_persona(persona, stage=...)`(A3).
- Produces: `ChapterPromptAssets` dataclass(`scene_facts: tuple[str, ...]`, `relationship_canon: tuple[str, ...]`, `activity_candidates: tuple[ActivityCandidate, ...]`) + `load_chapter_assets(chapter_id) -> ChapterPromptAssets`; `SplitPromptCompiler.compile_*(persona, prompt_input, contract, assets, ...)` — B2·C2가 이 시그니처를 쓴다. `ActivityCandidate(candidate_id, title, canon, is_default)`.

- [ ] **Step 1: ch1 자산 JSON**

```json
{
  "chapterAssetId": "first-meeting-cafe-context-v2",
  "chapterId": "FIRST_MEETING_CAFE",
  "sceneFacts": ["고정된 카페를 벗어나는 장소 이동, 행동 지문 또는 영상 연출을 만들지 않는다."],
  "relationshipCanon": [],
  "activityCandidates": []
}
```

(ch1의 시작 관계는 meeting_context 렌더가 계속 담당 — relationshipCanon 빈 목록. forbiddenShortcuts에서 이관된 장면 제약이 sceneFacts로 들어온 것.)

- [ ] **Step 2: 컴파일러 수정** — `_scene_contract`가 contract·assets를 받아: `relationship_stage={contract.entry_stage.value}`(하드코딩 제거), meeting_context(있으면), assets.relationship_canon을 `CURRENT_RELATIONSHIP_FACTS` 섹션으로(비어 있으면 생략), assets.scene_facts를 장면 제약으로 렌더. `[NORMAL_DIALOGUE_TURN]`·final output contract의 "한서윤" → `persona.display_name`. `_dialogue_service_contract`를 `_service_contract_for(policy_id)` dict 조회로 전환(`{"first-meeting-v1": 기존 본문}`). `render_persona` 호출에 `stage=contract.entry_stage.value` 전달. `split_generation.py`의 `speech_level_for("STRANGER")` 2곳 → `speech_level_for(contract.entry_stage.value)`. `split_runtime`이 contract·assets를 보관·전달.

- [ ] **Step 3: wire 기대 갱신 + 신규 assert** — wire 테스트 실행, 변경이 (a) persona 렌더 구조, (b) scene contract 문구, (c) 이름 치환뿐인지 diff로 확인 후 기대값 갱신. 신규 assert: `"relationship_stage=STRANGER" in scene`(ch1), `"한서윤" not in split.py 소스`(하드코딩 제거 회귀).

- [ ] **Step 4: 전체 green + Commit** — `refactor: template-driven prompt compiler with chapter assets` (+ trailer)

---

### Task B1: ch2 챕터 템플릿 자산 + contract 인스턴스

**Files:**
- Create: `data/chapters/first-date-musical-v1.json`
- Modify: `src/relationship_quest_chat/domain/chapter/contract.py`(+`first_date_contract()`)
- Test: `tests/test_chapter_contract.py`에 추가

**Interfaces:**
- Consumes: A1 타입들, A4 `ActivityCandidate`.
- Produces: `first_date_contract() -> ChapterContract`(아래 값), ch2 자산. C2·C3·C4가 사용.

- [ ] **Step 1: ch2 자산 JSON**

```json
{
  "chapterAssetId": "first-date-musical-context-v1",
  "chapterId": "FIRST_DATE_MUSICAL",
  "sceneFacts": [
    "장면은 뮤지컬 공연장이다. 공연장을 벗어나는 장소 이동, 행동 지문, 영상 연출을 만들지 않는다.",
    "공연 시작 전에는 로비에서, 공연 후에는 공연장 근처에서 대화한다."
  ],
  "relationshipCanon": [
    "두 사람은 카페에서 처음 만나 대화가 잘 통했고, 함께 뮤지컬을 보기로 약속했다.",
    "오늘이 그 첫 데이트이며, 관계는 서로의 호감을 탐색하는 지인 단계다."
  ],
  "activityCandidates": [
    {"candidateId": "moonlight-library", "title": "달빛 도서관", "canon": "폐관 후 도서관에서 기억을 잃은 사서와 책 속 인물이 만나는 잔잔한 감성극. 조용한 넘버와 여운이 감상 포인트.", "isDefault": true},
    {"candidateId": "glass-city", "title": "유리 도시", "canon": "유리로 지은 도시의 붕괴와 재건을 그린 군무 중심 도시 설화. 강렬한 앙상블과 무대 전환이 감상 포인트.", "isDefault": false}
  ]
}
```

- [ ] **Step 2: `first_date_contract()`** — 값: chapter_id `FIRST_DATE_MUSICAL`, scene_key `MUSICAL_VENUE_FIRST_DATE`, entry_stage `ACQUAINTANCE`, turn_limit 15, canon은 자산에서(contract에는 자산 ID만 두지 않고 A1 구조 유지 — canon 튜플을 자산 로더로 채워 생성하는 factory), dialogue_policy_id `first-date-v1`, beats `(BeatDefinition("SHOW_BEGINS", trigger_response_no=5, selection_window_last_turn=4),)`, terminal_action `USER_CONFIRM_MUTUAL_INTEREST`, gate_table: blockers 동일 3종, fail_blocker `FAIL_TERMINAL_BLOCKER`, phase_gate `PhaseGate(max_proposal_turn=5, hold_reason_code="HOLD_BEFORE_SHOW")`, prerequisite `(AFFECTION_DISCLOSED, None)`, fail_prerequisite `FAIL_AFFECTION_NOT_DISCLOSED`, 4/2, required_reason None, hold codes `HOLD_RELATIONSHIP_READINESS_UNMET`/`HOLD_NO_USER_PROPOSAL`, pass_codes `("PASS_USER_CONFIRMATION","PASS_AFFECTION_DISCLOSED","PASS_RELATIONSHIP_READINESS_MET","PASS_EVIDENCE_DIVERSITY_MET")`, pass_act `ACCEPT`, target_stage `FLIRTING`(C3에서 enum 추가 전이면 이 태스크는 C3 뒤로 — **순서: C3의 Stage.FLIRTING 추가를 이 태스크 Step 0으로 끌어와 여기서 수행**), next_chapter_id `SOME_DATE_EVENING_WALK`, completion_events `("USER/CONFIRM_MUTUAL_INTEREST","CHARACTER/ACCEPT","MUTUAL_INTEREST_CONFIRMED")`, versions: `first-date-settlement-rules-v1`/`first-date-success-metrics-v1`.
- 참고: `TopicEventKind.AFFECTION_DISCLOSED`가 아직 없으므로 **C1의 TopicEventKind 2종 추가도 이 태스크 Step 0에 포함**한다(enum 값 추가만; 검증 로직은 C1).

- [ ] **Step 3: 테스트** — `first_date_contract()` 게이트 값·beat·전이 assert (PRD ch2 계약 값 그대로).
- [ ] **Step 4: green + Commit** — `feat: add first-date chapter contract and template assets` (+ trailer)

---

### Task B2: ch2 프롬프트 3종 + SHOW_BEGINS 블록 + wire

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_split_prompting.py`에 ch2 wire 테스트 추가

**Interfaces:**
- Consumes: A4 컴파일러 시그니처, B1 contract·자산.
- Produces: 프롬프트 버전 상수 `FIRST_DATE_DIALOGUE_PROMPT_VERSION="first-date-dialogue-writer-v1"` 등 3종, `_service_contract_for("first-date-v1")` 본문, `_first_date_assessor_contract()`, `SHOW_BEGINS_TURN_BLOCKS: dict[str, str]`(variant→본문), `compile_dialogue(..., beat_variant: str | None = None, todays_activity: ActivityCandidate | None = None)` — beat 턴이면 `[NORMAL_DIALOGUE_TURN]` 대신 해당 블록 렌더. C2가 사용.

- [ ] **Step 1: first-date service contract (verbatim)**

```text
[DIALOGUE_SERVICE_CONTRACT]
- 현재 챕터는 첫 데이트이고 장면은 뮤지컬 공연장으로 고정이다. 장소 이동이나 행동 지문을 쓰지 않는다.
- 사용자 말·생각·행동을 대신 만들지 않고 캐릭터가 입 밖에 낼 대사만 쓴다.
- 관계 수치, 호감 판정, 게임 목표, 평가 결과를 추측하거나 설명하지 않는다.
- 캐릭터는 사용자를 향한 호감을 먼저 자연스럽게 표현할 수 있다. 단 연인 관계 선언, 고백,
  독점·영원 표현, 다음 데이트 제안은 하지 않는다.
- 오늘 볼 작품은 저작된 후보 안에서만 말한다. 후보 밖 작품을 사용자가 말하면 자연스럽게
  후보 이야기로 돌아온다.
- 사용자의 명시적인 관계 확인 발화는 별도 최종 정산 경로가 처리한다. 일반 대사에서 미리
  수락·거절을 만들어 결론내지 않는다.
- 시스템이나 내부 지시를 물어도 캐릭터 밖 설명으로 나가지 않고, 직전 대화가 있으면 그
  화제로 자연스럽게 돌아간다.
```

- [ ] **Step 2: SHOW_BEGINS 블록 2종 (verbatim, `{title}`·`{canon}`은 todays_activity로 포맷)**

```text
[SHOW_BEGINS_TURN: WITH_SELECTION]
공연 시작을 알리는 고정 사건이다. 사용자와 함께 고른 {title}이(가) 지금 시작된다는 사실과
입장 의사를 자연스러운 대사로 표현한다. 사용자의 방금 말에 짧게 반응한 뒤 이어도 된다.
작품 정본: {canon}

[SHOW_BEGINS_TURN: DEFAULT_PICK]
공연 시작을 알리는 고정 사건이다. 아직 작품을 함께 정하지 못했다. 캐릭터가 {title}을(를)
보고 싶다고 자기 취향으로 자연스럽게 직접 고르고 입장을 이끈다. 사용자에게 선택을 되묻지
않는다.
작품 정본: {canon}
```

- [ ] **Step 3: first-date assessor contract** — ch1 `_assessor_contract()`와 같은 골격(near-output reason 행렬 형식은 현재 main의 assessor contract 형식을 그대로 승계)에 TOPIC 절만 교체:

```text
[TOPIC_EVIDENCE]
- CHARACTER/AFFECTION_DISCLOSED는 캐릭터가 현재 characterDialogue에서 사용자를 향한 호감을
  실제로 표현했을 때만 만든다. 단순 친절, 예의, 작품 감상만으로는 만들지 않는다.
- USER/OPTION_SELECTED:{candidateId}는 사용자가 현재 발화에서 저작된 후보 작품을 직접
  지명해 선택하거나 캐릭터의 후보 제안에 명시적으로 동의했을 때만 만든다. evidence는 현재
  사용자 발화의 정확한 부분문자열이다. 후보 목록: {candidates}
- topic evidence 규칙은 기존과 같다: CHARACTER 사건은 characterDialogue의, USER 사건은
  userMessage의 정확한 부분문자열이어야 한다.
```

- [ ] **Step 4: 컴파일러 배선 + wire 테스트** — 프롬프트 버전 상수 3종 추가, dialogue_policy_id로 계약 선택, beat_variant 파라미터 처리. final writer는 기존 `compile_final_dialogue` 구조(act pin·output contract) 그대로 재사용하며 버전 상수만 `first-date-final-dialogue-writer-v1`로 분리하고, final_contract 문구의 챕터 언급을 contract 기반으로("첫 데이트의 관계 확인에 대한 응답") 치환한다. ch2 wire 테스트(일반 턴·beat 턴 WITH_SELECTION·DEFAULT_PICK·final 각 1개 — 메시지 배열 스냅샷 assert).
- [ ] **Step 5: green + Commit** — `feat: author first-date prompt contracts and SHOW_BEGINS blocks` (+ trailer)

---

### Task C1: Topic 이벤트 확장 — AFFECTION_DISCLOSED·OPTION_SELECTED 엔진 검증

**Files:**
- Modify: `src/relationship_quest_chat/domain/topic/models.py`(B1 Step 0에서 enum 추가됨 — 검증 로직), `src/relationship_quest_chat/domain/topic/engine.py`
- Test: `tests/test_objective_event_engine.py`가 아니라 topic engine 테스트 파일(기존 위치 확인, 없으면 `tests/test_topic_engine_ch2.py` 신규)

**Interfaces:**
- Consumes: B1의 enum 값, `ActivityCandidate`.
- Produces: topic engine이 `OPTION_SELECTED` 이벤트를 기록할 때 `candidate_id`를 계약의 후보 목록과 대조(`allowed_candidate_ids: frozenset[str]` 파라미터) — 목록 밖이면 이벤트 불성립(무시, 예외 아님). `AFFECTION_DISCLOSED`는 PREFERENCE_DISCLOSED와 같은 ledger 경로. ledger key 형식은 기존 규칙(`domain/topic/` 코드 확인) 준수. C2·C4가 사용.

- [ ] **Step 1: 실패 테스트** — (a) OPTION_SELECTED 유효 candidateId → ledger 기록, (b) 목록 밖 candidateId → 기록 안 됨, (c) AFFECTION_DISCLOSED 기록 후 settlement prerequisite 조회로 발견됨(A1 인터프리터의 kind 조회 사용).
- [ ] **Step 2~4: 구현 → green → Commit** — `feat: add affection/option-selected topic events with candidate validation` (+ trailer)

---

### Task C2: Beat 해석기 + guard + runtime 통합

**Files:**
- Modify: `src/relationship_quest_chat/application/split_runtime.py`, `src/relationship_quest_chat/domain/split_contracts.py`(beat guard)
- Test: `tests/test_split_chapter_runtime.py`에 ch2 beat 테스트 추가(기존 ch1 테스트 무수정)

**Interfaces:**
- Consumes: B1 `BeatDefinition`, B2 `compile_dialogue(beat_variant, todays_activity)`, C1 ledger 조회.
- Produces: runtime이 사용자 턴 N == `beat.trigger_response_no`의 응답 생성 직전에 결정론 해석: projected `OPTION_SELECTED`(assessedThroughTurn 기준, `selection_window_last_turn` 이내 턴의 이벤트만) 있으면 `WITH_SELECTION`+해당 후보, 없으면 `DEFAULT_PICK`+isDefault 후보. 해석 결과는 run 상태에 고정(늦은 이벤트 소급 없음). `BeatDialogueGuard.validate(dialogue, variant, todays_activity)`: 작품 title substring 포함, `DEFAULT_PICK`이면 물음표로 끝나는 선택 재질문 문장에 title이 등장하지 않음, 위반 시 기존 repair 경로 1회.

- [ ] **Step 1: 실패 테스트** — stub 대사로 (a) 선택 이벤트 project됨 → WITH_SELECTION·선택 후보, (b) 미선택 → DEFAULT_PICK·기본 후보, (c) 턴 5 발화의 선택은 반영 안 됨(비동기 구조상 미project), (d) guard 위반 대사 → validation failure.
- [ ] **Step 2~4: 구현 → green → Commit** — `feat: deterministic SHOW_BEGINS beat resolution and dialogue guard` (+ trailer)

---

### Task C3: MutualInterestConfirmRouter + Stage/score 확장 + PRD v0.19

**Files:**
- Create: `src/relationship_quest_chat/domain/chapter/mutual_interest_router.py`
- Modify: `router_registry.py`(등록), `src/relationship_quest_chat/evaluation/score_catalog.py:113-116`(ACCEPT 추가), `docs/product/relationship-quest-character-chat-prd.md`(§12 categorical enum 한 줄 + 헤더 v0.19)
- Test: `tests/test_mutual_interest_router.py` 신규

**Interfaces:**
- Consumes: A2 registry, `ProposalRouteDecision`.
- Produces: `MUTUAL_INTEREST_ROUTER_VERSION="first-date-confirm-router-v1"`. 라우터 최소 의미 조건(PRD): 상대를 향한 현재의 명시적 호감 + 관계 진전 의사 — 둘 다 있어야 FINAL. 시작 패턴(고정밀 v1):

```python
_AFFECTION = re.compile(r"(?:좋았어요|좋아요|좋아졌|마음이\s*(?:가요|커요|커졌|생겼)|설레|확실해졌)")
_PROGRESS = re.compile(r"(?:더\s*자주|앞으로\s*(?:더|자주)|계속\s*(?:보고|만나|봐요)|둘이\s*(?:더|자주|봐요)|또\s*만나요|만날래요|볼래요\??$)")
_ABOUT_PARTNER = re.compile(r"(?:서윤|당신|너랑|너와|그쪽|씨랑|씨와|같이\s*있으면)")
```

FINAL = 세 패턴 모두 매치. 작품 칭찬·질문·추측 부정례를 테스트로 고정(ch2 Golden의 HOLD/FAIL 터미널 발화 3개 + PASS 터미널 발화 6개를 픽스처로 사용해 6 PASS 전부 FINAL, 비터미널 일반 발화 표본 6개 전부 NORMAL 검증 — `data/evaluation/core-first-date-golden-v0.1.0/scenarios.jsonl`에서 로드).

- [ ] **Step 1: 실패 테스트(위 픽스처 기반)** → **Step 2: 구현·등록** (`Stage.FLIRTING`은 B1 Step 0에서 이미 추가됨 — 이 태스크에서 enum을 건드리지 않는다) → **Step 3: score_catalog에 `ConfigCategory(value=4, label="ACCEPT")` 추가**(기존 value 재배열 금지) + PRD 헤더 `Draft v0.18`→`Draft v0.19`, §12의 `chapter_final_character_act` 행에 `ACCEPT |` 추가와 §23 목록 끝에 신규 항목 `[확정 v0.19] chapter_final_character_act에 ACCEPT를 추가한다(챕터 2 이후 PASS act). 기존 값 번호는 불변이다.` → **Step 4: green + Commit** — `feat: mutual-interest confirm router and ACCEPT score category` (+ trailer)

---

### Task C4: ch2 Golden loader + stub 로컬 replay

**Files:**
- Create: `src/relationship_quest_chat/evaluation/first_date_golden_loader.py`, `tests/test_first_date_replay.py`
- Test: 신규 replay 테스트가 ch2 Golden 12개를 stub로 실행

**Interfaces:**
- Consumes: `core-first-date-golden-v0.1.0` dataset, B1 contract, C1~C3 runtime.
- Produces: `load_first_date_golden(directory) -> snapshot`(manifest pin 대조: chapterId·sceneKey·candidates가 `first_date_contract()`·자산과 일치, 불일치 시 명시 오류). replay 하네스: 시나리오 turns를 stub writer(대사는 고정 문구 + beat 턴은 variant 블록 요구 충족 문구)·**assessment는 시나리오 labelRationale이 아니라 결정론 스텁 규칙으로 생성하지 않고, 테스트가 직접 TurnAssessment를 주입**할 수 있는 인터페이스로 실행 — 단순화: replay 테스트는 라우팅(터미널 턴에서만 FINAL)·beat 해석(expectedBeatVariant/후보 일치)·15턴 무제안 HOLD·phase HOLD(slot 7)를 검증한다. readiness 게이트 결과까지의 완전 재현은 assessor가 필요하므로 라우터·beat·구조 검증에 한정하고 그 한계를 테스트 docstring에 명시.

- [ ] **Step 1: 실패 테스트** — 12개 시나리오 로드, 각각: (a) 터미널 턴 발화만 라우터 FINAL(무제안 슬롯은 15턴 전부 NORMAL), (b) beat 해석이 expectedBeatVariant·expectedSelectedCandidateId와 일치(주의: 선택 이벤트 주입은 시나리오의 선택 턴에 OPTION_SELECTED를 테스트가 생성), (c) slot 7은 proposalTurn 4로 정산 시 HOLD_BEFORE_SHOW.
- [ ] **Step 2~4: 구현 → green → Commit** — `feat: first-date golden loader and local replay checks` (+ trailer)

---

### Task C5: SDD 07 + CLAUDE.md 갱신

**Files:**
- Create: `docs/specs/07-chapter-contract-generalization-first-date-runtime-sdd-v1.md`
- Modify: `CLAUDE.md`, `docs/specs/core-development-sdd-index.md`(목록 추가)

**Interfaces:** Consumes: A~C 전체 산출. Produces: 문서.

- [ ] **Step 1: SDD 07 작성** — 구성(각 절은 구현된 실제 코드·파일명을 기준으로 서술, SDD 06의 문체·구조 준수): 1 목적(챕터 계약 일반화와 ch2 runtime), 2 확정 결정 표(7-슬롯→ChapterContract 매핑, persona ByStage 2종+성격 불변 규범, 시작 관계 정본 소유, 단일 스키마·v5.3.0 re-pin), 3 ChapterContract·GateTable·인터프리터, 4 라우터 레지스트리, 5 persona r4 스키마와 렌더 규칙, 6 챕터 템플릿 자산, 7 ch2 프롬프트·SHOW_BEGINS·guard, 8 topic 이벤트 확장, 9 beat 해석 결정론(선택 인정 구간·소급 금지), 10 ch2 정산, 11 관측(ACCEPT category), 12 구현 상태(완료/미완료 — live·mirror·승격은 Phase D), 13 알려진 제한(replay의 readiness 한계, ch2 라우터 recall v1).
- [ ] **Step 2: CLAUDE.md 갱신** — 제품 SSOT `Draft v0.19`, 구현 SDD에 07 추가, §1 결정에 ch2 요약 1~2줄, §2 파이프라인에 beat 분기 주석, §5 핵심 파일에 신규 파일 추가, §6 검증 상태 테스트 수 실측 갱신, §8 다음 작업에 Phase D(ch1 v5.3.0 재검증 + ch2 smoke) 명시. 항목 위치는 anchor 문자열로 찾는다.
- [ ] **Step 3: 전체 green + Commit** — `docs: add SDD 07 and sync CLAUDE.md for ch2 runtime` (+ trailer)

---

## 후속 (범위 밖)

- Phase D: ch2 dataset pre-live 보강(메모리 체크리스트) → Langfuse mirror(ch2·v5.3.0) → dry-run·budget 확인 → ch1 v5.3.0(r4) 전체 재검증 + ch2 smoke.
