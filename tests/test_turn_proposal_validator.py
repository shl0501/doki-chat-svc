from __future__ import annotations

from copy import deepcopy

import pytest

from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActor
from relationship_quest_chat.domain.prompting.models import SpeechLevel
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


@pytest.mark.parametrize(
    "dialogue",
    [
        "그때 어떻게 넘어갔어? 그냥 가만히 있었어?",
        "이번 주말에 스케줄 보고 알려줄게. 같이 가자.",
        "나는 극장 불이 꺼질 때가 좋던데.",
    ],
)
def test_polite_speech_level_rejects_unambiguous_banmal(dialogue: str) -> None:
    payload = valid_payload()
    payload["dialogue"] = dialogue

    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator().validate(
            payload,
            required_speech_level=SpeechLevel.POLITE_KOREAN,
        )

    assert captured.value.codes == ("SPEECH_LEVEL_MISMATCH",)


@pytest.mark.parametrize(
    "dialogue",
    [
        "그때 어떻게 넘어가셨어요? 그냥 가만히 계셨어요?",
        "네. 이번 주말에 스케줄을 보고 알려드릴게요.",
        "나는 극장 불이 꺼질 때가 좋던데요.",
    ],
)
def test_polite_speech_level_accepts_polite_korean(dialogue: str) -> None:
    payload = valid_payload()
    payload["dialogue"] = dialogue

    proposal = CoreTurnProposalValidator().validate(
        payload,
        required_speech_level=SpeechLevel.POLITE_KOREAN,
    )

    assert proposal.dialogue == dialogue
