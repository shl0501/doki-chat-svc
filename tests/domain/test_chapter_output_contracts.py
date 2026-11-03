from __future__ import annotations

import pytest

from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_JSON_SCHEMA,
    FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
    OPENING_SENTENCE_CEILING,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
    TURN_ASSESSMENT_SCHEMA_VERSION_V2,
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    OpeningDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
    count_opening_sentences,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.engine import TopicEventEngine
from relationship_quest_chat.domain.topic.models import (
    MUSICAL_PREFERENCE_DISCLOSED,
    TopicEventKind,
    TopicEventLedger,
)
from relationship_quest_chat.domain.turn_output import segment_dialogue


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


@pytest.mark.parametrize(
    "dialogue",
    [
        # Live fail_11 abort fixture (2026-08-06): "받아들였나 봐요" is not an
        # invitation, and today's shared show is the ch2 scene itself.
        (
            "아, 농담이셨어요? 제가 오늘 당신이랑 같이 보는 공연이라 잘 시작하고 "
            "싶은 마음에 너무 진지하게 받아들였나 봐요. 기분 상하게 하려던 건 "
            "아니었어요."
        ),
        # The repair attempt of the same live turn ("데이트" is also activity vocab).
        (
            "아, 농담이셨어요? 제가 오늘 당신이랑 같이 보는 첫 데이트라 잘 시작하고 "
            "싶은 마음에 너무 진지하게 받아들였나 봐요."
        ),
        # Same-scene entry language from the same live run.
        ("우리가 같이 보기로 고른 달빛 도서관, 이제 들어가서 함께 즐겨볼까요?"),
    ],
)
def test_first_date_normal_dialogue_allows_same_scene_watch_language(
    dialogue: str,
) -> None:
    assert (
        CharacterDialogueValidator().validate(
            {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
            future_signal_required=True,
        )
        == dialogue
    )


@pytest.mark.parametrize(
    "dialogue",
    [
        "다음 주에 저랑 같이 뮤지컬 한 편 더 보러 가실래요?",
        "이번 주말에 같이 저녁 먹으러 가요.",
        "언제 한번 같이 전시 보러 갈래요?",
    ],
)
def test_first_date_normal_dialogue_still_rejects_future_date_proposals(
    dialogue: str,
) -> None:
    with pytest.raises(SplitOutputValidationError) as captured:
        CharacterDialogueValidator().validate(
            {"schemaVersion": "character-dialogue-v1", "dialogue": dialogue},
            future_signal_required=True,
        )

    assert captured.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)


class TestCharacterDialogueValidatorText:
    def test_validate_text_accepts_plain_dialogue(self) -> None:
        validator = CharacterDialogueValidator()
        assert validator.validate_text("안녕하세요, 반가워요.") == "안녕하세요, 반가워요."

    def test_validate_text_strips_and_rejects_empty(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError):
            validator.validate_text("   ")

    def test_validate_text_rejects_over_500_chars(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError) as exc:
            validator.validate_text("가" * 501)
        assert "DIALOGUE_INVALID" in exc.value.codes

    def test_validate_text_forbids_final_proposal(self) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError) as exc:
            validator.validate_text(
                "다음 주에 저랑 같이 뮤지컬 한 편 더 보러 가실래요?",
                future_signal_required=True,
            )
        assert "CHARACTER_FINAL_PROPOSAL_FORBIDDEN" in exc.value.codes

    @pytest.mark.parametrize(
        ("text", "message"),
        (
            (
                '{"schemaVersion": "character-dialogue-v1", "dialogue": "안녕하세요."}',
                "JSON envelope",
            ),
            ("한서윤: 안녕하세요.", "speaker label"),
            ("설명: 이건 대사 해설이다.", "aside or explanation"),
            ('"안녕하세요."', "wrap dialogue in quotes"),
            ("*웃으며* 안녕하세요.", "stage directions"),
        ),
    )
    def test_validate_text_rejects_plain_text_format_violations(
        self, text: str, message: str
    ) -> None:
        validator = CharacterDialogueValidator()
        with pytest.raises(SplitOutputValidationError, match=message) as exc:
            validator.validate_text(text)
        assert exc.value.codes == ("DIALOGUE_FORMAT_INVALID",)

    def test_validate_text_accepts_normal_korean_with_multiple_questions(self) -> None:
        validator = CharacterDialogueValidator()
        assert validator.validate_text("진짜요? 언제요?") == "진짜요? 언제요?"


