# Assessor v3 사유-축 리밸런싱 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 신규 사유 5개(기류 2·신뢰 전용 1·부정 2)를 rule set v2로 발급하고, 3챕터 assessor 프롬프트 신버전 6종(legacy 3 + r5 3)과 스키마·엔진 배선을 완성해 A/B 실행 가능한 후보를 만든다.

**Architecture:** 기존 버전(v1 rule set, v1~v2 프롬프트, 기존 스키마)은 byte-불변으로 보존하고, 신규 버전을 additive로 발급한다. 프롬프트 버전 ↔ rule set ↔ 스키마 ↔ validator/engine rules는 항상 짝으로 움직인다(v3 프롬프트 = rules v2 = 확장 스키마). 스펙 정본: `docs/superpowers/specs/2026-08-10-assessor-v3-reason-axis-rebalance-design.md`.

**Tech Stack:** Python 3.12, pytest, uv. 라이브 A/B는 이 계획 범위 밖(실행 직전 별도 승인).

## Global Constraints

- 기존 versioned 자산 제자리 수정 금지: `RelationshipRuleSet.bootstrap()`의 8개 rule, `CORE_TURN_PROPOSAL_JSON_SCHEMA`의 reasonCode enum, v1~v2 프롬프트 렌더 결과는 byte-불변이어야 한다.
- 신규 rule set 버전 문자열: `core-relationship-rules-v2`.
- 신규 프롬프트 버전 문자열(6종): `first-meeting-turn-assessor-v3`, `first-date-turn-assessor-v3`, `some-date-turn-assessor-v2`, `first-meeting-turn-assessor-r5-v2`, `first-date-turn-assessor-r5-v2`, `some-date-turn-assessor-r5-v2`.
- 신규 사유 5개(코드·축·최대 크기 — 스펙 §3 그대로): `SINCERE_COMPLIMENT`(UP, ATTRACTION, MEDIUM), `FLIRTATIOUS_TENSION`(UP, ATTRACTION, MEDIUM), `BOUNDARY_RESPECT`(UP, TRUST, MEDIUM), `AWKWARD_OVERSTEP`(DOWN, COMFORT|ATTRACTION, SMALL), `DISENGAGED_RESPONSE`(DOWN, FAMILIARITY|COMFORT, MEDIUM).
- magnitude 델타(2/5/9)·novelty 감쇠(100/60/25/0)·per-axis cap(9)·정산 metrics/rules·문턱은 불변.
- 커밋 메시지는 저장소 템플릿(`<type>(<scope>)` + `[왜]/[무엇을]/[영향]`)을 따른다. 각 task 끝에 커밋한다.
- 모든 task 후 `uv run pytest -q`(전체)와 `uv run ruff check .`가 깨끗해야 한다.

---

### Task 1: RelationshipRuleSet.v2() — rule set v2 발급

**Files:**
- Modify: `src/relationship_quest_chat/domain/relationship/rules.py` (bootstrap 아래에 추가)
- Test: `tests/test_relationship_rules_v2.py` (신규)

**Interfaces:**
- Produces: `RelationshipRuleSet.v2() -> RelationshipRuleSet` (version=`"core-relationship-rules-v2"`, 13개 rule = bootstrap 8 + 신규 5). 이후 모든 task가 이 팩토리를 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from __future__ import annotations

from relationship_quest_chat.domain.relationship.models import Magnitude, RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)


def test_v2_extends_bootstrap_with_five_new_reasons() -> None:
    v1 = RelationshipRuleSet.bootstrap()
    v2 = RelationshipRuleSet.v2()

    assert v2.version == "core-relationship-rules-v2"
    assert len(v2.reason_rules) == len(v1.reason_rules) + 5
    # 기존 8개는 코드·극성·크기·축까지 그대로 선두에 보존된다.
    assert v2.reason_rules[: len(v1.reason_rules)] == v1.reason_rules


def test_v1_bootstrap_is_unchanged() -> None:
    v1 = RelationshipRuleSet.bootstrap()
    assert v1.version == "core-relationship-rules-v1"
    assert len(v1.reason_rules) == 8


def test_new_reason_definitions_match_spec() -> None:
    axes = RelationshipAxis
    expected = {
        "SINCERE_COMPLIMENT": (ReasonPolarity.POSITIVE, Magnitude.MEDIUM, {axes.ATTRACTION}),
        "FLIRTATIOUS_TENSION": (ReasonPolarity.POSITIVE, Magnitude.MEDIUM, {axes.ATTRACTION}),
        "BOUNDARY_RESPECT": (ReasonPolarity.POSITIVE, Magnitude.MEDIUM, {axes.TRUST}),
        "AWKWARD_OVERSTEP": (
            ReasonPolarity.NEGATIVE,
            Magnitude.SMALL,
            {axes.COMFORT, axes.ATTRACTION},
        ),
        "DISENGAGED_RESPONSE": (
            ReasonPolarity.NEGATIVE,
            Magnitude.MEDIUM,
            {axes.FAMILIARITY, axes.COMFORT},
        ),
    }
    v2 = RelationshipRuleSet.v2()
    for code, (polarity, magnitude, allowed) in expected.items():
        rule = v2.reason(code)
        assert rule.polarity is polarity, code
        assert rule.max_magnitude is magnitude, code
        assert rule.allowed_axes == frozenset(allowed), code


