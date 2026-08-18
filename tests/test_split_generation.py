from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import chapter_content, chapter_contract, split_compiler

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _pipeline(**kwargs):
    contract = kwargs.get("contract")
    chapter_id = contract.chapter_id if contract is not None else "FIRST_MEETING_CAFE"
    content = chapter_content("han-seoyun", chapter_id)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    if "prompt_compiler" not in kwargs:
        kwargs["prompt_compiler"] = split_compiler("han-seoyun", chapter_id)
    return ChapterModelPipeline(**kwargs)


class RejectingDialogueVerifier:
    def verify_dialogue(self, **_kwargs) -> None:
        raise ValueError("managed prompt drift")


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


def _r5_persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _relationship_profile(revision: str) -> ChapterRelationshipProfileSpec:
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(revision)


def _ch1_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-r5",
        run_id="run-ch1",
        chapter_id="FIRST_MEETING_CAFE",
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자 ch1"),
            ChatMessage(ChatRole.ASSISTANT, "과거 서윤 ch1"),
        ),
    )


def _ch2_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="quest-r5",
        run_id="run-ch2",
        chapter_id="FIRST_DATE_MUSICAL",
        resulting_stage=Stage.FLIRTING,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자 ch2"),
            ChatMessage(ChatRole.ASSISTANT, "과거 서윤 ch2"),
        ),
    )


def _r5_context(
    *,
    profile_revision: str,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    required_predecessors: tuple[str, ...] | None = None,
) -> R5SplitGenerationContext:
    return R5SplitGenerationContext(
        persona=_r5_persona(),
        relationship_profile=_relationship_profile(profile_revision),
        prior_chapter_transcripts=prior,
        required_predecessors=(
            required_predecessors
            if required_predecessors is not None
            else tuple(archive.chapter_id for archive in prior)
        ),
    )


class NeverCompilePromptCompiler:
    def __init__(self) -> None:
        self.called = False

    def compile_dialogue(self, **_kwargs) -> None:
        self.called = True
        raise AssertionError("r5 preflight must run before prompt compilation")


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


def test_user_final_writer_uses_explicit_contract_action() -> None:
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "user-final-message-v1",
                "message": "혹시 다음 주에 저와 뮤지컬 같이 보러 가실래요?",
            }
        ]
    )
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
    )

    generated = pipeline.generate_user_final_message(
        history=(ChatMessage(ChatRole.USER, "저는 공연을 좋아해요."),),
        terminal_action=chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").terminal_action,
        character_display_name="한서윤",
        activity_display_name="뮤지컬",
    )

    assert generated.message.endswith("보러 가실래요?")
    assert client.requests[0].operation_name == "generate-user-final-message"
    assert "한서윤에게 다음에 뮤지컬에 함께 가자고" in client.requests[0].messages[-1].content


def test_compiler_builds_the_user_final_message_prompt() -> None:
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    prompt = compiler.compile_user_final_message(
        history=(ChatMessage(ChatRole.USER, "저는 공연을 좋아해요."),),
        terminal_action=chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").terminal_action,
        character_display_name="한서윤",
        activity_display_name=None,
    )
    assert prompt.messages[0].role is ChatRole.SYSTEM
    # 기본 활동명 폴백
    assert "한서윤에게 다음에 뮤지컬에 함께 가자고" in prompt.messages[1].content
    assert prompt.repair_message.content.startswith("직전 출력은 최종 행동 대필 계약을 위반했다")


def test_compiler_repair_messages_use_the_frame_text() -> None:
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    base = (ChatMessage(ChatRole.USER, "x"),)
    messages = compiler.repair_messages(
        base_messages=base,
        invalid_payload={"a": 1},
        validation_details=(("C1", "$.dialogue", "missing"),),
    )
    assert messages[-1].content.startswith(
        "[ONE_SHOT_OUTPUT_REPAIR]\n직전 출력의 위반 코드는 C1다."
    )
    assert "$.dialogue: missing" in messages[-1].content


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