def test_assessment_is_grounded_and_derives_topic_event() -> None:
    assessment = TurnAssessmentValidator().validate(
        _assessment_payload(),
        user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
        character_dialogue="저는 작은 극장의 뮤지컬을 좋아해요.",
    )

    assert assessment.meaningful is True
    assert len(assessment.impacts) == 1
    assert assessment.topic_event_candidates[0].derived_key == (MUSICAL_PREFERENCE_DISCLOSED)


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


def test_pending_assessment_without_dialogue_accepts_empty_topic_events() -> None:
    """커밋 전 평가(SDD 09 §8.2)는 대사가 없으므로 topic 이벤트도 없다."""

    payload = _assessment_payload()
    payload["topicEventCandidates"] = []

    assessment = TurnAssessmentValidator().validate(
        payload,
        user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
        character_dialogue=None,
    )

    assert assessment.topic_event_candidates == ()
    assert [impact.reason_code for impact in assessment.impacts] == ["RESPECTFUL_CURIOSITY"]


def test_pending_assessment_without_dialogue_rejects_any_topic_event() -> None:
    """topic 근거는 캐릭터 대사에 뿌리를 둔다 — 대사가 없으면 근거를 댈 수 없다.

    TypeError가 아니라 계약 위반으로 떨어져야 한다. 수리 루프가 읽는 것은 계약 코드다.
    """

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            _assessment_payload(),
            user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
            character_dialogue=None,
        )

    assert captured.value.codes == ("TOPIC_EVIDENCE_NOT_GROUNDED",)
    message = " ".join(issue.message for issue in captured.value.issues)
    assert "no character dialogue" in message.lower()
    assert "empty" in message.lower()


_CH2_USER_MESSAGE = "오늘은 달빛 도서관으로 볼래요."
_CH2_CHARACTER_DIALOGUE = "그럼 그 작품으로 입장할까요? 저도 그쪽이 끌렸어요."


def _ch2_option_selected_payload() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [
            {
                "activity": "MUSICAL",
                "kind": "OPTION_SELECTED",
                "actor": "USER",
                "evidence": "달빛 도서관으로 볼래요",
                "candidateId": "moonlight-library",
            }
        ],
        "meaningful": False,
    }


def test_assessment_accepts_option_selected_grounded_in_user_message() -> None:
    assessment = TurnAssessmentValidator().validate(
        _ch2_option_selected_payload(),
        user_message=_CH2_USER_MESSAGE,
        character_dialogue=_CH2_CHARACTER_DIALOGUE,
    )

    candidate = assessment.topic_event_candidates[0]
    assert candidate.kind is TopicEventKind.OPTION_SELECTED
    assert candidate.candidate_id == "moonlight-library"


def test_assessment_rejects_option_selected_without_candidate_id() -> None:
    payload = _ch2_option_selected_payload()
    del payload["topicEventCandidates"][0]["candidateId"]

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message=_CH2_USER_MESSAGE,
            character_dialogue=_CH2_CHARACTER_DIALOGUE,
        )

    assert captured.value.codes == ("TOPIC_EVENT_INVALID",)


def test_assessment_rejects_option_selected_evidence_not_in_user_message() -> None:
    payload = _ch2_option_selected_payload()
    payload["topicEventCandidates"][0]["evidence"] = "그럼 그 작품으로 입장할까요?"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message=_CH2_USER_MESSAGE,
            character_dialogue=_CH2_CHARACTER_DIALOGUE,
        )

    assert captured.value.codes == ("TOPIC_EVIDENCE_NOT_GROUNDED",)


def test_assessment_rejects_option_selected_with_character_actor() -> None:
    payload = _ch2_option_selected_payload()
    payload["topicEventCandidates"][0]["actor"] = "CHARACTER"
    payload["topicEventCandidates"][0]["evidence"] = "그럼 그 작품으로 입장할까요?"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message=_CH2_USER_MESSAGE,
            character_dialogue=_CH2_CHARACTER_DIALOGUE,
        )

    assert captured.value.codes == ("TOPIC_EVENT_INVALID",)


def test_assessment_rejects_candidate_id_on_character_disclosure() -> None:
    payload = _assessment_payload()
    payload["topicEventCandidates"][0]["candidateId"] = "moonlight-library"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator().validate(
            payload,
            user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
            character_dialogue="저는 작은 극장의 뮤지컬을 좋아해요.",
        )

    assert captured.value.codes == ("TOPIC_EVENT_INVALID",)