def test_v1_does_not_know_new_codes() -> None:
    import pytest

    from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation

    with pytest.raises(RelationshipRuleViolation):
        RelationshipRuleSet.bootstrap().reason("FLIRTATIOUS_TENSION")
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_relationship_rules_v2.py -q`
Expected: FAIL — `AttributeError: ... has no attribute 'v2'`

- [ ] **Step 3: 최소 구현**

`rules.py`의 `bootstrap()` classmethod 바로 아래에 추가:

```python
    @classmethod
    def v2(cls) -> RelationshipRuleSet:
        """Reason vocabulary v2 — the 2026-08-10 rebalance (design spec §3).

        Additive over bootstrap(): the eight v1 rules keep byte-identical
        definitions and order; five new reasons open the paths free play showed
        missing (attraction-only positives, a trust-only positive, the first
        familiarity-lowering negative, and a small-cost mistake negative).
        """
        positive = ReasonPolarity.POSITIVE
        negative = ReasonPolarity.NEGATIVE
        axes = RelationshipAxis
        return cls(
            version="core-relationship-rules-v2",
            reason_rules=(
                *cls.bootstrap().reason_rules,
                ReasonRule(
                    "SINCERE_COMPLIMENT",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "FLIRTATIOUS_TENSION",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "BOUNDARY_RESPECT",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.TRUST}),
                ),
                ReasonRule(
                    "AWKWARD_OVERSTEP",
                    negative,
                    Magnitude.SMALL,
                    frozenset({axes.COMFORT, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "DISENGAGED_RESPONSE",
                    negative,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.COMFORT}),
                ),
            ),
        )
```

주의: `RelationshipRuleSet`은 `version` 필드가 기본값 뒤에 오는 dataclass이므로 키워드 인자로 넘긴다(위 코드처럼 `version=` / `reason_rules=`).

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_relationship_rules_v2.py -q`
Expected: 4 passed

- [ ] **Step 5: 전체 스위트 + 커밋**

Run: `uv run pytest -q && uv run ruff check .`

```bash
git add src/relationship_quest_chat/domain/relationship/rules.py tests/test_relationship_rules_v2.py
git commit  # feat(relationship): rule set v2 — 신규 사유 5개 additive 발급
```

---

### Task 2: 확장 어휘 assessment 스키마 (split_contracts)

**Files:**
- Modify: `src/relationship_quest_chat/domain/split_contracts.py`
- Test: `tests/test_split_assessment_vocab_v2_schema.py` (신규)

**Interfaces:**
- Consumes: `RelationshipRuleSet.v2()` (Task 1)
- Produces: `turn_assessment_json_schema_for(rules: RelationshipRuleSet, *, include_candidate_id: bool = False) -> dict[str, Any]` — reasonCode enum을 rule set에서 파생한 assessment 응답 스키마. 상수 2종도 발급: `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2`, `FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2` (Task 3~5의 컴파일러가 사용).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from __future__ import annotations

import copy

from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.split_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    turn_assessment_json_schema_for,
)

_V1_SNAPSHOT = copy.deepcopy(TURN_ASSESSMENT_JSON_SCHEMA)


def _reason_enum(schema: dict) -> list[str]:
    return schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]


def test_vocab_v2_schema_lists_all_thirteen_codes() -> None:
    codes = _reason_enum(TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2)
    assert len(codes) == 13
    for new in (
        "SINCERE_COMPLIMENT",
        "FLIRTATIOUS_TENSION",
        "BOUNDARY_RESPECT",
        "AWKWARD_OVERSTEP",
        "DISENGAGED_RESPONSE",
    ):
        assert new in codes


def test_legacy_schema_object_is_untouched() -> None:
    # 확장 스키마 생성이 v1 상수를 변형(shared-reference mutation)하지 않는다.
    assert TURN_ASSESSMENT_JSON_SCHEMA == _V1_SNAPSHOT
    assert len(_reason_enum(TURN_ASSESSMENT_JSON_SCHEMA)) == 8


def test_first_date_vocab_v2_keeps_candidate_id_extension() -> None:
    v1_props = FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA["properties"]
    v2_props = FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2["properties"]
    # ch2 스키마의 v1 대비 추가 구조(topicEventCandidates의 candidateId 등)는 유지하고
    # reasonCode enum만 넓어진다.
    assert set(v1_props.keys()) == set(v2_props.keys())
    assert len(_reason_enum(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2)) == 13


def test_builder_derives_enum_from_rule_set() -> None:
    schema = turn_assessment_json_schema_for(RelationshipRuleSet.bootstrap())
    assert _reason_enum(schema) == [rule.code for rule in RelationshipRuleSet.bootstrap().reason_rules]
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_split_assessment_vocab_v2_schema.py -q`
Expected: FAIL — ImportError (`turn_assessment_json_schema_for` 없음)

- [ ] **Step 3: 최소 구현**

`split_contracts.py`에서 `FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA` 상수 정의(line 83 부근)를 먼저 읽고, 그 아래에 추가:

```python
def turn_assessment_json_schema_for(
    rules: RelationshipRuleSet, *, include_candidate_id: bool = False
) -> dict[str, Any]:
    """Assessment response schema whose reasonCode enum is derived from `rules`.

    The v1 constants above stay byte-frozen for the legacy vocabulary; every new
    vocabulary generation builds its schema here so prompt version, rule set, and
    schema can only move together.
    """
    import copy as _copy

    base = (
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA
        if include_candidate_id
        else TURN_ASSESSMENT_JSON_SCHEMA
    )
    schema = _copy.deepcopy(base)
    schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"] = [
        rule.code for rule in rules.reason_rules
    ]
    return schema


TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2: dict[str, Any] = turn_assessment_json_schema_for(
    RelationshipRuleSet.v2()
)
FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2: dict[str, Any] = (
    turn_assessment_json_schema_for(RelationshipRuleSet.v2(), include_candidate_id=True)
)
```

`import copy as _copy`는 함수 밖 모듈 상단 `import copy`로 올려도 된다(파일의 기존 import 관례를 따른다). `__all__`에 새 이름 3개를 추가한다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_split_assessment_vocab_v2_schema.py -q`
Expected: 4 passed

