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
    ruleset = RelationshipRuleSet.bootstrap()
    schema = turn_assessment_json_schema_for(ruleset)
    assert _reason_enum(schema) == [rule.code for rule in ruleset.reason_rules]