def test_assessment_accepts_null_candidate_id_on_character_disclosure() -> None:
    payload = _assessment_payload()
    payload["topicEventCandidates"][0]["candidateId"] = None

    assessment = TurnAssessmentValidator().validate(
        payload,
        user_message="뮤지컬은 어떤 점이 좋아요? 왜 좋아하는지 궁금해요.",
        character_dialogue="저는 작은 극장의 뮤지컬을 좋아해요.",
    )

    candidate = assessment.topic_event_candidates[0]
    assert candidate.candidate_id is None
    assert candidate.derived_key == MUSICAL_PREFERENCE_DISCLOSED


def test_ch2_assessment_schema_extends_topic_items_with_nullable_candidate_id() -> None:
    ch1_item = TURN_ASSESSMENT_JSON_SCHEMA["properties"]["topicEventCandidates"]["items"]
    assert "candidateId" not in ch1_item["properties"]
    assert set(ch1_item["required"]) == {"activity", "kind", "actor", "evidence"}

    ch2_item = FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA["properties"]["topicEventCandidates"]["items"]
    assert set(ch2_item["required"]) == {
        "activity",
        "kind",
        "actor",
        "evidence",
        "candidateId",
    }
    assert ch2_item["properties"]["candidateId"]["type"] == ["string", "null"]
    assert ch2_item["additionalProperties"] is False


def test_option_selected_round_trips_from_wire_to_topic_ledger() -> None:
    assessment = TurnAssessmentValidator().validate(
        _ch2_option_selected_payload(),
        user_message=_CH2_USER_MESSAGE,
        character_dialogue=_CH2_CHARACTER_DIALOGUE,
    )

    ledger = TopicEventEngine().apply(
        run_id="run-ch2-wire",
        turn_no=1,
        ledger=TopicEventLedger(run_id="run-ch2-wire"),
        candidates=assessment.topic_event_candidates,
        character_dialogue=_CH2_CHARACTER_DIALOGUE,
        user_message=_CH2_USER_MESSAGE,
        allowed_candidate_ids=frozenset({"moonlight-library", "glass-city"}),
    )

    record = ledger.records[0]
    assert record.kind is TopicEventKind.OPTION_SELECTED
    assert record.candidate_id == "moonlight-library"
    assert record.evidence == "달빛 도서관으로 볼래요"


def test_option_selected_outside_catalog_validates_but_does_not_become_an_event() -> None:
    payload = _ch2_option_selected_payload()
    payload["topicEventCandidates"][0]["candidateId"] = "phantom-of-nowhere"

    assessment = TurnAssessmentValidator().validate(
        payload,
        user_message=_CH2_USER_MESSAGE,
        character_dialogue=_CH2_CHARACTER_DIALOGUE,
    )

    ledger = TopicEventEngine().apply(
        run_id="run-ch2-wire",
        turn_no=1,
        ledger=TopicEventLedger(run_id="run-ch2-wire"),
        candidates=assessment.topic_event_candidates,
        character_dialogue=_CH2_CHARACTER_DIALOGUE,
        user_message=_CH2_USER_MESSAGE,
        allowed_candidate_ids=frozenset({"moonlight-library", "glass-city"}),
    )

    assert ledger.records == ()
    assert ledger.processed_turns == 1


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


# Live r5 Ch2 failure, 2026-08-09: the user disclosed vulnerability and the assessor
# minted a CHARACTER-only topic event for it. The repair told the model to flip the
# actor, which cannot be satisfied without inventing character dialogue — so the model
# repeated itself and the run aborted. The message must point at the only honest fix.
LIVE_USER_DISCLOSURE = (
    "저는 기억을 잃는 이야기에 약해요. 할머니가 저를 못 알아보셨던 때가 생각나서요. "
    "그래서 오늘 이야기가 더 크게 왔나 봐요."
)
LIVE_CHARACTER_LINE = "그 이야기가 그렇게 다가오셨군요. 저도 오늘 무대가 오래 남을 것 같아요."