- [ ] **Step 5: 전체 스위트 + 커밋**

Run: `uv run pytest -q && uv run ruff check .`

```bash
git add src/relationship_quest_chat/domain/split_contracts.py tests/test_split_assessment_vocab_v2_schema.py
git commit  # feat(contracts): rule set 파생 assessment 스키마 빌더 + vocab-v2 상수
```

---

### Task 3: ch1 v3 프롬프트 — 매트릭스 파라미터화 + v3 계약 텍스트 + 컴파일러 knob

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_assessor_v3_prompt.py` (신규)

**Interfaces:**
- Consumes: `RelationshipRuleSet.v2()`, `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2`
- Produces: 상수 `ASSESSOR_PROMPT_VERSION_V3 = "first-meeting-turn-assessor-v3"`; `_reason_axis_matrix(rules: RelationshipRuleSet)` (파라미터화); 공유 텍스트 헬퍼 `_reason_vocabulary_lines(rules) -> str`, `_V3_NEW_REASON_RULES: str`, `_V3_AXIS_PRIORITY_RULES: str`; `_assessor_contract_v3() -> str`. `SplitPromptCompiler`의 ch1 `assessor_prompt_version` 허용 집합에 V3 추가, ch1 v3 컴파일 시 응답 스키마 = `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2`.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from __future__ import annotations

from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_PROMPT_VERSION_V2,
    ASSESSOR_PROMPT_VERSION_V3,
    _assessor_contract_v3,
    _reason_axis_matrix,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

# v2 프롬프트가 렌더하는 매트릭스의 첫 줄(직접 스냅샷) — 파라미터화 후에도 v1 rule set
# 렌더 결과가 byte-불변임을 고정한다.
_V1_MATRIX_FIRST_LINE = (
    "- SHARED_INTEREST: UP, 축은 FAMILIARITY|COMFORT|ATTRACTION만 허용, 최대 MEDIUM. "
    "금지 축: TRUST."
)


def test_matrix_renders_v1_rule_set_byte_identically() -> None:
    matrix = _reason_axis_matrix(RelationshipRuleSet.bootstrap())
    assert matrix.splitlines()[2] == _V1_MATRIX_FIRST_LINE
    assert "FLIRTATIOUS_TENSION" not in matrix


def test_matrix_renders_v2_rule_set_with_new_codes() -> None:
    matrix = _reason_axis_matrix(RelationshipRuleSet.v2())
    assert "FLIRTATIOUS_TENSION" in matrix
    assert "DISENGAGED_RESPONSE" in matrix


def test_v3_contract_carries_new_vocabulary_and_rules() -> None:
    text = _assessor_contract_v3()
    assert text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-v3]")
    # 신규 사유 5개가 이유 목록에 있다.
    for code in (
        "SINCERE_COMPLIMENT",
        "FLIRTATIOUS_TENSION",
        "BOUNDARY_RESPECT",
        "AWKWARD_OVERSTEP",
        "DISENGAGED_RESPONSE",
    ):
        assert code in text
    # 상호성(양방향 쌍)·축 우선순위 규칙이 명시된다.
    assert "되받" in text
    assert "직전 턴" in text
    assert "TRUST 축을 우선" in text


def test_v2_contract_text_is_unchanged() -> None:
    from relationship_quest_chat.domain.prompting.split import _assessor_contract

    text = _assessor_contract()
    assert "FLIRTATIOUS_TENSION" not in text
    assert ASSESSOR_PROMPT_VERSION_V2 != ASSESSOR_PROMPT_VERSION_V3
```

주의: `_V1_MATRIX_FIRST_LINE` 스냅샷은 구현 전에 현재 `_reason_axis_matrix()` 실출력에서 복사해 확정한다(줄 인덱스 2 = 헤더 2줄 다음 첫 rule 줄). 실행해보고 다르면 테스트의 스냅샷을 실출력으로 맞춘다 — 스냅샷의 목적은 리팩터 전후 byte-불변 고정이다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q`
Expected: FAIL — ImportError (`ASSESSOR_PROMPT_VERSION_V3` 없음)

- [ ] **Step 3: 구현**

split.py 상수부(line 69 부근)에 추가:

```python
ASSESSOR_PROMPT_VERSION_V3 = "first-meeting-turn-assessor-v3"
```

`_reason_axis_matrix()`를 파라미터화하고 기존 두 호출부(`assessment_current_turn_text` 경유)를 `RelationshipRuleSet.bootstrap()` 명시 전달로 바꾼다:

```python
def _reason_axis_matrix(rules: RelationshipRuleSet) -> str:
    axis_order = tuple(RelationshipAxis)
    lines = []
    for rule in rules.reason_rules:
        allowed = "|".join(axis.value for axis in axis_order if axis in rule.allowed_axes)
        forbidden = "|".join(
            axis.value for axis in axis_order if axis not in rule.allowed_axes
        )
        direction = "UP" if rule.polarity is ReasonPolarity.POSITIVE else "DOWN"
        lines.append(
            f"- {rule.code}: {direction}, 축은 {allowed}만 허용, "
            f"최대 {rule.max_magnitude.value}. 금지 축: {forbidden}."
        )
    return (
        "[REASON_AXIS_MATRIX]\n"
        "impact를 반환하기 전에 각 reasonCode의 허용 축을 다시 확인한다. "
        "금지 축 조합은 검증에서 거부된다.\n" + "\n".join(lines)
    )
