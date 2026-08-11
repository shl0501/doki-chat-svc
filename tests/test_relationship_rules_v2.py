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
