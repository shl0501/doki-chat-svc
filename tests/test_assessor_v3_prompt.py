from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_PROMPT_VERSION_V2,
    ASSESSOR_PROMPT_VERSION_V3,
    _assessor_contract_v3,
    _reason_axis_matrix,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.content_contracts import chapter_content, split_compiler

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# v2 프롬프트가 렌더하는 매트릭스의 첫 줄(직접 스냅샷) — 파라미터화 후에도 v1 rule set
# 렌더 결과가 byte-불변임을 고정한다.
_V1_MATRIX_FIRST_LINE = (
    "- SHARED_INTEREST: UP, 축은 FAMILIARITY|COMFORT|ATTRACTION만 허용, 최대 MEDIUM. "
    "금지 축: TRUST."
)


_REASON_AXIS_MATRIX_INTRO = chapter_content(
    "han-seoyun", "FIRST_MEETING_CAFE"
).prompt_frame.assessment.reason_axis_matrix_intro


def test_matrix_renders_v1_rule_set_byte_identically() -> None:
    matrix = _reason_axis_matrix(RelationshipRuleSet.bootstrap(), intro=_REASON_AXIS_MATRIX_INTRO)
    assert matrix.splitlines()[2] == _V1_MATRIX_FIRST_LINE
    assert "FLIRTATIOUS_TENSION" not in matrix


def test_matrix_renders_v2_rule_set_with_new_codes() -> None:
    matrix = _reason_axis_matrix(RelationshipRuleSet.v2(), intro=_REASON_AXIS_MATRIX_INTRO)
    assert "FLIRTATIOUS_TENSION" in matrix
    assert "DISENGAGED_RESPONSE" in matrix


def test_v3_contract_carries_new_vocabulary_and_rules() -> None:
    text = _assessor_contract_v3()
    assert text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-v3]")
    # 파생 "이유 목록"(_reason_vocabulary_lines(RelationshipRuleSet.v2())) 자체가 실제로
    # 본문에 포함됐는지 판별한다. 아래 신규 사유 5개·상호성·우선순위 규칙 assertion만으로는
    # 이 파생 호출이 누락돼도 여전히 통과한다 — 신규 5개 코드와 "되받"/"직전 턴"/
    # "TRUST 축을 우선"은 전부 _V3_NEW_REASON_RULES·_V3_AXIS_PRIORITY_RULES 산문에만 있어도
    # 나온다. "이유와 최대 크기"는 _reason_vocabulary_lines()가 항상 붙이는 고정 라벨이고,
    # THOUGHTFUL_PROPOSAL은 v1 전용 코드로 이 산문 블록 어디에도 등장하지 않아(직접 확인:
    # SHARED_INTEREST는 산문의 "SHARED_INTEREST_DISCOVERED" flag 후보 문구에 부분문자열로도
    # 걸리므로 판별력이 없다 — 대신 THOUGHTFUL_PROPOSAL을 쓴다) 파생 목록에서만 올 수 있다.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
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


def test_first_date_v3_keeps_v2_discipline_and_adds_new_vocabulary() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import (
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
        _first_date_assessor_contract,
    )

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text = _first_date_assessor_contract(assets, version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-v3]")
    # v2의 과대 credit 무변화 규칙 2종은 문구 그대로 유지된다.
    assert "장면 운영 질문" in text
    assert "들뜬 감탄이 반복되면" in text
    # 신규 어휘·규칙. FLIRTATIOUS_TENSION/"TRUST 축을 우선"만으로는 판별력이 없다 — 둘 다
    # _V3_NEW_REASON_RULES/_V3_AXIS_PRIORITY_RULES 산문에만 있어도 나온다(Task 3 리뷰에서
    # 발견된 함정과 동일 클래스). "이유와 최대 크기"(파생 헬퍼의 고정 라벨)와
    # THOUGHTFUL_PROPOSAL(v1 전용 코드로 산문 어디에도 없음 — SHARED_INTEREST는
    # "SHARED_INTEREST_DISCOVERED" flag 후보 문구와 겹쳐 판별력이 없다)로
    # `_reason_vocabulary_lines(RelationshipRuleSet.v2())` 호출 자체가 실제로 일어났는지
    # 판별한다.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "FLIRTATIOUS_TENSION" in text
    assert "TRUST 축을 우선" in text