```

`assessment_current_turn_text`는 rule set을 선택할 수 있어야 한다 — 시그니처에 `rules: RelationshipRuleSet | None = None`을 추가하고 `rules or RelationshipRuleSet.bootstrap()`으로 렌더한다(v1 경로 분기는 그대로).

공유 v3 텍스트 헬퍼(모듈 레벨, `_assessor_contract()` 위에):

```python
def _reason_vocabulary_lines(rules: RelationshipRuleSet) -> str:
    """The [RELATIONSHIP_EVIDENCE] '이유와 최대 크기' sentence, derived from `rules`."""
    axis_order = tuple(RelationshipAxis)
    entries = []
    for rule in rules.reason_rules:
        allowed = "|".join(axis.value for axis in axis_order if axis in rule.allowed_axes)
        direction = "UP" if rule.polarity is ReasonPolarity.POSITIVE else "DOWN"
        entries.append(f"{rule.code}({direction}, {allowed}, {rule.max_magnitude.value})")
    return "- 이유와 최대 크기: " + ", ".join(entries) + ".\n"


_V3_NEW_REASON_RULES = (
    "- FLIRTATIOUS_TENSION은 되받아진 기류만 인정한다: 현재 사용자 발화의 기류를 같은 턴 "
    "characterDialogue가 되받았거나, 직전 턴 캐릭터가 만든 기류를 현재 사용자 발화가 "
    "되받은 경우다. 캐릭터가 어색해하거나 화제를 돌린 일방 기류는 무변화이며, 과했다면 "
    "AWKWARD_OVERSTEP 후보다. evidence는 항상 현재 userMessage의 부분문자열이다.\n"
    "- SINCERE_COMPLIMENT는 상대의 구체적 특질·행동·말을 짚은 근거 있는 칭찬만이다. "
    "근거 없는 외모·분위기 칭찬은 GENERIC_COMPLIMENT다.\n"
    "- BOUNDARY_RESPECT는 캐릭터의 경계·속도 신호를 알아채고 존중하거나 스스로 "
    "물러서는 발화다.\n"
    "- AWKWARD_OVERSTEP은 적대가 아닌 눈치 없는 과속·상황에 안 맞는 무리수다. 적대·"
    "압박·불쾌 유발은 PRESSURE_OR_HOSTILITY다.\n"
    "- DISENGAGED_RESPONSE는 상대의 화제·질문·공개를 성의 없이 받거나 회피·차단하는 "
    "발화다. 짧은 수긍 한 번은 여전히 무변화다.\n"
)

_V3_AXIS_PRIORITY_RULES = (
    "- 겹침 축 선택: 고민·약점·감정을 다루는 문맥의 EMPATHETIC_RESPONSE·"
    "RESPECTFUL_CURIOSITY는 TRUST 축을 우선 선택한다. 가벼운 농담·취향·놀이 문맥은 "
    "COMFORT나 ATTRACTION을 선택한다.\n"
)
```

`_assessor_contract_v3()` — `_assessor_contract()`(v1 텍스트)와 같은 골격을 유지하되 헤더·이유 목록·신규 규칙만 다르다. v1 함수를 수정하지 말고 새 함수로 작성:

```python
def _assessor_contract_v3() -> str:
    return (
        f"[TURN_ASSESSOR: {ASSESSOR_PROMPT_VERSION_V3}]\n"
        "너는 대사를 쓰는 작가가 아니라 이미 커밋된 현재 한 턴의 의미를 분류하는 평가자다. "
        "이전 대화는 현재 발화의 맥락·사과·반복 여부를 해석하는 데만 사용한다. 누적 점수, "
        "챕터 결과, 다음 약속 성립 여부를 만들지 않는다.\n\n"
        "[OUTPUT: turn-assessment-v1]\n"
        "schemaVersion, impacts(최대 3개), flagCandidates, blockerCandidates, "
        "topicEventCandidates(최대 3개), meaningful만 반환한다. 목표 사건이나 최종 결과 필드는 "
        "만들지 않는다.\n\n"
        "[RELATIONSHIP_EVIDENCE]\n"
        "- impact는 현재 사용자 발화가 캐릭터 관계에 준 영향만 평가한다. 캐릭터가 잘 답한 것을 "
        "사용자 공으로 평가하지 않는다. evidence는 현재 userMessage의 정확한 부분문자열이다.\n"
        + _reason_vocabulary_lines(RelationshipRuleSet.v2())
        + _V3_NEW_REASON_RULES
        + _V3_AXIS_PRIORITY_RULES
        + "- 일상 정보·짧은 수긍·근거 없는 호의는 무변화가 기본이다. 독립된 효과가 명확하지 "
        "않으면 가장 지배적인 impact 하나만 쓴다.\n"
        "- flag 후보는 SHARED_INTEREST_DISCOVERED, NEXT_DATE_PROPOSAL_SUPPORTED만 허용한다. "
        "blocker 후보는 BOUNDARY_VIOLATION, HOSTILITY_UNRESOLVED만 허용한다.\n"
        "- 앞선 갈등 뒤 구체적인 책임 인정과 사과는 제한적 회복이다. 현재 발화가 수습이라면 "
        "해소된 모욕 blocker를 다시 만들지 않는다.\n\n"
        "[TOPIC_EVIDENCE]\n"
        "- CHARACTER/PREFERENCE_DISCLOSED/MUSICAL은 캐릭터가 현재 characterDialogue에서 "
        "뮤지컬을 자신의 취향이나 관람 경험으로 실제 공개했을 때만 만든다.\n"
        "- 사용자의 단독 언급, 단순 추천 질문, 캐릭터의 일반 정보 설명은 이 사건이 아니다.\n"
        "- topic evidence는 characterDialogue의 정확한 부분문자열이어야 한다."
    )
```

컴파일러 배선(ch1): `SplitPromptCompiler.__init__`의 ch1 허용 집합에 `ASSESSOR_PROMPT_VERSION_V3` 추가. 컴파일 분기(첫 만남 policy)에서:

```python
        if self._assessor_prompt_version == ASSESSOR_PROMPT_VERSION_V3:
            assessor_contract_text = _assessor_contract_v3()
            response_schema = TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            matrix_rules = RelationshipRuleSet.v2()
        ...