def test_r5_three_model_calls_share_resolved_context_metadata() -> None:
    archive = _ch1_archive()
    prior = (archive,)
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    content = chapter_content("han-seoyun", contract.chapter_id)
    profile = _relationship_profile("han-seoyun-first-date-r1")
    history = (
        ChatMessage(ChatRole.USER, "오늘 공연 기대돼요."),
        ChatMessage(ChatRole.ASSISTANT, "저도 기대돼요."),
    )
    dialogue_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "저도 오늘 공연이 기대돼요.",
            }
        ]
    )
    assessor_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [],
                "meaningful": False,
            }
        ]
    )
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "ACCEPT",
                "dialogue": "네, 저도 같은 마음이에요.",
            }
        ]
    )
    context = R5SplitGenerationContext(
        persona=_r5_persona(),
        relationship_profile=profile,
        prior_chapter_transcripts=prior,
        required_predecessors=tuple(archive.chapter_id for archive in prior),
    )
    pipeline = _pipeline(
        dialogue_client=dialogue_client,
        assessor_client=assessor_client,
        final_dialogue_client=final_client,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        r5_context=context,
    )
    persona = context.persona
    assert pipeline.r5_context is context

    dialogue = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="어떤 장면이 기대되세요?",
            prior_chapter_transcripts=prior,
        ),
    )
    assessment = pipeline.assess_turn(
        persona=persona,
        prompt_input=AssessmentPromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="어떤 장면이 기대되세요?",
            character_dialogue=dialogue.dialogue,
            prior_chapter_transcripts=prior,
        ),
    )
    final = pipeline.generate_final_dialogue(
        persona=persona,
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=history,
            user_proposal="저도 좋아하는 마음이 있어요. 서윤 씨도 그런가요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="서로의 호감을 확인한다.",
            prior_chapter_transcripts=prior,
        ),
    )

    compiled_prompts = (
        dialogue.compiled_prompt,
        assessment.compiled_prompt,
        final.compiled_prompt,
    )
    context_metadata = {
        (
            compiled.persona_revision,
            compiled.persona_digest,
            compiled.relationship_profile_revision,
            compiled.relationship_profile_digest,
            compiled.transcript_policy_version,
            compiled.prior_chapter_ids,
            compiled.prior_archive_digests,
            compiled.prior_transcript_message_count,
            compiled.current_history_message_count,
        )
        for compiled in compiled_prompts
    }
    assert context_metadata == {
        (
            persona.revision,
            persona.source_digest,
            profile.revision,
            profile.source_digest,
            SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            ("FIRST_MEETING_CAFE",),
            (archive.digest,),
            2,
            2,
        )
    }

    request_metadata = {
        tuple(
            (key, value)
            for key, value in request.metadata
            if key not in {"promptVersion", "promptHash"}
        )
        for request in (
            dialogue_client.requests[0],
            assessor_client.requests[0],
            final_client.requests[0],
        )
    }
    assert request_metadata == {
        (
            ("promptFrameRevision", content.prompt_frame.revision),
            ("promptFrameDigest", content.prompt_frame.source_digest),
            ("personaRevision", persona.revision),
            ("personaDigest", persona.source_digest),
            ("relationshipProfileRevision", profile.revision),
            ("relationshipProfileDigest", profile.source_digest),
            (
                "transcriptPolicyVersion",
                SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
            ),
            ("priorChapterIds", '["FIRST_MEETING_CAFE"]'),
            ("priorArchiveDigests", f'["{archive.digest}"]'),
            ("priorTranscriptMessageCount", "2"),
            ("currentHistoryMessageCount", "2"),
        )
    }


def test_r5_dialogue_validator_uses_profile_current_speech_level() -> None:
    contract = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "나는 극장 불이 꺼질 때가 좋던데.",
            },
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "저는 극장 불이 꺼질 때가 좋더라고요.",
            },
        ]
    )
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        r5_context=_r5_context(profile_revision="han-seoyun-first-meeting-r1"),
    )

    generated = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="공연을 볼 때 어떤 순간이 좋아요?",
        ),
    )

    assert generated.dialogue.startswith("저는")
    assert generated.attempt_validation_codes == (("SPEECH_LEVEL_MISMATCH",), ())


@pytest.mark.parametrize(
    "profile",
    (
        replace(
            _relationship_profile("han-seoyun-first-meeting-r1"),
            speech_level=None,  # type: ignore[arg-type]
        ),
        replace(
            _relationship_profile("han-seoyun-first-meeting-r1"),
            chapter_id="FIRST_DATE_MUSICAL",
        ),
    ),
)
def test_r5_invalid_profile_fails_before_compile_or_author_call(
    profile: ChapterRelationshipProfileSpec,
) -> None:
    contract = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])

    with pytest.raises(ValueError):
        _pipeline(
            dialogue_client=client,
            assessor_client=StubStructuredAuthorClient([]),
            final_dialogue_client=StubStructuredAuthorClient([]),
            contract=contract,
            r5_context=R5SplitGenerationContext(
                persona=_r5_persona(),
                relationship_profile=profile,
                prior_chapter_transcripts=(),
                required_predecessors=(),
            ),
            prompt_compiler=compiler,  # type: ignore[arg-type]
        )

    assert compiler.called is False
    assert client.requests == []


def test_r5_call_requires_constructor_context_before_compile_or_author_call() -> None:
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="r5 generation context"):
        pipeline.generate_dialogue(
            persona=_r5_persona(),
            prompt_input=DialoguePromptInput(
                chapter_id="FIRST_MEETING_CAFE",
                scene_key="CAFE_FIRST_MEETING",
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=(),
                current_user_message="공연도 자주 보세요?",
            ),
        )

    assert compiler.called is False
    assert client.requests == []


@pytest.mark.parametrize(
    "persona_change",
    (
        {"persona_id": "different-persona"},
        {"revision": "han-seoyun-musical-r5-other"},
        {"source_digest": "f" * 64},
    ),
)
def test_r5_call_rejects_persona_signature_mismatch_before_compile_or_author_call(
    persona_change: dict[str, str],
) -> None:
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    archive = _ch1_archive()
    context = _r5_context(
        profile_revision="han-seoyun-first-date-r1",
        prior=(archive,),
    )
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        r5_context=context,
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="persona"):
        pipeline.generate_dialogue(
            persona=replace(context.persona, **persona_change),
            prompt_input=DialoguePromptInput(
                chapter_id=contract.chapter_id,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="공연이 기대돼요.",
                prior_chapter_transcripts=(archive,),
            ),
        )

    assert compiler.called is False
    assert client.requests == []


