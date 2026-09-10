from __future__ import annotations

import copy

from relationship_quest_chat.domain.chapter_output_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    turn_assessment_json_schema_for,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

# Capture legacyv1 constants' state after imports complete but before tests run.
# These snapshots prove that schema-generation (deepcopy) didn't corrupt the originals.
_V1_SNAPSHOT = copy.deepcopy(TURN_ASSESSMENT_JSON_SCHEMA)
_FIRST_DATE_V1_SNAPSHOT = copy.deepcopy(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA)


def _reason_enum(schema: dict) -> list[str]:
    return schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]


def test_vocab_v2_schema_lists_all_thirteen_codes() -> None:
    codes = _reason_enum(TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2)
    assert len(codes) == len(RelationshipRuleSet.v2().reason_rules)
    for new in (
        "SINCERE_COMPLIMENT",
        "FLIRTATIOUS_TENSION",
        "BOUNDARY_RESPECT",
        "AWKWARD_OVERSTEP",
        "DISENGAGED_RESPONSE",
    ):
        assert new in codes


def test_legacy_ch1_schema_object_is_untouched() -> None:
    """Proves TURN_ASSESSMENT_JSON_SCHEMA (ch1 v1 legacy) stays byte-frozen.

    The snapshot alone would be insufficient: if deepcopy were ever removed from
    turn_assessment_json_schema_for(), the snapshot would capture the already-
    corrupted state and == would pass trivially. Only a hardcoded assertion against
    the immutable v1 vocabulary can discriminate — if mutation occurred, the enum
    would have 13 codes instead of 8, and this assertion would fail.
    """
    # Snapshot sanity check (shared-reference mutation detector)
    assert TURN_ASSESSMENT_JSON_SCHEMA == _V1_SNAPSHOT

    # Hardcoded v1 vocabulary — the actual discriminating proof
    v1_codes = [
        "SHARED_INTEREST",
        "RESPECTFUL_CURIOSITY",
        "EMPATHETIC_RESPONSE",
        "THOUGHTFUL_SELF_DISCLOSURE",
        "THOUGHTFUL_PROPOSAL",
        "PLAYFUL_BANTER",
        "GENERIC_COMPLIMENT",
        "PRESSURE_OR_HOSTILITY",
    ]
    assert _reason_enum(TURN_ASSESSMENT_JSON_SCHEMA) == v1_codes


def test_legacy_ch2_schema_object_is_untouched() -> None:
    """Proves FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA (ch2 v1 legacy) stays byte-frozen.

    Like test_legacy_ch1_schema_object_is_untouched, this uses hardcoded v1 vocabulary
    as the discriminating proof. A snapshot alone would not catch deepcopy omission.
    """
    # Snapshot sanity check (shared-reference mutation detector)
    assert FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA == _FIRST_DATE_V1_SNAPSHOT

    # Hardcoded v1 vocabulary — the actual discriminating proof (same 8 codes as ch1)
    v1_codes = [
        "SHARED_INTEREST",
        "RESPECTFUL_CURIOSITY",
        "EMPATHETIC_RESPONSE",
        "THOUGHTFUL_SELF_DISCLOSURE",
        "THOUGHTFUL_PROPOSAL",
        "PLAYFUL_BANTER",
        "GENERIC_COMPLIMENT",
        "PRESSURE_OR_HOSTILITY",
    ]
    assert _reason_enum(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA) == v1_codes


def test_first_date_vocab_v2_keeps_candidate_id_extension() -> None:
    v1_props = FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA["properties"]
    v2_props = FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2["properties"]
    # ch2 스키마의 v1 대비 추가 구조(topicEventCandidates의 candidateId 등)는 유지하고
    # reasonCode enum만 넓어진다.
    assert set(v1_props.keys()) == set(v2_props.keys())
    assert len(_reason_enum(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2)) == len(
        RelationshipRuleSet.v2().reason_rules
    )


def test_builder_derives_enum_from_rule_set() -> None:
    ruleset = RelationshipRuleSet.bootstrap()
    schema = turn_assessment_json_schema_for(ruleset)
    assert _reason_enum(schema) == [rule.code for rule in ruleset.reason_rules]