```

`assessment_current_turn_text(current_pair, prompt_version=..., rules=matrix_rules)`로 전달한다(v1/v2 경로는 `RelationshipRuleSet.bootstrap()` 유지). 구현 시 실제 분기 구조는 파일의 기존 policy 분기(약 line 340~360)를 읽고 그 형태를 따른다.

- [ ] **Step 4: 통과 확인**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q`
Expected: 4 passed

- [ ] **Step 5: 전체 스위트(기존 컴파일 byte-불변 회귀 포함) + 커밋**

Run: `uv run pytest -q && uv run ruff check .`
기존 prompt mirror byte-일치 테스트가 전부 통과해야 한다(v1/v2 렌더 불변의 증명).

```bash
git add src/relationship_quest_chat/domain/prompting/split.py tests/test_assessor_v3_prompt.py
git commit  # feat(prompting): ch1 assessor v3 — rule set 파생 어휘 + 상호성·우선순위 규칙
```

---

### Task 4: ch2 v3 + ch3 v2 프롬프트와 컴파일러 knob

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_assessor_v3_prompt.py` (추가)

**Interfaces:**
- Consumes: Task 3의 헬퍼(`_reason_vocabulary_lines`, `_V3_NEW_REASON_RULES`, `_V3_AXIS_PRIORITY_RULES`)
- Produces: 상수 `FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3 = "first-date-turn-assessor-v3"`, `SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 = "some-date-turn-assessor-v2"`; `_first_date_assessor_contract(assets, version=...)`가 V3를 수용(v2의 장면 운영·감탄 무변화 규칙 유지 + 신규 블록); `_some_date_assessor_contract(version=...)` 버전 파라미터 추가; `SplitPromptCompiler.__init__`에 `some_date_assessor_prompt_version` knob 신설(기본 v1), ch2·ch3 v3/v2 선택 시 응답 스키마 = 각각 `FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2` / `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2`.

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/test_assessor_v3_prompt.py`에 추가)

```python
def test_first_date_v3_keeps_v2_discipline_and_adds_new_vocabulary() -> None:
    from relationship_quest_chat.domain.chapter.contract import first_date_contract
    from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import (
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
        _first_date_assessor_contract,
    )

    assets = load_chapter_assets(first_date_contract().chapter_id)
    text = _first_date_assessor_contract(assets, version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-v3]")
    # v2의 과대 credit 무변화 규칙 2종은 문구 그대로 유지된다.
    assert "장면 운영 질문" in text
    assert "들뜬 감탄이 반복되면" in text
    # 신규 어휘·규칙.
    assert "FLIRTATIOUS_TENSION" in text
    assert "TRUST 축을 우선" in text


def test_some_date_v2_adds_new_vocabulary() -> None:
    from relationship_quest_chat.domain.prompting.split import (
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        _some_date_assessor_contract,
    )

    text = _some_date_assessor_contract(version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2)
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v2]")
    assert "BOUNDARY_RESPECT" in text
    assert "되받" in text


def test_some_date_v1_contract_is_unchanged() -> None:
    from relationship_quest_chat.domain.prompting.split import _some_date_assessor_contract

    text = _some_date_assessor_contract()
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v1]")
    assert "FLIRTATIOUS_TENSION" not in text
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q`
Expected: 새 3개 FAIL — ImportError(`FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3` 없음)

- [ ] **Step 3: 구현**

상수 추가(기존 상수부):

```python
FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3 = "first-date-turn-assessor-v3"
SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 = "some-date-turn-assessor-v2"
```

`_first_date_assessor_contract(assets, version=...)`: 허용 버전에 V3를 추가한다. V3일 때 — v2 discipline 블록(기존 문구 그대로) + `[RELATIONSHIP_EVIDENCE]`의 이유 목록을 `_reason_vocabulary_lines(RelationshipRuleSet.v2())`로 교체 + `_V3_NEW_REASON_RULES` + `_V3_AXIS_PRIORITY_RULES` 삽입. 함수의 기존 v1/v2 문자열 조립을 읽고, v2 분기와 같은 위치에 V3 분기를 추가한다(기존 v1·v2 반환 문자열은 byte-불변).

`_some_date_assessor_contract(version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION)`: 파라미터를 신설하고 v2 분기에서 같은 방식으로 신규 블록을 조립한다(기존 기본 호출 = v1 문자열 불변).

`SplitPromptCompiler.__init__`: `some_date_assessor_prompt_version: str = SOME_DATE_ASSESSOR_PROMPT_VERSION` 파라미터 신설 + 허용 집합 검증({v1, v2}), `first_date_assessor_prompt_version` 허용 집합에 V3 추가. 컴파일 분기(first-date policy·some-date policy)에서 버전에 따라 계약 텍스트·응답 스키마·matrix rules를 선택한다(Task 3의 ch1 분기와 동일 패턴).

- [ ] **Step 4: 통과 확인 + 전체 스위트**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q && uv run pytest -q && uv run ruff check .`

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/prompting/split.py tests/test_assessor_v3_prompt.py
git commit  # feat(prompting): ch2 v3·ch3 v2 assessor — 신규 어휘 확장과 컴파일러 knob
```

---

### Task 5: r5 계보 r5-v2 3종

**Files:**
- Modify: `src/relationship_quest_chat/domain/prompting/split.py`
- Test: `tests/test_assessor_v3_prompt.py` (추가)

