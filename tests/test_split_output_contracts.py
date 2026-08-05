from __future__ import annotations

import pytest

from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.split_contracts import (
    CHARACTER_DIALOGUE_JSON_SCHEMA,
    FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA,
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.topic.models import MUSICAL_PREFERENCE_DISCLOSED


def _assessment_payload() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [
            {
                "axis": "FAMILIARITY",
                "direction": "UP",
                "magnitude": "SMALL",
                "reasonCode": "RESPECTFUL_CURIOSITY",
                "evidence": "왜 좋아하는지 궁금해요",
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [
            {
                "activity": "MUSICAL",
                "kind": "PREFERENCE_DISCLOSED",
                "actor": "CHARACTER",
                "evidence": "뮤지컬을 좋아해요",
            }
        ],
        "meaningful": True,
    }


def test_split_schemas_have_disjoint_ownership() -> None:
    assert set(CHARACTER_DIALOGUE_JSON_SCHEMA["properties"]) == {
        "schemaVersion",
        "dialogue",
    }
    assert "dialogue" not in TURN_ASSESSMENT_JSON_SCHEMA["properties"]
    assert "objectiveEventCandidates" not in TURN_ASSESSMENT_JSON_SCHEMA["properties"]
    assert set(FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA["properties"]) == {
        "schemaVersion",
        "requiredCharacterAct",
        "dialogue",
    }


def test_normal_dialogue_rejects_character_initiated_musical_date() -> None:
    validator = CharacterDialogueValidator()

    with pytest.raises(SplitOutputValidationError) as captured:
        validator.validate(
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "다음에는 저랑 같이 뮤지컬 보러 가실래요?",
            }
        )

    assert captured.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)


def test_normal_dialogue_allows_character_preference_disclosure() -> None:
    dialogue = CharacterDialogueValidator().validate(
        {
            "schemaVersion": "character-dialogue-v1",
            "dialogue": "저는 작은 극장에서 보는 창작 뮤지컬을 좋아해요.",
        }
    )

    assert dialogue == "저는 작은 극장에서 보는 창작 뮤지컬을 좋아해요."


def test_assessment_is_grounded_and_derives_topic_event() -> None:
    assessment = TurnAssessmentValidator().validate(
        _assessment_payload(),
        user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
        character_dialogue="저는 작은 극장의 뮤지컬을 좋아해요.",
    )

    assert assessment.meaningful is True
    assert len(assessment.impacts) == 1
    assert assessment.topic_event_candidates[0].derived_key == (
        MUSICAL_PREFERENCE_DISCLOSED
    )


def test_assessment_rejects_ungrounded_topic_evidence() -> None:
    payload = _assessment_payload()
    payload["topicEventCandidates"] = [
        {
            "activity": "MUSICAL",
            "kind": "PREFERENCE_DISCLOSED",
            "actor": "CHARACTER",
            "evidence": "매달 두 번 뮤지컬을 봐요",
        }
    ]

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message="공연은 왜 좋아하는지 궁금해요.",
            character_dialogue="가끔 무대 공연을 봐요.",
        )

    assert captured.value.codes == ("TOPIC_EVIDENCE_NOT_GROUNDED",)


def test_reason_axis_violation_message_names_reason_and_allowed_axes() -> None:
    payload = _assessment_payload()
    payload["impacts"] = [
        {
            "axis": "COMFORT",
            "direction": "UP",
            "magnitude": "MEDIUM",
            "reasonCode": "THOUGHTFUL_SELF_DISCLOSURE",
            "evidence": "저도 그런 적이 있어요",
        }
    ]

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message="저도 그런 적이 있어요.",
            character_dialogue="뮤지컬을 좋아해요.",
        )

    assert captured.value.codes == ("REASON_AXIS_NOT_ALLOWED",)
    message = str(captured.value)
    assert "THOUGHTFUL_SELF_DISCLOSURE" in message
    assert "FAMILIARITY" in message
    assert "TRUST" in message


