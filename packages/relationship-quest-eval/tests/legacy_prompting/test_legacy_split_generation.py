"""Legacy (r3/r4, flat `PersonaSpec`) generation-pipeline tests moved from serving
`tests/test_split_generation.py` — these run `ChapterModelPipeline` with a flat
`PersonaSpec` (`han-seoyun-musical-r4`), which now requires
`relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler` since serving
`SplitPromptCompiler` became r5-only (Task 7 of the 2026-08-19
legacy-prompting-extraction design). The r5-only tests stayed in serving.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from tests.content_contracts import chapter_content, chapter_contract

from relationship_quest_eval.legacy.split_compiler import compiler_for_bundle_legacy
from relationship_quest_eval.paths import repo_root

PROJECT_ROOT = repo_root()


def _pipeline(**kwargs):
    contract = kwargs.get("contract")
    chapter_id = contract.chapter_id if contract is not None else "FIRST_MEETING_CAFE"
    content = chapter_content("han-seoyun", chapter_id)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    if "prompt_compiler" not in kwargs:
        kwargs["prompt_compiler"] = compiler_for_bundle_legacy(
            content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
        )
    return ChapterModelPipeline(**kwargs)


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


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
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
    )
    sentences: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="취미가 뭐예요?",
        ),
        on_sentence=sentences.append,
    )

    assert generated.dialogue.startswith("저는 배우마다")
    assert generated.repaired is True
    assert len(generated.completions) == 2
    assert generated.completion is generated.completions[-1]
    assert generated.attempt_count == 2
    assert generated.attempt_payloads == tuple(
        completion.payload for completion in generated.completions
    )
    assert generated.attempt_validation_details[0]
    assert (
        tuple(item[0] for item in generated.attempt_validation_details[0])
        == (generated.attempt_validation_codes[0])
    )
    assert generated.attempt_validation_details[1] == ()
    assert generated.completion.time_to_first_token_ms == 250
    assert client.requests[0].operation_name == "generate-character-dialogue"
    assert client.requests[1].operation_name == "generate-character-dialogue.repair"
    assert sentences == [generated.dialogue]


def test_dialogue_pipeline_emits_complete_sentences_before_canonical_result() -> None:
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "첫 문장이에요. 두 번째 문장도 왔어요!",
            }
        ]
    )
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
    )
    sentences: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
            history=(),
            current_user_message="안녕하세요.",
        ),
        on_sentence=sentences.append,
    )

    assert sentences == ["첫 문장이에요. ", "두 번째 문장도 왔어요!"]
    assert "".join(sentences) == generated.dialogue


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
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL"),
        assets=load_chapter_assets("FIRST_DATE_MUSICAL"),
    )

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_DATE_MUSICAL",
            scene_key="MUSICAL_VENUE_FIRST_DATE",
            meeting_context=None,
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


class RejectingDialogueVerifier:
    def verify_dialogue(self, **_kwargs) -> None:
        raise ValueError("managed prompt drift")


def test_managed_prompt_is_verified_before_dialogue_provider_call() -> None:
    client = StubStructuredAuthorClient([])
    pipeline = _pipeline(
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
    pipeline = _pipeline(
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
    assert client.requests[0].model_config_version == ("assessor-gemini-3-6-flash-low-v1")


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
    pipeline = _pipeline(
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
    pipeline = _pipeline(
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