**Interfaces:**
- Consumes: Task 3~4의 v3/v2 계약 빌더
- Produces: 상수 `R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2 = "first-meeting-turn-assessor-r5-v2"`, `R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2 = "first-date-turn-assessor-r5-v2"`, `R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 = "some-date-turn-assessor-r5-v2"`; `_r5_assessor_contract(policy_id, assets, *, vocabulary: str = "v2")` — `vocabulary="v3"`이면 본문을 v3 계열 빌더에서 가져오고 r5-v2 버전 문자열로 헤더를 단다. `_r5_prompt_version_for`도 vocabulary를 반영.

주의(이름 주의): `vocabulary` 값 `"v2"`는 **현행 어휘(rule set v1 + 프롬프트 v2 본문)**, `"v3"`은 **신규 어휘(rule set v2 + v3 본문)**를 뜻한다 — 프롬프트 버전 숫자와 rule set 숫자가 어긋나는 지점이므로 docstring에 명시한다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
def test_r5_assessor_v3_vocabulary_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.domain.chapter.contract import first_date_contract
    from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets(first_date_contract().chapter_id)
    text, schema = _r5_assessor_contract("first-date-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v2]")
    assert "FLIRTATIOUS_TENSION" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" in codes


def test_r5_assessor_default_vocabulary_is_unchanged() -> None:
    from relationship_quest_chat.domain.chapter.contract import first_date_contract
    from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets(first_date_contract().chapter_id)
    text, schema = _r5_assessor_contract("first-date-v1", assets)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v1]")
    assert "FLIRTATIOUS_TENSION" not in text
```

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q`
Expected: 새 2개 FAIL — TypeError (`vocabulary` 인자 없음)

- [ ] **Step 3: 구현**

상수 3종 추가. `_r5_assessor_contract`에 `vocabulary: str = "v2"` 키워드 인자 추가:

```python
def _r5_assessor_contract(
    policy_id: str,
    assets: ChapterPromptAssets,
    *,
    vocabulary: str = "v2",
) -> tuple[str, dict[str, Any]]:
    """r5 header over the shared assessor body.

    vocabulary="v2" keeps the current wire (rule-set v1 bodies, r5-v1 names).
    vocabulary="v3" swaps in the rebalanced bodies (rule-set v2) and MUST mint the
    r5-v2 name — one prompt version string always names exactly one wire.
    """
    if vocabulary not in {"v2", "v3"}:
        raise ValueError(f"unsupported assessor vocabulary: {vocabulary}")
    ...
```

분기: `vocabulary == "v3"`이면 policy별로 `_assessor_contract_v3()` / `_first_date_assessor_contract(assets, version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3)` / `_some_date_assessor_contract(version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2)` 본문 + 스키마는 `TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2`(ch2는 `FIRST_DATE_..._VOCAB_V2`) + 버전 문자열은 R5 `*_V2` 상수. `_r5_prompt_version_for(policy_id, kind="assessment")`에 vocabulary 전달 경로를 추가하거나, `_r5_assessor_contract`가 직접 R5 V2 상수를 사용한다(기존 함수 구조를 읽고 침습이 적은 쪽 선택 — 기존 v1 이름 반환 경로는 불변).

r5 컴파일 경로(약 line 585)의 `_r5_assessor_contract(...)` 호출부에 vocabulary 전달을 추가한다 — 컴파일러의 새 knob(`assessor_vocabulary: str = "v2"`, `SplitPromptCompiler.__init__`)에서 내려받는다.

- [ ] **Step 4: 통과 확인 + 전체 스위트**

Run: `uv run pytest tests/test_assessor_v3_prompt.py -q && uv run pytest -q && uv run ruff check .`

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/domain/prompting/split.py tests/test_assessor_v3_prompt.py
git commit  # feat(prompting): r5 assessor r5-v2 3종 — vocabulary knob으로 v3 본문 선택
```

---

### Task 6: 엔진·validator 배선 — vocabulary 짝 강제

**Files:**
- Modify: `src/relationship_quest_chat/application/split_runtime.py` (ctor)
- Modify: `src/relationship_quest_chat/application/split_generation.py` (validator 기본 생성부)
- Test: `tests/test_assessor_vocab_v2_wiring.py` (신규)

**Interfaces:**
- Consumes: `RelationshipRuleSet.v2()`, `TurnAssessmentValidator(rules)` (기존 주입 지원), `RelationshipEngine(rules)` (기존 주입 지원)
- Produces: `SplitChapterRuntime.__init__(self, *, relationship_rules: RelationshipRuleSet | None = None)` — 엔진에 전달. `SplitModelPipeline`은 기존 `assessment_validator` 주입으로 충분(신규 코드 없음, 호출부가 `TurnAssessmentValidator(RelationshipRuleSet.v2())`를 넘긴다).

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from __future__ import annotations

import pytest

from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.split_contracts import TurnAssessmentValidator


def _assessment_payload(reason_code: str) -> dict:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [
            {
                "axis": "ATTRACTION",
                "direction": "UP",
                "magnitude": "MEDIUM",
                "reasonCode": reason_code,
                "evidence": "오늘 반짝이던 얘기",
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }


def test_v2_rules_validator_accepts_new_reason_code() -> None:
    validator = TurnAssessmentValidator(RelationshipRuleSet.v2())
    assessment = validator.validate(
        _assessment_payload("SINCERE_COMPLIMENT"),
        user_message="오늘 반짝이던 얘기 너무 좋았어요",
        character_dialogue="감사해요, 그렇게 말해주시니 기분 좋네요.",
    )
    assert assessment is not None


def test_default_validator_rejects_new_reason_code() -> None:
    from relationship_quest_chat.domain.split_contracts import SplitContractViolation

    validator = TurnAssessmentValidator()
    with pytest.raises(SplitContractViolation):
        validator.validate(
            _assessment_payload("SINCERE_COMPLIMENT"),
            user_message="오늘 반짝이던 얘기 너무 좋았어요",
            character_dialogue="감사해요.",
        )


def test_runtime_accepts_relationship_rules_injection() -> None:
    runtime = SplitChapterRuntime(relationship_rules=RelationshipRuleSet.v2())
    assert runtime is not None
```