def test_some_date_v2_adds_new_vocabulary() -> None:
    from relationship_quest_chat.domain.prompting.split import (
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        _some_date_assessor_contract,
    )

    text = _some_date_assessor_contract(version=SOME_DATE_ASSESSOR_PROMPT_VERSION_V2)
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v2]")
    # 파생 이유 목록 호출 자체의 판별자(근거는 ch2 v3 테스트와 동일).
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "BOUNDARY_RESPECT" in text
    assert "되받" in text


def test_some_date_v1_contract_is_unchanged() -> None:
    from relationship_quest_chat.domain.prompting.split import _some_date_assessor_contract

    text = _some_date_assessor_contract()
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-v1]")
    assert "FLIRTATIOUS_TENSION" not in text


# ---------------------------------------------------------------------------
# Task 5 — r5 lineage: `_r5_assessor_contract(policy_id, assets, *, vocabulary=...)`
#
# `vocabulary="v2"` (default) is the CURRENT wire: rule-set v1 reason vocabulary, the
# v2-era prompt bodies, r5-v1 names — byte-unchanged from before this knob existed.
# `vocabulary="v3"` is the REBALANCED wire: rule-set v2, v3-family bodies, r5-v2 names.
# The vocabulary label and the prompt-version/rule-set numbers deliberately do not line
# up (see `_r5_assessor_contract` docstring) — tests below spell out the actual string
# each time rather than relying on the label to "look right".
# ---------------------------------------------------------------------------


def test_r5_assessor_v3_vocabulary_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text, schema = _r5_assessor_contract("first-date-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v2]")
    assert "FLIRTATIOUS_TENSION" in text
    # Discriminating (Task 3/4 review lesson): "FLIRTATIOUS_TENSION"/"TRUST 축을 우선"
    # alone can pass even if `_reason_vocabulary_lines(RelationshipRuleSet.v2())` never
    # ran, because _V3_NEW_REASON_RULES/_V3_AXIS_PRIORITY_RULES prose also contains them.
    # "이유와 최대 크기" is the derived helper's fixed label and THOUGHTFUL_PROPOSAL is a
    # v1-only code absent from that prose, so both only appear if the derived call fired.
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" in codes


def test_r5_assessor_default_vocabulary_is_unchanged() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    text, schema = _r5_assessor_contract("first-date-v1", assets)
    assert text.startswith("[TURN_ASSESSOR: first-date-turn-assessor-r5-v1]")
    assert "FLIRTATIOUS_TENSION" not in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" not in codes


def test_r5_assessor_v3_vocabulary_first_meeting_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets(first_meeting_contract().chapter_id)
    text, schema = _r5_assessor_contract("first-meeting-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-r5-v2]")
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "FLIRTATIOUS_TENSION" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "FLIRTATIOUS_TENSION" in codes

    default_text, default_schema = _r5_assessor_contract("first-meeting-v1", assets)
    assert default_text.startswith("[TURN_ASSESSOR: first-meeting-turn-assessor-r5-v1]")
    assert "FLIRTATIOUS_TENSION" not in default_text
    default_codes = default_schema["properties"]["impacts"]["items"]["properties"][
        "reasonCode"
    ]["enum"]
    assert "FLIRTATIOUS_TENSION" not in default_codes


def test_r5_assessor_v3_vocabulary_some_date_gets_r5_v2_version_string() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets("SOME_DATE_YAJANG")
    text, schema = _r5_assessor_contract("some-date-v1", assets, vocabulary="v3")
    assert text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-r5-v2]")
    assert "이유와 최대 크기" in text
    assert "THOUGHTFUL_PROPOSAL" in text
    assert "BOUNDARY_RESPECT" in text
    codes = schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    assert "BOUNDARY_RESPECT" in codes

    default_text, default_schema = _r5_assessor_contract("some-date-v1", assets)
    assert default_text.startswith("[TURN_ASSESSOR: some-date-turn-assessor-r5-v1]")
    assert "BOUNDARY_RESPECT" not in default_text
    default_codes = default_schema["properties"]["impacts"]["items"]["properties"][
        "reasonCode"
    ]["enum"]
    assert "BOUNDARY_RESPECT" not in default_codes


def test_r5_assessor_contract_rejects_unknown_vocabulary() -> None:
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract

    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    with pytest.raises(ValueError, match="unsupported assessor vocabulary"):
        _r5_assessor_contract("first-date-v1", assets, vocabulary="bogus")


def test_split_prompt_compiler_rejects_unknown_assessor_vocabulary() -> None:

    with pytest.raises(ValueError, match="unsupported assessor vocabulary"):
        split_compiler(assessor_vocabulary="bogus")