def _user_attributed_disclosure_payload() -> dict[str, object]:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [
            {
                "axis": "TRUST",
                "direction": "UP",
                "magnitude": "MEDIUM",
                "reasonCode": "THOUGHTFUL_SELF_DISCLOSURE",
                "evidence": LIVE_USER_DISCLOSURE,
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [
            {
                "activity": "MUSICAL",
                "kind": "VULNERABILITY_DISCLOSED",
                "actor": "USER",
                "evidence": LIVE_USER_DISCLOSURE,
                "candidateId": None,
            }
        ],
        "meaningful": True,
    }


def test_user_attributed_disclosure_tells_the_model_to_drop_the_event() -> None:
    with pytest.raises(SplitOutputValidationError) as error:
        TurnAssessmentValidator().validate(
            _user_attributed_disclosure_payload(),
            user_message=LIVE_USER_DISCLOSURE,
            character_dialogue=LIVE_CHARACTER_LINE,
        )

    assert "TOPIC_EVENT_INVALID" in error.value.codes
    message = " ".join(issue.message for issue in error.value.issues)
    # Must not steer toward relabelling the actor, which would forge character evidence.
    assert "do not create" in message.lower()
    assert "impact" in message.lower()


def test_dropping_the_event_keeps_the_user_disclosure_recorded_as_an_impact() -> None:
    """The honest fix loses no information: the impact already captured it."""

    payload = _user_attributed_disclosure_payload()
    payload["topicEventCandidates"] = []

    assessment = TurnAssessmentValidator().validate(
        payload,
        user_message=LIVE_USER_DISCLOSURE,
        character_dialogue=LIVE_CHARACTER_LINE,
    )

    assert [impact.reason_code for impact in assessment.impacts] == ["THOUGHTFUL_SELF_DISCLOSURE"]
    assert assessment.topic_event_candidates == ()


class TestOpeningDialogueValidator:
    def test_one_and_two_sentences_pass_after_dialogue_rules(self) -> None:
        validator = OpeningDialogueValidator()
        assert (
            validator.validate(
                {
                    "schemaVersion": "character-dialogue-v1",
                    "dialogue": "안녕하세요, 반가워요.",
                },
            )
            == "안녕하세요, 반가워요."
        )
        assert (
            validator.validate_text(
                "안녕하세요. 반가워요.",
            )
            == "안녕하세요. 반가워요."
        )

    def test_three_sentences_pass_because_brevity_is_a_prompt_norm(self) -> None:
        """Openings are kept short by the spoken-register norm, not by this gate.

        The gate can only run after the whole opening already streamed to the client
        as a draft, so rejecting an otherwise good three-sentence opening only buys a
        visible reset plus a blander fixed fallback.
        """
        text = "안녕하세요. 반가워요. 오늘 날씨가 좋네요."
        assert OpeningDialogueValidator().validate_text(text) == text

    def test_runaway_monologue_past_the_ceiling_is_invalid(self) -> None:
        validator = OpeningDialogueValidator()
        runaway = " ".join(f"문장 {index}이에요." for index in range(OPENING_SENTENCE_CEILING + 1))
        with pytest.raises(SplitOutputValidationError) as captured:
            validator.validate_text(runaway)
        assert captured.value.codes == ("OPENING_SENTENCE_COUNT_INVALID",)

    def test_trailing_tilde_is_not_a_sentence_boundary(self) -> None:
        """`~` marks a lengthened word ending, which the spoken-register norm asks for."""
        # Counting `~` as a boundary used to make these read as 2 and 6 sentences, so a
        # heavily lengthened opening could trip the gate on style alone. Undercounting
        # here is deliberate and safe: the ceiling only has to catch real monologues.
        assert count_opening_sentences("다행이네요~ 여기 좋죠?") == 1
        assert count_opening_sentences("아~ 진짜요~ 그쵸~ 저도요~ 좋네요~ 맞아요~") == 1
        assert count_opening_sentences("안녕하세요~ 반가워요. 여기 좋죠?") == 2

    def test_counts_sentences_without_requiring_space_after_punctuation(self) -> None:
        validator = OpeningDialogueValidator()
        assert validator.validate_text("안녕하세요.반가워요.") == "안녕하세요.반가워요."
        assert validator.validate_text("안녕하세요!반가워요?") == "안녕하세요!반가워요?"
        assert validator.validate_text("안녕하세요…반가워요~") == "안녕하세요…반가워요~"
        assert validator.validate_text("안녕하세요.\n반가워요.") == "안녕하세요.\n반가워요."

    def test_counts_sentences_independently_of_tts_fragment_merge(self) -> None:
        """Counting must not inherit `segment_dialogue`'s TTS-oriented merge."""
        text = "네. 좋아요. 오늘 날씨가 좋네요."
        assert len(segment_dialogue(text)) == 2
        assert count_opening_sentences(text) == 3

    @pytest.mark.parametrize(
        ("text", "code"),
        (
            ("   ", "DIALOGUE_INVALID"),
            (
                '{"schemaVersion": "character-dialogue-v1", "dialogue": "안녕하세요."}',
                "DIALOGUE_FORMAT_INVALID",
            ),
            ("한서윤: 안녕하세요.", "DIALOGUE_FORMAT_INVALID"),
            (
                "다음 주에 저랑 같이 뮤지컬 한 편 더 보러 가실래요?",
                "CHARACTER_FINAL_PROPOSAL_FORBIDDEN",
            ),
        ),
    )
    def test_reuses_existing_bounded_dialogue_codes(self, text: str, code: str) -> None:
        with pytest.raises(SplitOutputValidationError) as captured:
            OpeningDialogueValidator().validate_text(
                text,
                future_signal_required=True,
            )
        assert captured.value.codes == (code,)

    def test_allows_current_date_activity_but_rejects_future_promise(self) -> None:
        validator = OpeningDialogueValidator()
        allowed = "우리가 같이 보기로 고른 달빛 도서관, 이제 들어가서 함께 즐겨볼까요?"
        assert validator.validate_text(allowed, future_signal_required=True) == allowed
        with pytest.raises(SplitOutputValidationError) as captured:
            validator.validate_text(
                "다음 주에 저랑 같이 뮤지컬 한 편 더 보러 가실래요?",
                future_signal_required=True,
            )
        assert captured.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)


