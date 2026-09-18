"""어휘 v3(22종) — SDD 09 §4 표를 코드로 고정한다.

v2의 13종은 앞자리에 바이트 동일하게 남고, 신규 9종의 극성·최대 크기·허용 축이 표와
한 글자도 어긋나면 안 된다. 긍정 코드는 전부 CATEGORY_OF가 덮어야 한다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.affinity import (
    CATEGORY_OF,
    AffinityCategory,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import Magnitude, RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

_AXES = RelationshipAxis
_POSITIVE = ReasonPolarity.POSITIVE
_NEGATIVE = ReasonPolarity.NEGATIVE

# SDD 09 §4 표 그대로. 순서도 표 순서다.
_NEW_CODES: tuple[tuple[str, ReasonPolarity, Magnitude, set[RelationshipAxis]], ...] = (
    ("REMEMBERED_DETAIL", _POSITIVE, Magnitude.MEDIUM, {_AXES.FAMILIARITY, _AXES.TRUST}),
    ("CONSIDERATE_GESTURE", _POSITIVE, Magnitude.MEDIUM, {_AXES.TRUST, _AXES.COMFORT}),
    ("OWN_WORLD", _POSITIVE, Magnitude.MEDIUM, {_AXES.FAMILIARITY, _AXES.ATTRACTION}),
    ("CONFIDENT_STANCE", _POSITIVE, Magnitude.MEDIUM, {_AXES.ATTRACTION}),
    ("CLEAR_INTEREST", _POSITIVE, Magnitude.MEDIUM, {_AXES.ATTRACTION}),
    ("SELF_ABSORBED", _NEGATIVE, Magnitude.MEDIUM, {_AXES.FAMILIARITY, _AXES.COMFORT}),
    ("RUSHED_INTIMACY", _NEGATIVE, Magnitude.MEDIUM, {_AXES.COMFORT, _AXES.TRUST}),
    ("DISMISSIVE", _NEGATIVE, Magnitude.MEDIUM, {_AXES.TRUST, _AXES.COMFORT}),
    ("INCONSISTENT", _NEGATIVE, Magnitude.SMALL, {_AXES.TRUST}),
)


def test_v3_keeps_v2_rules_byte_identical() -> None:
    v2 = RelationshipRuleSet.v2()
    v3 = RelationshipRuleSet.v3()

    assert v3.version == "core-relationship-rules-v3"
    assert v3.reason_rules[: len(v2.reason_rules)] == v2.reason_rules
    # v2의 나머지 손잡이(최근 턴 창·축 상한)도 그대로여야 축 엔진이 흔들리지 않는다.
    assert (v3.recent_turn_window, v3.per_axis_turn_cap) == (
        v2.recent_turn_window,
        v2.per_axis_turn_cap,
    )


def test_v3_adds_nine_codes_with_sdd_axes() -> None:
    v2 = RelationshipRuleSet.v2()
    v3 = RelationshipRuleSet.v3()

    assert len(v3.reason_rules) == 22
    added = v3.reason_rules[len(v2.reason_rules) :]
    assert tuple(rule.code for rule in added) == tuple(code for code, *_ in _NEW_CODES)
    for rule, (code, polarity, magnitude, allowed) in zip(added, _NEW_CODES, strict=True):
        assert rule.polarity is polarity, code
        assert rule.max_magnitude is magnitude, code
        assert rule.allowed_axes == frozenset(allowed), code
        assert rule.weight_basis_points == 10_000, code


def test_v2_does_not_know_v3_codes() -> None:
    with pytest.raises(RelationshipRuleViolation):
        RelationshipRuleSet.v2().reason("REMEMBERED_DETAIL")


def test_for_version_pins_relationship_rules_v3() -> None:
    assert RelationshipRuleSet.for_version("relationship-rules-v3") == RelationshipRuleSet.v3()
    # 규칙표 자신의 이름은 여전히 핀으로 받지 않는다.
    with pytest.raises(RelationshipRuleViolation):
        RelationshipRuleSet.for_version("core-relationship-rules-v3")


def test_category_of_covers_every_positive_code() -> None:
    positive = {
        rule.code
        for rule in RelationshipRuleSet.v3().reason_rules
        if rule.polarity is ReasonPolarity.POSITIVE
    }

    assert set(CATEGORY_OF) == positive
    assert CATEGORY_OF["REMEMBERED_DETAIL"] is AffinityCategory.INTEREST
    assert CATEGORY_OF["CONSIDERATE_GESTURE"] is AffinityCategory.CARE
    assert CATEGORY_OF["OWN_WORLD"] is AffinityCategory.CHARM
    assert CATEGORY_OF["CONFIDENT_STANCE"] is AffinityCategory.CHARM
    assert CATEGORY_OF["CLEAR_INTEREST"] is AffinityCategory.CERTAINTY


def test_every_negative_code_has_a_penalty() -> None:
    negative = {
        rule.code
        for rule in RelationshipRuleSet.v3().reason_rules
        if rule.polarity is ReasonPolarity.NEGATIVE
    }

    assert negative == set(AffinityRules.v1().penalty_by_code)