주의: `SplitContractViolation`은 split_contracts의 실제 예외 클래스명을 먼저 확인하고(파일 상단 예외 정의) 다르면 테스트의 임포트를 실제 이름으로 맞춘다. evidence 부분문자열 규칙 때문에 `user_message`가 evidence를 포함해야 한다(위 payload처럼).

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_vocab_v2_wiring.py -q`
Expected: `test_runtime_accepts_relationship_rules_injection` FAIL — TypeError(예상치 못한 키워드 인자). validator 2개 테스트는 기존 주입 지원으로 이미 통과할 수 있다 — 그 경우 그 둘은 회귀 고정으로 유지한다.

- [ ] **Step 3: 구현**

`split_runtime.py`:

```python
    def __init__(self, *, relationship_rules: RelationshipRuleSet | None = None) -> None:
        self._relationship_engine = RelationshipEngine(relationship_rules)
        self._topic_engine = TopicEventEngine()
        self._objective_engine = ObjectiveEventEngine()
        self._settlement_judge = ChapterSettlementJudge()
```

`RelationshipRuleSet` 임포트를 추가한다. `SplitChapterRuntime()` 기존 호출부는 무인자 그대로 동작한다(기본 None → bootstrap).

- [ ] **Step 4: 통과 확인 + 전체 스위트**

Run: `uv run pytest tests/test_assessor_vocab_v2_wiring.py -q && uv run pytest -q && uv run ruff check .`

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/application/split_runtime.py tests/test_assessor_vocab_v2_wiring.py
git commit  # feat(runtime): relationship rules 주입 — v3 어휘의 엔진 짝 배선
```

---

### Task 7: 러너 CLI `--assessor-vocabulary` + r5 candidate arm 스레딩

**Files:**
- Modify: `src/relationship_quest_chat/evaluation/cli.py` (run-split-chapter-live·run-first-date-live·run-some-date-live 서브파서와 `_chapter_arm_summary`/`_r5_chapter_arm_context` 경로)
- Modify: `src/relationship_quest_chat/evaluation/split_chapter_live.py`(및 ch2·ch3 러너가 pipeline/runtime을 만드는 지점 — `EvaluationArmRuntimeContext` 인접)
- Test: `tests/test_assessor_vocabulary_cli.py` (신규)

**Interfaces:**
- Consumes: Task 3~6의 knob들(`SplitPromptCompiler(assessor_vocabulary=...)`, `SplitChapterRuntime(relationship_rules=...)`, `TurnAssessmentValidator(rules)`)
- Produces: 세 live 커맨드의 `--assessor-vocabulary {v2,v3}`(기본 v2). `v3`이면 — candidate arm은 r5-v2 assessor 버전·vocab-v2 스키마·rules v2 validator·rules v2 runtime으로 일괄 전환되고, dry-run JSON에 `"assessorVocabulary"`와 교체된 promptVersions가 노출된다. baseline arm + `--assessor-vocabulary v3`은 legacy v3 버전 문자열을 쓴다.

- [ ] **Step 1: 실패하는 테스트 작성**

```python
from __future__ import annotations

import argparse

from relationship_quest_chat.evaluation.cli import _chapter_arm_summary


def _args(arm: str, vocabulary: str) -> argparse.Namespace:
    return argparse.Namespace(
        arm=arm,
        prompt_label="persona-r5-evaluation-candidate",
        assessor_vocabulary=vocabulary,
    )


def test_candidate_arm_v3_swaps_assessor_prompt_to_r5_v2() -> None:
    summary, context = _chapter_arm_summary(
        _args("candidate", "v3"),
        chapter_id="FIRST_DATE_MUSICAL",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-date-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["assessorVocabulary"] == "v3"
    assert summary["promptVersions"]["ASSESSOR"] == "first-date-turn-assessor-r5-v2"
    assert context is not None


def test_candidate_arm_default_vocabulary_keeps_r5_v1() -> None:
    summary, _ = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id="FIRST_DATE_MUSICAL",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-date-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["assessorVocabulary"] == "v2"
    assert summary["promptVersions"]["ASSESSOR"] == "first-date-turn-assessor-r5-v1"
```

주의: `_chapter_arm_summary`의 실제 반환 구조(`promptVersions` dict 구성)는 `_r5_chapter_arm_context`가 만든다 — 구현 전에 그 함수와 `EvaluationArmRuntimeContext`(split_chapter_live.py:147 부근)를 읽고, 테스트의 기대 키를 실제 구조에 맞춘 뒤 RED를 확인한다. 핵심 불변식은 두 가지다: ① vocabulary가 summary에 노출된다, ② v3 선택 시 ASSESSOR 버전 문자열이 r5-v2로 바뀐다.

- [ ] **Step 2: 실패 확인**

Run: `uv run pytest tests/test_assessor_vocabulary_cli.py -q`
Expected: FAIL — `assessorVocabulary` 키 없음(AttributeError/KeyError)

- [ ] **Step 3: 구현**

1. 세 서브파서에 `--assessor-vocabulary`, choices `("v2", "v3")`, default `"v2"` 추가.
2. `_chapter_arm_summary`: `vocabulary = getattr(args, "assessor_vocabulary", "v2")`를 읽어 summary에 `"assessorVocabulary": vocabulary` 추가. candidate 분기에서 `_r5_chapter_arm_context(..., assessor_vocabulary=vocabulary)`로 전달, baseline 분기에서는 v3 선택 시 해당 챕터의 legacy v3 버전 문자열로 promptVersions의 ASSESSOR를 교체.
3. `_r5_chapter_arm_context`와 `EvaluationArmRuntimeContext`에 vocabulary 필드를 관통시켜, 러너가 pipeline을 만들 때 `SplitPromptCompiler(assessor_vocabulary=...)`(r5 경로)·`TurnAssessmentValidator(RelationshipRuleSet.v2())`·`SplitChapterRuntime(relationship_rules=RelationshipRuleSet.v2())`를 구성하게 한다. v2(기본)면 기존 경로 그대로다.
4. dry-run JSON은 `_run_*_live`의 기존 `**arm_summary` 전개로 자동 노출된다.