def test_final_dialogue_cannot_change_engine_required_act() -> None:
    validator = FinalChapterDialogueValidator()

    with pytest.raises(SplitOutputValidationError) as captured:
        validator.validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "ACCEPT_WITH_CONDITION",
                "dialogue": "좋아요. 일정은 같이 골라봐요.",
            },
            expected_act=ObjectiveAct.DECLINE,
        )

    assert captured.value.codes == ("FINAL_ACT_MISMATCH",)


def test_final_dialogue_rejects_semantic_contradiction() -> None:
    with pytest.raises(SplitOutputValidationError) as captured:
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": "좋아요, 다음에 꼭 같이 보러 가요.",
            },
            expected_act=ObjectiveAct.DECLINE,
        )

    assert captured.value.codes == ("FINAL_DIALOGUE_ACT_CONTRADICTION",)


@pytest.mark.parametrize(
    "dialogue",
    [
        (
            "제안해 주신 건 정말 감사해요. 그런데 저희 오늘 처음 만난 자리이기도 "
            "하고, 제가 이번 주말에는 마감 관련해서 남은 일정이 좀 있어서요. "
            "지금 당장 확정해서 같이 가기는 조금 어려울 것 같아요."
        ),
        (
            "제안해 주셔서 정말 고마워요. 다만 저희가 오늘 처음 뵌 사이이기도 하고, "
            "제가 이번 주말에는 마감 때문에 따로 빼둔 일정이 있거든요. 마음은 "
            "감사하지만 이번 주말에 바로 함께 가기는 조금 어려울 것 같아요."
        ),
    ],
)
def test_final_dialogue_accepts_temporally_bounded_defer_from_live_trace(
    dialogue: str,
) -> None:
    assert (
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": dialogue,
            },
            expected_act=ObjectiveAct.DEFER,
        )
        == dialogue
    )


@pytest.mark.parametrize(
    "dialogue",
    [
        (
            "제안해주신 마음은 감사하지만, 아직 서로를 잘 모르는 상황이라 주말에 "
            "같이 공연을 보러 가는 건 조금 부담스럽네요. 죄송하지만 이번 제안은 "
            "사양하겠습니다."
        ),
        (
            "제안해 주신 건 감사하지만, 이번 주말은 어려울 것 같아요. 말씀 나누다 "
            "보니 대화 스타일이나 서로를 대하는 방식이 많이 다른 것 같아서요. 같이 "
            "가도 즐거운 시간이 되기 힘들 것 같습니다."
        ),
        (
            "제안해 주신 건 감사하지만, 이번 주말에는 마감 일정이 겹쳐 있어서 같이 "
            "가기는 어려울 것 같아요."
        ),
    ],
)
def test_final_dialogue_accepts_softened_decline_from_live_trace(
    dialogue: str,
) -> None:
    assert (
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": dialogue,
            },
            expected_act=ObjectiveAct.DECLINE,
        )
        == dialogue
    )


def test_final_dialogue_accepts_refusal_verb_decline_with_deferral_reasoning() -> None:
    dialogue = "아직 서로를 잘 모르는 것 같아서, 이번 제안은 사양할게요."

    assert (
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": dialogue,
            },
            expected_act=ObjectiveAct.DECLINE,
        )
        == dialogue
    )


def test_final_dialogue_rejects_pure_deferral_when_decline_is_required() -> None:
    with pytest.raises(SplitOutputValidationError) as captured:
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DECLINE",
                "dialogue": "지금은 조금 더 생각해 보고 싶어요. 나중에 말씀드릴게요.",
            },
            expected_act=ObjectiveAct.DECLINE,
        )

    assert captured.value.codes == ("FINAL_DIALOGUE_ACT_CONTRADICTION",)


def test_final_dialogue_rejects_unqualified_decline_when_defer_is_required() -> None:
    with pytest.raises(SplitOutputValidationError) as captured:
        FinalChapterDialogueValidator().validate(
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "DEFER",
                "dialogue": "죄송하지만 함께 가고 싶지 않아요. 이번 제안은 거절할게요.",
            },
            expected_act=ObjectiveAct.DEFER,
        )

    assert captured.value.codes == ("FINAL_DIALOGUE_ACT_CONTRADICTION",)
