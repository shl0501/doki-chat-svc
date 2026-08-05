from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    load_chapter_assets,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class RejectingDialogueVerifier:
    def verify_dialogue(self, **_kwargs) -> None:
        raise ValueError("managed prompt drift")


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def test_dialogue_pipeline_repairs_proactive_offer_once() -> None:
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "다음에 같이 뮤지컬 보러 가실래요?",
            },
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "저는 배우마다 같은 장면이 달라지는 게 재미있더라고요.",
            },
        ],
        streamed=True,
        time_to_first_token_ms=250,
    )
    pipeline = SplitModelPipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
    )

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="취미가 뭐예요?",
        ),
    )

    assert generated.dialogue.startswith("저는 배우마다")
    assert generated.repaired is True
    assert generated.attempt_count == 2
    assert generated.completion.time_to_first_token_ms == 250
    assert client.requests[0].operation_name == "generate-character-dialogue"
    assert client.requests[1].operation_name == "generate-character-dialogue.repair"


def test_dialogue_pipeline_repairs_beat_guard_violation_once() -> None:
    """The BeatDialogueGuard (C2) reuses the same one-shot repair path as every other
    split validator: a SHOW_BEGINS beat dialogue missing the pinned activity title is
    rejected and repaired exactly once."""
    activity = ActivityCandidate(
        candidate_id="glass-city",
        title="유리 도시",
        canon="유리로 지은 도시의 붕괴와 재건을 그린 군무 중심 도시 설화. "
        "강렬한 앙상블과 무대 전환이 감상 포인트.",
        is_default=False,
    )
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "드디어 시작하나 봐요! 같이 들어가요.",
            },
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "드디어 유리 도시가 시작되네요! 같이 들어가요.",
            },
        ]
    )
    pipeline = SplitModelPipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=first_date_contract(),
        assets=load_chapter_assets("FIRST_DATE_MUSICAL"),
    )

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_DATE_MUSICAL",
            scene_key="MUSICAL_VENUE_FIRST_DATE",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="드디어 시작하나 봐요!",
        ),
        beat_variant="WITH_SELECTION",
        todays_activity=activity,
    )

    assert generated.dialogue == "드디어 유리 도시가 시작되네요! 같이 들어가요."
    assert generated.repaired is True
    assert generated.attempt_count == 2
    assert client.requests[0].operation_name == "generate-character-dialogue"
    assert client.requests[1].operation_name == "generate-character-dialogue.repair"


def test_managed_prompt_is_verified_before_dialogue_provider_call() -> None:
    client = StubStructuredAuthorClient([])
    pipeline = SplitModelPipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        dialogue_prompt_verifier=RejectingDialogueVerifier(),
    )

    try:
        pipeline.generate_dialogue(
            persona=_persona(),
            prompt_input=DialoguePromptInput(
                chapter_id="FIRST_MEETING_CAFE",
                scene_key="CAFE_FIRST_MEETING",
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=(),
                current_user_message="공연도 자주 보세요?",
            ),
        )
    except ValueError as error:
        assert str(error) == "managed prompt drift"
    else:
        raise AssertionError("managed prompt drift must stop generation")
    assert client.requests == []


def test_assessment_pipeline_uses_independent_contract() -> None:
    client = StubStructuredAuthorClient(
        [
            {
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
        ]
    )
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=client,
        final_dialogue_client=StubStructuredAuthorClient([]),
    )

    generated = pipeline.assess_turn(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(
                ChatMessage(ChatRole.USER, "취미가 뭐예요?"),
                ChatMessage(ChatRole.ASSISTANT, "뮤지컬을 좋아해요."),
            ),
            current_user_message="왜 좋아하는지 궁금해요.",
            character_dialogue="뮤지컬을 좋아해요. 배우별 해석이 다르거든요.",
        ),
    )

    assert generated.assessment.meaningful is True
    assert generated.attempt_count == 1
    assert client.requests[0].operation_name == "assess-character-turn"
    assert client.requests[0].model_config_version == (
        "assessor-gemini-3-6-flash-low-v1"
    )


def test_final_pipeline_pins_engine_act_in_schema_and_validation() -> None:
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "ACCEPT_WITH_CONDITION",
                "dialogue": "좋아요. 일정이랑 작품은 같이 골라봐요.",
            }
        ]
    )
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=client,
    )

    generated = pipeline.generate_final_dialogue(
        persona=_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            user_proposal="다음에 같이 뮤지컬 보러 가실래요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
            response_context="제안을 받아들이고 세부 선택은 열어 둔다.",
        ),
    )

    assert generated.dialogue.startswith("좋아요")
    request = client.requests[0]
    assert request.operation_name == "generate-final-dialogue"
    assert request.model_config_version == "final-dialogue-gemini-3-6-flash-minimal-v1"
    assert request.response_schema["properties"]["requiredCharacterAct"] == {
        "const": "ACCEPT_WITH_CONDITION"
    }


def test_assessment_repair_request_includes_violation_details() -> None:
    base = {
        "schemaVersion": "turn-assessment-v1",
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }
    invalid = {
        **base,
        "impacts": [
            {
                "axis": "COMFORT",
                "direction": "UP",
                "magnitude": "LARGE",
                "reasonCode": "THOUGHTFUL_SELF_DISCLOSURE",
                "evidence": "저도 그런 편이에요",
            }
        ],
    }
    valid = {
        **base,
        "impacts": [
            {
                "axis": "TRUST",
                "direction": "UP",
                "magnitude": "LARGE",
                "reasonCode": "THOUGHTFUL_SELF_DISCLOSURE",
                "evidence": "저도 그런 편이에요",
            }
        ],
    }
    client = StubStructuredAuthorClient([invalid, valid])
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=client,
        final_dialogue_client=StubStructuredAuthorClient([]),
    )

    generated = pipeline.assess_turn(
        persona=_persona(),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
            history=(),
            current_user_message="저도 그런 편이에요.",
            character_dialogue="저는 배우 해석 차이를 좋아해요.",
        ),
    )

    assert generated.repaired is True
    repair_text = client.requests[1].messages[-1].content
    assert "REASON_AXIS_NOT_ALLOWED" in repair_text
    assert "$.impacts[0].axis" in repair_text
    assert "THOUGHTFUL_SELF_DISCLOSURE" in repair_text