def test_compile_assessment_r5_vocabulary_v3_wires_matrix_schema_and_version_together() -> None:
    """Compiler-level wiring, not just the leaf `_r5_assessor_contract` helper.

    This closes a coupling gap this task's own change could silently reintroduce: the
    r5 compile path derives `prompt_version` for the compiled-prompt metadata via a
    *separate* call to `_r5_prompt_version_for`, not from `_r5_assessor_contract`'s
    return value. If that second call site didn't also receive `vocabulary`,
    `compiled.prompt_version` would keep reporting r5-v1 while the actual body/schema
    were already the v3-vocabulary ones — exactly the "one version string must name
    exactly one wire" break the design explicitly warns against.

    The discriminating arm is the never-repointed `first-date-musical-r5-v2` bundle
    revision (assessorVocabulary "v2", 8-code, `first-date-turn-assessor-r5-v1`),
    loaded explicitly rather than through the pointer. Comparing against a second
    compile of the *pointer-current* bundle with an explicit `assessor_vocabulary="v3"`
    override would be a tautology after the 2026-08-16 promotion moved the pointer to
    the v3 bundle: the no-override default already resolves to v3, so the override
    would name the same wire the default already compiles (byte-identical prompt hash,
    proving nothing). Loading the old revision by name keeps this test able to catch a
    real regression in `_r5_prompt_version_for` / `_assessment_response_schema` wiring.
    """
    from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.adapters.content.local_registries import (
        LocalPersonaRegistry,
        LocalRelationshipProfileRegistry,
    )
    from relationship_quest_chat.domain.chapter.contract import first_date_contract
    from relationship_quest_chat.domain.chapter.transcript import (
        NO_CARRYOVER_EVALUATION_POLICY,
    )
    from relationship_quest_chat.domain.content.resolvers import resolve_split_prompt_bundle
    from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
    from relationship_quest_chat.domain.prompting.split import (
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
        R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
        AssessmentPromptInput,
    )

    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve("han-seoyun-first-date-r1")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    contract = first_date_contract(assets=assets)
    prompt_input = AssessmentPromptInput(
        chapter_id=contract.chapter_id,
        scene_key=contract.scene_key,
        meeting_context=None,
        history=(),
        current_user_message="그렇게 눈이 마주치니까 갑자기 심장이 두근거려요.",
        character_dialogue="그런 말을 들으니 저도 괜히 두근거리네요.",
    )
    common = {
        "persona": persona,
        "relationship_profile": profile,
        "contract": contract,
        "assets": assets,
        "prompt_input": prompt_input,
        # No prior chapter transcript needed for this compile-path wiring check.
        "carryover_policy": NO_CARRYOVER_EVALUATION_POLICY,
    }

    default_compiled = split_compiler("han-seoyun", "FIRST_DATE_MUSICAL").compile_assessment(
        **common
    )
    old_bundle = resolve_split_prompt_bundle(
        FileContentSource(PROJECT_ROOT / "data"), "first-date-musical-r5-v2"
    )
    old_compiled = split_compiler(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        bundle=old_bundle,
        chapter_definition=None,
    ).compile_assessment(**common)

    default_wire = "\n".join(message.content for message in default_compiled.messages)
    old_wire = "\n".join(message.content for message in old_compiled.messages)

    # Content promotion (13-code vocabulary, r5-v2): the pointer-current bundle's own
    # `assessorVocabulary` is "v3", so the no-override default compiles the
    # v3-vocabulary body/schema/matrix.
    assert default_compiled.prompt_version == R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    assert "FLIRTATIOUS_TENSION" in default_wire
    assert default_compiled.response_schema is FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
    # The near-output matrix (not just the static contract prose) must also carry the
    # rebalanced rule set: `assessment_current_turn_text` must receive
    # `RelationshipRuleSet.v2()` for the pointer-current (v3-vocabulary) bundle.
    assert "[REASON_AXIS_MATRIX]" in default_compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in default_compiled.messages[-1].content

    # Old revision (8-code vocabulary, r5-v1): the never-repointed
    # `first-date-musical-r5-v2` bundle still compiles its own coherent wire — body,
    # promptVersion, schema and matrix all agree with the bundle's authored
    # `assessorVocabulary: "v2"`, unaffected by where the pointer now sits.
    assert old_compiled.prompt_version == R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION
    assert "FLIRTATIOUS_TENSION" not in old_wire
    assert old_compiled.response_schema is FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA

    # One version string must always name exactly one wire, so the pointer-current
    # (v3) and old (v2) revisions must compile to different prompts.
    assert default_compiled.prompt_hash != old_compiled.prompt_hash
