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
