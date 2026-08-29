from __future__ import annotations

from copy import deepcopy

import pytest

from relationship_quest_chat.domain.chapter.models import ObjectiveOfferDirective
from relationship_quest_chat.domain.chapter_output_contracts import (
    CharacterDialogueValidator,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActor
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.relationship.models import Direction, Magnitude
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
    CORE_TURN_PROPOSAL_SCHEMA_VERSION_V2,
    CoreTurnProposalValidator,
    ProposalValidationError,
    _first_casual_korean_fragment,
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


@pytest.mark.parametrize(
    "dialogue",
    [
        "안녕하세요. 이 시간에 자주 오세요?",
        "후드에 운동화면 입장 제한이 있을 수도 있는데요.",
        "기분 나쁘셨다면 죄송해요.",
        "오늘 클럽에 갑니까?",
        "성우 씨는 클럽 자주 가?",
        "그걸 왜 성우 씨한테 뒤집어씌워?",
        "내가 아무나한테 그러는 줄 알아? 성우 씨니까 이러는 거지.",
    ],
)
def test_casual_speech_level_rejects_unambiguous_polite_korean(dialogue: str) -> None:
    payload = valid_payload()
    payload["dialogue"] = dialogue

    with pytest.raises(ProposalValidationError) as captured:
        CoreTurnProposalValidator().validate(
            payload,
            required_speech_level=SpeechLevel.CASUAL_KOREAN,
        )

    assert captured.value.codes == ("SPEECH_LEVEL_MISMATCH",)


@pytest.mark.parametrize(
    "dialogue",
    [
        "안녕. 이 시간에 자주 와?",
        "후드에 운동화면 입구에서 잘릴 수도 있는데.",
        "기분 나빴다면 미안.",
        "심심해서 그렇다니까.",
        "애초에 그건 오해라니까.",
        "성우는 클럽 자주 가?",
    ],
)
def test_casual_speech_level_accepts_casual_korean(dialogue: str) -> None:
    payload = valid_payload()
    payload["dialogue"] = dialogue

    proposal = CoreTurnProposalValidator().validate(
        payload,
        required_speech_level=SpeechLevel.CASUAL_KOREAN,
    )

    assert proposal.dialogue == dialogue


# Live r5 Ch3 (야장) failures: trailing off mid-clause before a polite ending is the
# scene's intended register, not banmal. Pinned from the 2026-08-09 run.
TRAILING_OFF_POLITE_DIALOGUES = (
    "약한 모습 보여드린 것 같아서 살짝 부끄럽기도 했는데… "
    "그렇게 받아주시니까 마음이 되게 편해지네요. "
    "실은 오늘 그쪽 만나러 오면서 좀 위로받고 싶었나 봐요.",
    "말해도 되나 싶었는데… 오늘은 이상하게 편하네요.",
    "저도 그런 날이 있거든요... 그래서 더 와닿았어요.",
)

GENUINELY_CASUAL_DIALOGUES = (
    "나 어제 거기 갔는데.",
    "밥 먹었어…",
    "오늘 좀 힘들었는데… 그래도 진짜 괜찮아.",
    "그건 좀 아니야",
)

# Observed live: a session opening broke off on a connective ending with a plain period
# and no ellipsis, so the trailing-off allowance above did not cover it and the turn fell
# back to the fixed line. The spoken-register norm explicitly asks for these unfinished
# utterances, so a connective ending alone is not evidence of banmal when the rest of the
# turn is clearly polite.
BROKEN_OFF_CONNECTIVE_POLITE_DIALOGUES = (
    "안녕하세요, 차성우 씨. 아, 음료는 입에 잘 맞으세요? "
    "저는 단 걸 별로 안 좋아해서 아메리카노로 시켰는데.",
    "안녕하세요. 어제 거기 갔는데.",
    "먼저 와 계셨네요. 저도 방금 도착했거든.",
)

# The allowance is scoped by polite speech elsewhere in the same turn, so a turn that is
# casual throughout still fails even when it ends on the same connective.
BROKEN_OFF_CONNECTIVE_CASUAL_DIALOGUES = (
    "나 어제 거기 갔는데.",
    "방금 도착했거든.",
)


@pytest.mark.parametrize("dialogue", TRAILING_OFF_POLITE_DIALOGUES)
def test_trailing_off_before_a_polite_ending_is_not_a_speech_level_violation(
    dialogue: str,
) -> None:
    assert _first_casual_korean_fragment(dialogue) is None
    CharacterDialogueValidator().validate(
        {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
        required_speech_level=SpeechLevel.POLITE_KOREAN,
    )


@pytest.mark.parametrize("dialogue", GENUINELY_CASUAL_DIALOGUES)
def test_real_banmal_is_still_rejected_after_the_trailing_off_fix(
    dialogue: str,
) -> None:
    assert _first_casual_korean_fragment(dialogue) is not None
    with pytest.raises(SplitOutputValidationError) as error:
        CharacterDialogueValidator().validate(
            {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
            required_speech_level=SpeechLevel.POLITE_KOREAN,
        )
    assert "SPEECH_LEVEL_MISMATCH" in error.value.codes


@pytest.mark.parametrize("dialogue", BROKEN_OFF_CONNECTIVE_POLITE_DIALOGUES)
def test_breaking_off_on_a_connective_is_not_a_speech_level_violation(
    dialogue: str,
) -> None:
    assert _first_casual_korean_fragment(dialogue) is None
    CharacterDialogueValidator().validate(
        {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
        required_speech_level=SpeechLevel.POLITE_KOREAN,
    )


@pytest.mark.parametrize("dialogue", BROKEN_OFF_CONNECTIVE_CASUAL_DIALOGUES)
def test_connective_allowance_requires_polite_speech_elsewhere_in_the_turn(
    dialogue: str,
) -> None:
    assert _first_casual_korean_fragment(dialogue) is not None
    with pytest.raises(SplitOutputValidationError) as error:
        CharacterDialogueValidator().validate(
            {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
            required_speech_level=SpeechLevel.POLITE_KOREAN,
        )
    assert "SPEECH_LEVEL_MISMATCH" in error.value.codes
