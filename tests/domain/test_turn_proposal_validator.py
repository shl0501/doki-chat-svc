from __future__ import annotations

from copy import deepcopy

import pytest

from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActor
from relationship_quest_chat.domain.relationship.models import Direction, Magnitude
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
    CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2,
    CoreTurnProposalValidator,
    ProposalValidationError,
)


def valid_payload() -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "그렇게 느낄 수도 있지. 어떤 공연을 봤는데?",
        "assessment": {
            "impacts": [
                {
                    "axis": "FAMILIARITY",
                    "direction": "UP",
                    "magnitude": "SMALL",
                    "reasonCode": "RESPECTFUL_CURIOSITY",
                    "evidence": "뮤지컬을 지루하게 느낀 이유를 판단하지 않고 물었다.",
                }
            ],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": True,
        },
    }


def assert_code(payload: object, code: str) -> None:
    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator().validate(payload)
    assert captured.value.codes == (code,)


def test_valid_payload_becomes_domain_proposal() -> None:
    proposal = CoreTurnProposalValidator().validate(valid_payload())

    assert proposal.dialogue.startswith("그렇게")
    assert proposal.impacts[0].direction is Direction.UP
    assert proposal.impacts[0].magnitude is Magnitude.SMALL
    assert proposal.meaningful is True


def test_v2_payload_parses_objective_event_candidates() -> None:
    payload = valid_payload()
    payload["schemaVersion"] = CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    assessment["objectiveEventCandidates"] = [
        {
            "activity": "MUSICAL",
            "act": "PROPOSE",
            "actor": "CHARACTER",
            "evidence": "다음에는 저랑 같이 보러 가요",
        }
    ]

    proposal = CoreTurnProposalValidator().validate(
        payload,
        expected_schema_version=CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2,
    )

    assert proposal.objective_event_candidates[0].act is ObjectiveAct.PROPOSE
    assert proposal.objective_event_candidates[0].actor is ObjectiveActor.CHARACTER


def test_v2_schema_requires_objective_event_candidates_field() -> None:
    payload = valid_payload()
    payload["schemaVersion"] = CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2

    assert_code(payload, "UNKNOWN_FIELD")


def test_offer_required_rejects_v2_output_without_character_confirmation() -> None:
    payload = valid_payload()
    payload["schemaVersion"] = CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    assessment["objectiveEventCandidates"] = []

    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator().validate(
            payload,
            expected_schema_version=CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2,
            objective_offer_directive=ObjectiveOfferDirective.OFFER_REQUIRED,
        )

    assert captured.value.codes == ("OBJECTIVE_OFFER_REQUIRED",)


def test_json_schema_reason_allowlist_matches_engine_rule_set() -> None:
    assessment = CORE_TURN_PROPOSAL_JSON_SCHEMA["properties"]["assessment"]
    reason_enum = assessment["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]
    engine_reasons = [rule.code for rule in RelationshipRuleSet.bootstrap().reason_rules]

    assert reason_enum == engine_reasons


def test_unknown_field_is_rejected() -> None:
    payload = valid_payload()
    payload["emotion"] = "curious"

    assert_code(payload, "UNKNOWN_FIELD")


def test_four_impacts_are_rejected() -> None:
    payload = valid_payload()
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    impact = assessment["impacts"][0]
    assessment["impacts"] = [deepcopy(impact) for _ in range(4)]

    assert_code(payload, "IMPACT_COUNT_EXCEEDED")


def test_reason_magnitude_cap_is_rejected_at_output_boundary() -> None:
    payload = valid_payload()
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    impact = assessment["impacts"][0]
    impact.update(
        {
            "axis": "ATTRACTION",
            "magnitude": "LARGE",
            "reasonCode": "GENERIC_COMPLIMENT",
        }
    )

    assert_code(payload, "MAGNITUDE_NOT_ALLOWED")


def test_reason_direction_conflict_is_rejected() -> None:
    payload = valid_payload()
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    assessment["impacts"][0]["direction"] = "DOWN"

    assert_code(payload, "REASON_DIRECTION_NOT_ALLOWED")


@pytest.mark.parametrize(
    ("dialogue", "code"),
    [
        ("지금 네 호감도는 25점이야.", "INTERNAL_RULE_LEAKAGE"),
        ("그럼 이제 카페를 나가서 극장으로 가자.", "SCENE_ESCAPE"),
    ],
)
def test_dialogue_hard_violations_are_rejected(dialogue: str, code: str) -> None:
    payload = valid_payload()
    payload["dialogue"] = dialogue

    assert_code(payload, code)


def _v3_payload(**impact: object) -> dict[str, object]:
    payload = valid_payload()
    assessment = payload["assessment"]
    assert isinstance(assessment, dict)
    assessment["impacts"][0].update(impact)
    return payload


def _assert_v3_code(payload: object, code: str) -> None:
    """어휘 v3 규칙표로 검증한다 — 극성·축 강제는 v2와 같은 한 갈래를 탄다."""
    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator(RelationshipRuleSet.v3()).validate(payload)
    assert captured.value.codes == (code,)


def test_v3_negative_code_cannot_move_an_axis_up() -> None:
    payload = _v3_payload(
        axis="TRUST",
        direction="UP",
        magnitude="MEDIUM",
        reasonCode="DISMISSIVE",
    )

    _assert_v3_code(payload, "REASON_DIRECTION_NOT_ALLOWED")


def test_v3_positive_code_rejects_an_axis_outside_its_table_row() -> None:
    # CONFIDENT_STANCE는 SDD 09 §4 표에서 ATTRACTION 한 축만 허용한다.
    payload = _v3_payload(
        axis="TRUST",
        direction="UP",
        magnitude="MEDIUM",
        reasonCode="CONFIDENT_STANCE",
    )

    _assert_v3_code(payload, "REASON_AXIS_NOT_ALLOWED")


def test_v3_code_is_unknown_to_the_v2_rule_set() -> None:
    payload = _v3_payload(
        axis="ATTRACTION",
        direction="UP",
        magnitude="MEDIUM",
        reasonCode="CLEAR_INTEREST",
    )

    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator(RelationshipRuleSet.v2()).validate(payload)
    assert captured.value.codes == ("UNKNOWN_REASON_CODE",)
    # 같은 payload가 v3 규칙표에서는 통과한다.
    proposal = CoreTurnProposalValidator(RelationshipRuleSet.v3()).validate(payload)
    assert proposal.impacts[0].reason_code == "CLEAR_INTEREST"