@pytest.mark.parametrize(
    "archive_change",
    (
        {"chapter_id": "SOME_DATE_YAJANG"},
        {"run_id": "different-run"},
        {"quest_session_id": "different-quest"},
        {
            "messages": (
                ChatMessage(ChatRole.USER, "내용이 다른 과거 사용자 발화"),
                ChatMessage(ChatRole.ASSISTANT, "내용이 다른 과거 캐릭터 발화"),
            )
        },
    ),
)
def test_r5_call_rejects_archive_identity_or_content_mismatch_before_compile(
    archive_change: dict[str, object],
) -> None:
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    archive = _ch1_archive()
    context = _r5_context(
        profile_revision="han-seoyun-first-date-r1",
        prior=(archive,),
    )
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        r5_context=context,
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="prior archive"):
        pipeline.generate_dialogue(
            persona=context.persona,
            prompt_input=DialoguePromptInput(
                chapter_id=contract.chapter_id,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="공연이 기대돼요.",
                prior_chapter_transcripts=(replace(archive, **archive_change),),
            ),
        )

    assert compiler.called is False
    assert client.requests == []


def test_r5_ch3_context_rejects_reordered_archives_before_compile_or_author_call() -> None:
    contract = chapter_contract("han-seoyun", "SOME_DATE_YAJANG")
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])

    with pytest.raises(ValueError, match="archive"):
        _pipeline(
            dialogue_client=client,
            assessor_client=StubStructuredAuthorClient([]),
            final_dialogue_client=StubStructuredAuthorClient([]),
            contract=contract,
            r5_context=_r5_context(
                profile_revision="han-seoyun-some-date-r1",
                prior=(_ch2_archive(), _ch1_archive()),
            ),
            prompt_compiler=compiler,  # type: ignore[arg-type]
        )

    assert compiler.called is False
    assert client.requests == []


def test_r5_assessor_rejects_past_archive_text_as_current_evidence() -> None:
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    past_only_assessment = {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [
            {
                "axis": "FAMILIARITY",
                "direction": "UP",
                "magnitude": "SMALL",
                "reasonCode": "RESPECTFUL_CURIOSITY",
                "evidence": "과거 사용자 ch1",
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }
    client = StubStructuredAuthorClient([past_only_assessment, past_only_assessment])
    pipeline = _pipeline(
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=client,
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        r5_context=_r5_context(
            profile_revision="han-seoyun-first-date-r1",
            prior=(_ch1_archive(),),
        ),
    )

    with pytest.raises(SplitOutputInvalidAfterRepair) as captured:
        pipeline.assess_turn(
            persona=_r5_persona(),
            prompt_input=AssessmentPromptInput(
                chapter_id=contract.chapter_id,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="오늘 공연은 어떤 부분이 기대돼요?",
                character_dialogue="저는 군무 장면이 가장 기대돼요.",
                prior_chapter_transcripts=(_ch1_archive(),),
            ),
        )

    assert captured.value.first_codes == ("IMPACT_EVIDENCE_NOT_GROUNDED",)
    assert captured.value.second_codes == ("IMPACT_EVIDENCE_NOT_GROUNDED",)
    assert len(client.requests) == 2


def test_r5_final_writer_cannot_invert_pinned_act_for_behavior_loop() -> None:
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "ACCEPT",
                "dialogue": "아직은 조금 더 생각해 봐요.",
            },
            {
                "schemaVersion": "final-chapter-dialogue-v1",
                "requiredCharacterAct": "ACCEPT",
                "dialogue": "네, 저도 같은 마음이에요.",
            },
        ]
    )
    pipeline = _pipeline(
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=client,
        contract=contract,
        r5_context=_r5_context(
            profile_revision="han-seoyun-first-date-r1",
            prior=(_ch1_archive(),),
        ),
    )

    generated = pipeline.generate_final_dialogue(
        persona=_r5_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_id=contract.chapter_id,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            user_proposal="저도 좋아하는 마음이 있어요. 서윤 씨도 그런가요?",
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context=("보호적 거리 조절 loop가 있어도 확정된 ACCEPT 행동을 뒤집지 않는다."),
            prior_chapter_transcripts=(_ch1_archive(),),
        ),
    )

    assert generated.dialogue == "네, 저도 같은 마음이에요."
    assert generated.attempt_validation_codes == (
        ("FINAL_DIALOGUE_ACT_CONTRADICTION",),
        (),
    )


def test_generation_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.application import chapter_generation

    for module_name in (
        "relationship_quest_chat.application.split_generation",
        "relationship_quest_chat.domain.split_contracts",
        "relationship_quest_chat.ports.split_managed_prompt",
    ):
        assert importlib.util.find_spec(module_name) is None, module_name
    assert not hasattr(chapter_generation, "SplitModelPipeline")
    assert "SplitModelPipeline" not in chapter_generation.__all__