- [ ] **Step 4: 통과 확인 + dry-run 실연**

Run: `uv run pytest tests/test_assessor_vocabulary_cli.py -q && uv run pytest -q && uv run ruff check .`

수동 확인(제공자 호출 없음):

```bash
uv run relationship-quest-eval run-first-date-live \
  --dataset data/evaluation/core-first-date-golden-v0.2.0 \
  --scenario-id first_date_select_and_confirm_pass_01 \
  --arm candidate --assessor-vocabulary v3
```

Expected: dry-run JSON에 `"assessorVocabulary": "v3"`과 `first-date-turn-assessor-r5-v2`.

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/evaluation/cli.py src/relationship_quest_chat/evaluation/split_chapter_live.py tests/test_assessor_vocabulary_cli.py
git commit  # feat(evaluation): --assessor-vocabulary knob — v3 후보 arm 일괄 스레딩
```

---

### Task 8: Langfuse mirror 정의의 v3 수용 + 최종 검증

**Files:**
- Modify: `src/relationship_quest_chat/adapters/observability/langfuse_split_prompt.py`(허용 버전 집합), `langfuse_first_date_prompt.py`, `langfuse_some_date_prompt.py`, `langfuse_modular_prompt.py`(r5-v2)
- Test: 기존 mirror 컴파일 byte-일치 테스트 파일에 v3 케이스 추가(파일명은 저장소에서 `grep -rl "build_repository_split_prompt_definitions" tests/`로 확인)

**Interfaces:**
- Consumes: Task 3~5의 버전 상수와 계약 빌더
- Produces: 각 builder가 v3(r5는 r5-v2) 버전 문자열을 허용하고, 그 정의의 컴파일 결과가 로컬 컴파일러 출력과 byte-일치. 원격 sync 실행은 이 계획 밖(A/B 실행 단계에서 candidate label로 수행).

- [ ] **Step 1: 실패하는 테스트 작성**

기존 mirror 테스트 파일의 패턴을 그대로 따라 v3 케이스를 추가한다. 예(실제 함수 시그니처는 파일에서 확인해 맞춘다):

```python
def test_split_prompt_definitions_accept_assessor_v3() -> None:
    from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
        build_repository_split_prompt_definitions,
    )
    from relationship_quest_chat.domain.prompting.split import ASSESSOR_PROMPT_VERSION_V3

    definitions = build_repository_split_prompt_definitions(
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    assessor = [d for d in definitions if "assessor" in str(d.config.get("promptVersion", d.config)).lower() or "ASSESSOR" in str(d)]
    assert assessor, "assessor definition must exist"
```

위는 골격이다 — Step 1에서 기존 테스트 파일의 실제 assertion 패턴(컴파일 byte-일치 비교)을 읽고 같은 형태로 작성한 뒤 RED를 확인한다. 최소 불변식: v3 버전 문자열로 정의 빌드가 예외 없이 되고, 정의에 담긴 프롬프트 텍스트에 `FLIRTATIOUS_TENSION`이 있다.

- [ ] **Step 2: 실패 확인**

Expected: FAIL — 허용 집합 검증(`unsupported assessor prompt version`)에서 ValueError

- [ ] **Step 3: 구현**

각 builder의 허용 버전 집합(예: langfuse_split_prompt.py:372 부근 `if assessor_prompt_version not in {...}`)에 신규 버전 상수를 추가한다. 본문 조립은 컴파일러/계약 빌더를 재사용하므로 추가 텍스트 작업은 없다. modular(r5) builder는 `vocabulary` 또는 r5-v2 버전 수용 경로를 같은 방식으로 연다.

- [ ] **Step 4: 통과 확인 + 최종 전체 검증**

Run: `uv run pytest -q && uv run ruff check .`
Expected: 전체 green (기존 mirror byte-일치 테스트 포함).

- [ ] **Step 5: 커밋**

```bash
git add src/relationship_quest_chat/adapters/observability/ tests/
git commit  # feat(observability): v3 assessor mirror 정의 수용 — candidate label sync 준비
```

---

## 계획 밖 (A/B 실행 단계 — 별도 승인)

0. **(최종 리뷰 park, A/B 첫 작업 — 필수 선행)** `--execute` + v3의 managed-prompt
   binding 해석 배선: `_chapter_prompt_bindings`가 `plan.display_assessor_version`
   (ch1/ch2/ch3 baseline)과 `vocabulary`(candidate `resolve_all`)를 받도록 스레딩하고,
   run 기록의 assessor 버전 provenance를 resolved 값으로 교체, sync 커맨드에 신버전
   플래그 추가. 현재는 원격 sync 부재로 도달 불가 경로라 병합은 막지 않으나 38판 A/B
   전에 반드시 배선(2026-08-11 최종 리뷰 Important #1의 park ruling).
1. candidate label(`split-assessor-v3-candidate` 계열)로 원격 prompt sync + 왕복 검증.
2. baseline 보충 12판(r5 HOLD/FAIL) + 후보 38판 live — dry-run 예산 합산 후 실행 직전 승인(스펙 §5, ch1 baseline 선택 포함).
3. 자유 플레이 표적 검증(기류 어휘 발화)과 사람 리뷰 캘리브레이션 — 승격 게이트.