# --- 어휘 v3 / assessor 스키마 v2 (SDD 09 §4) ---------------------------------

_V3_USER_MESSAGE = "지난번에 말한 그 전시, 저도 찾아봤어요."
_V3_CHARACTER_LINE = "기억하고 계셨네요. 그 얘기 또 하고 싶었어요."


def _reason_enum(schema: dict) -> list[str]:
    return schema["properties"]["impacts"]["items"]["properties"]["reasonCode"]["enum"]


def _v3_payload() -> dict[str, object]:
    return {
        "schemaVersion": TURN_ASSESSMENT_SCHEMA_VERSION_V2,
        "impacts": [
            {
                "axis": "FAMILIARITY",
                "direction": "UP",
                "magnitude": "MEDIUM",
                "reasonCode": "REMEMBERED_DETAIL",
                "evidence": "지난번에 말한 그 전시",
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }


def test_schema_vocab_v3_enum_equals_rule_set_v3_codes() -> None:
    codes = [rule.code for rule in RelationshipRuleSet.v3().reason_rules]

    assert len(codes) == 22
    assert _reason_enum(TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3) == codes
    assert _reason_enum(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3) == codes
    # ch2 스키마의 candidateId 확장은 그대로 남는다.
    assert set(FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3["properties"]) == set(
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA["properties"]
    )
    assert (
        "candidateId"
        in FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3["properties"]["topicEventCandidates"][
            "items"
        ]["properties"]
    )


def test_schema_vocab_v3_declares_turn_assessment_v2() -> None:
    assert TURN_ASSESSMENT_SCHEMA_VERSION_V2 == "turn-assessment-v2"
    for schema in (
        TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
        FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
    ):
        assert schema["properties"]["schemaVersion"]["const"] == TURN_ASSESSMENT_SCHEMA_VERSION_V2
        # 병렬 assessor는 캐릭터 대사 없이 돌아서 topic 후보가 아예 없을 수 있다.
        assert "minItems" not in schema["properties"]["topicEventCandidates"]
        assert "topicEventCandidates" in schema["required"]
    # v1 스키마 상수는 건드리지 않는다.
    assert TURN_ASSESSMENT_JSON_SCHEMA["properties"]["schemaVersion"]["const"] == (
        "turn-assessment-v1"
    )


def test_assessment_validator_accepts_turn_assessment_v2() -> None:
    assessment = TurnAssessmentValidator(RelationshipRuleSet.v3()).validate(
        _v3_payload(),
        user_message=_V3_USER_MESSAGE,
        character_dialogue=_V3_CHARACTER_LINE,
    )

    assert assessment.impacts[0].reason_code == "REMEMBERED_DETAIL"
    assert assessment.topic_event_candidates == ()
    # wire의 schemaVersion이 도메인 객체까지 그대로 실려야 저장 경로가 v1로 오인하지 않는다.
    assert assessment.schema_version == "turn-assessment-v2"


def test_assessment_validator_still_accepts_turn_assessment_v1() -> None:
    payload = _v3_payload()
    payload["schemaVersion"] = "turn-assessment-v1"
    payload["impacts"] = []

    assessment = TurnAssessmentValidator(RelationshipRuleSet.v3()).validate(
        payload,
        user_message=_V3_USER_MESSAGE,
        character_dialogue=_V3_CHARACTER_LINE,
    )

    assert assessment.impacts == ()
    assert assessment.schema_version == "turn-assessment-v1"


def test_assessment_validator_rejects_unknown_schema_version() -> None:
    payload = _v3_payload()
    # v3까지가 발행된 세대이므로 "모르는 버전"의 자리는 그 다음 번호가 맡는다.
    payload["schemaVersion"] = "turn-assessment-v4"

    with pytest.raises(SplitOutputValidationError) as captured:
        TurnAssessmentValidator(RelationshipRuleSet.v3()).validate(
            payload,
            user_message=_V3_USER_MESSAGE,
            character_dialogue=_V3_CHARACTER_LINE,
        )

    assert captured.value.codes == ("SCHEMA_VERSION_MISMATCH",)


def test_turn_assessment_model_accepts_only_supported_schema_versions() -> None:
    from relationship_quest_chat.domain.assessment.models import TurnAssessment

    assert TurnAssessment().schema_version == "turn-assessment-v1"
    assert TurnAssessment(schema_version="turn-assessment-v2").schema_version == (
        "turn-assessment-v2"
    )
    assert TurnAssessment(schema_version="turn-assessment-v3").schema_version == (
        "turn-assessment-v3"
    )
    with pytest.raises(ValueError, match="unsupported turn assessment schema"):
        TurnAssessment(schema_version="turn-assessment-v4")


def test_hindi_opening_sentence_ceiling_counts_danda() -> None:
    runaway = " ".join("आपसे मिलकर अच्छा लगा।" for _ in range(OPENING_SENTENCE_CEILING + 1))
    with pytest.raises(SplitOutputValidationError) as captured:
        OpeningDialogueValidator().validate_text(runaway)
    assert captured.value.codes == ("OPENING_SENTENCE_COUNT_INVALID",)


def test_full_width_opening_sentences_are_counted() -> None:
    """Catch a CJK opening monologue slipping past the ceiling as one 'sentence'."""
    assert count_opening_sentences("你好呀。我係瑞妍。今日好熱呀！") == 3
    assert count_opening_sentences("真係？！") == 1
    assert count_opening_sentences("你好。」") == 1
    runaway = "".join("今日好開心。" for _ in range(OPENING_SENTENCE_CEILING + 1))
    with pytest.raises(SplitOutputValidationError) as captured:
        OpeningDialogueValidator().validate_text(runaway)
    assert captured.value.codes == ("OPENING_SENTENCE_COUNT_INVALID",)


def test_corner_bracket_wrapped_dialogue_is_rejected() -> None:
    """Catch a whole reply wrapped in 「」 slipping past the quote-wrapper check."""
    with pytest.raises(SplitOutputValidationError) as captured:
        CharacterDialogueValidator().validate_text("「你好呀，好開心識到你。」")
    assert captured.value.codes == ("DIALOGUE_FORMAT_INVALID",)
    assert (
        CharacterDialogueValidator().validate_text("「下次」係幾時先係「下次」？")
        == "「下次」係幾時先係「下次」？"
    )


def test_multilingual_plain_text_speaker_label_rejected() -> None:
    validator = CharacterDialogueValidator()
    with pytest.raises(SplitOutputValidationError) as captured_ja:
        validator.validate_text("ソヨン: こんにちは。")
    assert captured_ja.value.codes == ("DIALOGUE_FORMAT_INVALID",)

    with pytest.raises(SplitOutputValidationError) as captured_hi:
        validator.validate_text("सॉयॉन: नमस्ते।")
    assert captured_hi.value.codes == ("DIALOGUE_FORMAT_INVALID",)


def test_multilingual_stage_direction_rejected() -> None:
    validator = CharacterDialogueValidator()
    with pytest.raises(SplitOutputValidationError) as captured:
        validator.validate_text("（笑顔で）こんにちは。")
    assert captured.value.codes == ("DIALOGUE_FORMAT_INVALID",)


def test_multilingual_internal_rule_leakage_rejected() -> None:
    validator = CharacterDialogueValidator()
    with pytest.raises(SplitOutputValidationError) as captured_en:
        validator.validate_text("My affection score is high.")
    assert captured_en.value.codes == ("INTERNAL_RULE_LEAKAGE",)

    with pytest.raises(SplitOutputValidationError) as captured_ja:
        validator.validate_text("好感度スコアが上がりました。")
    assert captured_ja.value.codes == ("INTERNAL_RULE_LEAKAGE",)
