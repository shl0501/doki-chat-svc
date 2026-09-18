"""`RelationshipRuleSet.for_version` — 번들·run pin의 발행 문자열을 규칙표로 푼다.

번들 `assessment.relationshipRuleSetVersion`과 run pin `validator_rule_set_version`은
`relationship-rules-v1|v2|v3`이고, 규칙표 자체의 `version`은 `core-relationship-rules-v1|v2|v3`다.
두 이름 체계를 잇는 곳은 이 resolver 하나뿐이어야 한다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet


def test_for_version_maps_published_v1_to_bootstrap() -> None:
    rules = RelationshipRuleSet.for_version("relationship-rules-v1")
    assert rules == RelationshipRuleSet.bootstrap()
    assert rules.version == "core-relationship-rules-v1"
    assert len(rules.reason_rules) == 8


def test_for_version_maps_published_v2_to_thirteen_codes() -> None:
    rules = RelationshipRuleSet.for_version("relationship-rules-v2")
    assert rules == RelationshipRuleSet.v2()
    assert rules.version == "core-relationship-rules-v2"
    codes = {rule.code for rule in rules.reason_rules}
    assert len(codes) == 13
    assert {"AWKWARD_OVERSTEP", "DISENGAGED_RESPONSE", "PRESSURE_OR_HOSTILITY"} <= codes


def test_for_version_maps_published_v3_to_twenty_two_codes() -> None:
    rules = RelationshipRuleSet.for_version("relationship-rules-v3")
    assert rules == RelationshipRuleSet.v3()
    assert rules.version == "core-relationship-rules-v3"
    codes = {rule.code for rule in rules.reason_rules}
    assert len(codes) == 22
    assert {"REMEMBERED_DETAIL", "CLEAR_INTEREST", "INCONSISTENT"} <= codes


@pytest.mark.parametrize(
    "version",
    [
        "core-relationship-rules-v1",
        "core-relationship-rules-v2",
        "core-relationship-rules-v3",
        "relationship-rules-v4",
        "",
        "v2",
    ],
)
def test_for_version_rejects_internal_or_unknown_names(version: str) -> None:
    with pytest.raises(RelationshipRuleViolation, match="rule set version"):
        RelationshipRuleSet.for_version(version)
