from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import (
    StubStructuredAuthorClient,
    StubTextAuthorClient,
)
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole, SpeechLevel
from relationship_quest_chat.domain.prompting.modular_models import (
    R5_PERSONA_TYPES,
    PersonaSpecV5,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.ports.author import StructuredAuthorRequest, TextAuthorRequest
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    chapter_content,
    chapter_contract,
    quest_spec,
    split_compiler,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT
_ACTIVE_QUEST = quest_spec(ACTIVE_CHARACTER_UID)
_ACTIVE_CH1_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
_ACTIVE_CH2_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
_ACTIVE_CH3_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)


def _pipeline(**kwargs):
    contract = kwargs.get("contract")
    chapter_id = contract.chapter_key if contract is not None else "FIRST_MEETING_CAFE"
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    if "prompt_compiler" not in kwargs:
        kwargs["prompt_compiler"] = split_compiler(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    return ChapterModelPipeline(**kwargs)


def _json_bundle_compiler(chapter_id: str = "FIRST_MEETING_CAFE"):
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, chapter_id)
    json_bundle = replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION,
        ),
    )
    return split_compiler(bundle=json_bundle)


def _text_bundle_pipeline(*, dialogue_client: StubTextAuthorClient):
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    text_bundle = replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
        ),
    )
    return _pipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        prompt_compiler=split_compiler(bundle=text_bundle),
        r5_context=_r5_context(profile_revision="han-seoyun-first-meeting-r1"),
    )


class _StructuredOnlyDialogueClient:
    def __init__(self) -> None:
        self.calls = 0

    def complete_structured(self, request):
        self.calls += 1
        raise AssertionError("provider must not be called for an incompatible text bundle")


def _first_meeting_dialogue_input() -> DialoguePromptInput:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    return DialoguePromptInput(
        chapter_key=contract.chapter_key,
        scene_key=contract.scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=(),
        current_user_message="오늘 날씨가 좋네요.",
    )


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


def _active_persona() -> R5Persona:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        _ACTIVE_QUEST.persona_revision
    )
    assert isinstance(persona, R5_PERSONA_TYPES)
    return persona


def _active_profile(content) -> ChapterRelationshipProfileSpec:
    return _relationship_profile(content.binding.profile_revision)


def _active_pipeline(content, **kwargs) -> ChapterModelPipeline:
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    kwargs.setdefault(
        "prompt_compiler",
        compiler_for_bundle(
            content.prompt_bundle,
            content.prompt_frame,
            chapter_definition=content.definition,
        ),
    )
    return ChapterModelPipeline(**kwargs)


def _ch1_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        run_id="run-ch1",
        chapter_uid=ACTIVE_CH1_UID,
        resulting_stage=Stage.ACQUAINTANCE,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자 ch1"),
            ChatMessage(ChatRole.ASSISTANT, "과거 서윤 ch1"),
        ),
    )


def _ch2_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        run_id="run-ch2",
        chapter_uid=ACTIVE_CH2_UID,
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
    required_predecessors: tuple[UUID, ...] | None = None,
) -> R5SplitGenerationContext:
    return R5SplitGenerationContext(
        persona=_r5_persona(),
        relationship_profile=_relationship_profile(profile_revision),
        required_predecessors=(
            required_predecessors
            if required_predecessors is not None
            else tuple(archive.chapter_uid for archive in prior)
        ),
    )


def _active_r5_context(
    content,
    *,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    required_predecessors: tuple[UUID, ...] | None = None,
) -> R5SplitGenerationContext:
    return R5SplitGenerationContext(
        persona=_active_persona(),
        relationship_profile=_active_profile(content),
        required_predecessors=(
            required_predecessors
            if required_predecessors is not None
            else tuple(archive.chapter_uid for archive in prior)
        ),
    )


def test_generate_dialogue_text_path_streams_sentences_and_skips_repair() -> None:
    client = StubTextAuthorClient(["안녕하세요. 오늘 날씨 좋네요."])
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    sentences: list[str] = []

    result = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
        on_sentence=sentences.append,
    )

    assert result.dialogue == "안녕하세요. 오늘 날씨 좋네요."
    assert sentences == ["안녕하세요. ", "오늘 날씨 좋네요."]
    assert result.repaired is False
    assert result.attempt_count == 1
    assert len(client.requests) == 1
    assert client.requests[0].operation_name == "generate-character-dialogue"
    assert client.requests[0].metadata[:2] == (
        ("promptVersion", result.compiled_prompt.prompt_version),
        ("promptHash", result.compiled_prompt.prompt_hash),
    )


def test_plain_text_bundle_pipeline_rejects_structured_only_dialogue_before_provider_call() -> None:
    client = _StructuredOnlyDialogueClient()
    pipeline = _text_bundle_pipeline(dialogue_client=client)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="plain-text dialogue requires TextStreamingAuthorClient"):
        pipeline.generate_dialogue(
            persona=_r5_persona(),
            prompt_input=_first_meeting_dialogue_input(),
        )

    assert client.calls == 0


def test_plain_text_dialogue_forwards_each_provider_delta_before_final_validation() -> None:
    text = "안녕하세요. 반가워요."
    client = StubTextAuthorClient([text], delta_chunks=3)
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    deltas: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
        on_text_delta=deltas.append,
    )

    step = max(1, len(text) // 3)
    assert deltas == [text[start : start + step] for start in range(0, len(text), step)]
    assert generated.dialogue == text


def test_generate_dialogue_text_path_validation_failure_raises_without_second_call() -> None:
    client = StubTextAuthorClient(["지금 네 호감도는 25점이야."])
    pipeline = _text_bundle_pipeline(dialogue_client=client)

    with pytest.raises(SplitOutputValidationError):
        pipeline.generate_dialogue(
            persona=_r5_persona(),
            prompt_input=_first_meeting_dialogue_input(),
        )

    assert len(client.requests) == 1


def test_generate_dialogue_text_path_rejects_json_envelope_without_repair() -> None:
    client = StubTextAuthorClient(
        ['안녕하세요. {"schemaVersion": "character-dialogue-v1", "dialogue": "반가워요."}']
    )
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    sentences: list[str] = []

    with pytest.raises(SplitOutputValidationError) as exc:
        pipeline.generate_dialogue(
            persona=_r5_persona(),
            prompt_input=_first_meeting_dialogue_input(),
            on_sentence=sentences.append,
        )

    assert "DIALOGUE_FORMAT_INVALID" in exc.value.codes
    assert len(client.requests) == 1
    assert sentences == []


def test_generate_dialogue_json_path_still_repairs() -> None:
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "지금 네 호감도는 25점이야.",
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
        prompt_compiler=_json_bundle_compiler(),
        r5_context=_r5_context(profile_revision="han-seoyun-first-meeting-r1"),
    )

    result = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
    )

    assert result.dialogue == "저는 극장 불이 꺼질 때가 좋더라고요."
    assert result.repaired is True
    assert result.attempt_count == 2
    assert len(client.requests) == 2


class NeverCompilePromptCompiler:
    def __init__(self) -> None:
        self.called = False

    def compile_dialogue(self, **_kwargs) -> None:
        self.called = True
        raise AssertionError("r5 preflight must run before prompt compilation")


def test_user_final_writer_uses_explicit_contract_action() -> None:
    dialogue_client = StubStructuredAuthorClient([])
    final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "user-final-message-v1",
                "message": "혹시 다음 주에 저와 뮤지컬 같이 보러 가실래요?",
            }
        ]
    )
    pipeline = _pipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=final_client,
    )

    generated = pipeline.generate_user_final_message(
        history=(ChatMessage(ChatRole.USER, "저는 공연을 좋아해요."),),
        terminal_action=chapter_contract(
            ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
        ).terminal_action,
        character_display_name="한서윤",
        activity_display_name="뮤지컬",
    )

    assert generated.message.endswith("보러 가실래요?")
    assert final_client.requests[0].operation_name == "generate-user-final-message"
    assert "한서윤에게 다음에 뮤지컬에 함께 가자고" in final_client.requests[0].messages[-1].content


def test_text_only_dialogue_uses_separate_structured_user_final_client() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    text_bundle = replace(
        content.prompt_bundle,
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
            model_config_revision="dialogue-gemini-3-6-flash-native-minimal-v1",
        ),
    )
    dialogue_client = StubTextAuthorClient(["안녕하세요. 오늘 날씨 좋네요."])
    user_final_client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "user-final-message-v1",
                "message": "다음에 같이 뮤지컬 보러 가실래요?",
            }
        ]
    )
    pipeline = _pipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        user_final_client=user_final_client,
        user_final_model_config_version="dialogue-gemini-3-6-flash-minimal-v1",
        contract=content.contract,
        assets=content.assets,
        prompt_compiler=split_compiler(bundle=text_bundle),
        r5_context=_r5_context(profile_revision="han-seoyun-first-meeting-r1"),
    )

    dialogue = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
    )
    generated = pipeline.generate_user_final_message(
        history=(ChatMessage(ChatRole.USER, "저는 공연을 좋아해요."),),
        terminal_action=content.contract.terminal_action,
        character_display_name="한서윤",
        activity_display_name="뮤지컬",
    )

    assert dialogue.dialogue == "안녕하세요. 오늘 날씨 좋네요."
    assert generated.message == "다음에 같이 뮤지컬 보러 가실래요?"
    assert len(dialogue_client.requests) == 1
    assert isinstance(dialogue_client.requests[0], TextAuthorRequest)
    assert not hasattr(dialogue_client, "complete_structured")
    assert len(user_final_client.requests) == 1
    user_final_request = user_final_client.requests[0]
    assert isinstance(user_final_request, StructuredAuthorRequest)
    assert user_final_request.operation_name == "generate-user-final-message"
    assert user_final_request.model_config_version == ("dialogue-gemini-3-6-flash-minimal-v1")


def test_compiler_builds_the_user_final_message_prompt() -> None:
    compiler = split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    prompt = compiler.compile_user_final_message(
        history=(ChatMessage(ChatRole.USER, "저는 공연을 좋아해요."),),
        terminal_action=chapter_contract(
            ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
        ).terminal_action,
        character_display_name="한서윤",
        activity_display_name=None,
    )
    assert prompt.messages[0].role is ChatRole.SYSTEM
    # 캐릭터 중립 기본 활동명 폴백
    assert "한서윤에게 다음에 둘이 시간을 보낼 만한 곳에 함께 가자고" in (
        prompt.messages[1].content
    )
    assert prompt.repair_message.content.startswith("직전 출력은 최종 행동 대필 계약을 위반했다")


def test_compiler_repair_messages_use_the_frame_text() -> None:
    compiler = split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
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


def test_r5_three_model_calls_share_resolved_context_metadata() -> None:
    archive = _ch1_archive()
    prior = (archive,)
    content = _ACTIVE_CH2_CONTENT
    contract = content.contract
    profile = _active_profile(content)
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
    context = _active_r5_context(content, prior=prior)
    pipeline = _active_pipeline(
        content,
        dialogue_client=dialogue_client,
        assessor_client=assessor_client,
        final_dialogue_client=final_client,
        r5_context=context,
    )
    persona = context.persona
    assert pipeline.r5_context is context

    dialogue = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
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
            chapter_key=contract.chapter_key,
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
            chapter_key=contract.chapter_key,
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
            compiled.prior_chapter_uids,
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
            (str(ACTIVE_CH1_UID),),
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
            ("priorChapterUids", f'["{ACTIVE_CH1_UID}"]'),
            ("priorArchiveDigests", f'["{archive.digest}"]'),
            ("priorTranscriptMessageCount", "2"),
            ("currentHistoryMessageCount", "2"),
        )
    }


@pytest.mark.parametrize(
    ("speech_level", "mismatched_dialogue", "repair_dialogue"),
    (
        (
            SpeechLevel.POLITE_KOREAN,
            "나는 극장 불이 꺼질 때가 좋던데.",
            "저는 극장 불이 꺼질 때가 좋더라고요.",
        ),
        (
            SpeechLevel.CASUAL_KOREAN,
            "저는 극장 불이 꺼질 때가 좋더라고요.",
            "나는 극장 불이 꺼질 때가 좋던데.",
        ),
    ),
)
def test_r5_dialogue_does_not_hard_validate_profile_speech_level(
    speech_level: SpeechLevel,
    mismatched_dialogue: str,
    repair_dialogue: str,
) -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": mismatched_dialogue,
            },
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": repair_dialogue,
            },
        ]
    )
    context = _r5_context(profile_revision="han-seoyun-first-meeting-r1")
    context = replace(
        context,
        relationship_profile=replace(
            context.relationship_profile,
            speech_level=speech_level,
        ),
    )
    pipeline = _pipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        prompt_compiler=_json_bundle_compiler(contract.chapter_key),
        r5_context=context,
    )

    generated = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="공연을 볼 때 어떤 순간이 좋아요?",
        ),
    )

    assert generated.dialogue == mismatched_dialogue
    assert generated.attempt_count == 1
    assert generated.attempt_validation_codes == ((),)


@pytest.mark.parametrize(
    "profile",
    (
        replace(
            _relationship_profile("han-seoyun-first-meeting-r1"),
            speech_level=None,  # type: ignore[arg-type]
        ),
        replace(
            _relationship_profile("han-seoyun-first-meeting-r1"),
            chapter_key="FIRST_DATE_MUSICAL",
        ),
    ),
)
def test_r5_invalid_profile_fails_before_compile_or_author_call(
    profile: ChapterRelationshipProfileSpec,
) -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])

    with pytest.raises(ValueError):
        pipeline = _pipeline(
            dialogue_client=client,
            assessor_client=StubStructuredAuthorClient([]),
            final_dialogue_client=StubStructuredAuthorClient([]),
            contract=contract,
            r5_context=R5SplitGenerationContext(
                persona=_r5_persona(),
                relationship_profile=profile,
                required_predecessors=(),
            ),
            prompt_compiler=compiler,  # type: ignore[arg-type]
        )
        # speech level은 생성자가, chapter 불일치는 첫 호출이 잡는다 — 어느 쪽이든
        # 컴파일러와 provider에는 닿지 않는다는 것이 이 테스트의 주장이다.
        pipeline.generate_dialogue(
            persona=_r5_persona(),
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=(),
                current_user_message="공연도 자주 보세요?",
            ),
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
                chapter_key="FIRST_MEETING_CAFE",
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
    content = _ACTIVE_CH2_CONTENT
    contract = content.contract
    archive = _ch1_archive()
    context = _active_r5_context(content, prior=(archive,))
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    pipeline = _active_pipeline(
        content,
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        r5_context=context,
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="persona"):
        pipeline.generate_dialogue(
            persona=replace(context.persona, **persona_change),
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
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
        # 선행이 계약이 요구하는 챕터가 아니다.
        {"chapter_uid": ACTIVE_CH3_UID},
        # 마지막 선행이 남긴 단계가 이 챕터의 진입 단계와 어긋난다.
        {"resulting_stage": Stage.FLIRTING},
    ),
)
def test_r5_call_rejects_lineage_violations_before_compile_or_author_call(
    archive_change: dict[str, object],
) -> None:
    """파이프라인은 특정 전사를 pin하지 않는다 — 계보가 계약과 맞는지만 본다.

    run id나 대사 내용이 달라도 그 자체로는 거절 사유가 아니다. 그건 콘텐츠 버전이
    아니라 사용자별 상태이고, 파이프라인이 그것을 들고 있으면 캐시가 사용자별로 갈린다.
    """
    content = _ACTIVE_CH2_CONTENT
    contract = content.contract
    archive = _ch1_archive()
    context = _active_r5_context(content, prior=(archive,))
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    pipeline = _active_pipeline(
        content,
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        r5_context=context,
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="prior archive"):
        pipeline.generate_dialogue(
            persona=context.persona,
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="공연이 기대돼요.",
                prior_chapter_transcripts=(replace(archive, **archive_change),),
            ),
        )

    assert compiler.called is False
    assert client.requests == []


def test_r5_ch3_call_rejects_reordered_archives_before_compile_or_author_call() -> None:
    content = _ACTIVE_CH3_CONTENT
    contract = content.contract
    compiler = NeverCompilePromptCompiler()
    client = StubStructuredAuthorClient([])
    context = _active_r5_context(content, prior=(_ch1_archive(), _ch2_archive()))
    pipeline = _active_pipeline(
        content,
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        r5_context=context,
        prompt_compiler=compiler,  # type: ignore[arg-type]
    )

    with pytest.raises(ValueError, match="archive"):
        pipeline.generate_dialogue(
            persona=context.persona,
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message="공연이 기대돼요.",
                prior_chapter_transcripts=(_ch2_archive(), _ch1_archive()),
            ),
        )

    assert compiler.called is False
    assert client.requests == []


def test_r5_assessor_rejects_past_archive_text_as_current_evidence() -> None:
    content = _ACTIVE_CH2_CONTENT
    contract = content.contract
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
    pipeline = _active_pipeline(
        content,
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=client,
        final_dialogue_client=StubStructuredAuthorClient([]),
        r5_context=_active_r5_context(content, prior=(_ch1_archive(),)),
    )

    with pytest.raises(SplitOutputInvalidAfterRepair) as captured:
        pipeline.assess_turn(
            persona=_active_persona(),
            prompt_input=AssessmentPromptInput(
                chapter_key=contract.chapter_key,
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
    content = _ACTIVE_CH2_CONTENT
    contract = content.contract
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
    pipeline = _active_pipeline(
        content,
        dialogue_client=StubStructuredAuthorClient([]),
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=client,
        r5_context=_active_r5_context(content, prior=(_ch1_archive(),)),
    )

    generated = pipeline.generate_final_dialogue(
        persona=_active_persona(),
        prompt_input=FinalDialoguePromptInput(
            chapter_key=contract.chapter_key,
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




def test_hindi_danda_streams_complete_sentences_without_repair() -> None:
    text = "आपसे मिलकर अच्छा लगा। आज का दिन कैसा रहा?"
    client = StubTextAuthorClient([text])
    pipeline = _text_bundle_pipeline(dialogue_client=client)
    sentences: list[str] = []
    result = pipeline.generate_dialogue(
        persona=_r5_persona(),
        prompt_input=_first_meeting_dialogue_input(),
        on_sentence=sentences.append,
    )
    assert result.dialogue == text
    assert sentences == ["आपसे मिलकर अच्छा लगा। ", "आज का दिन कैसा रहा?"]
    assert result.repaired is False
    assert len(client.requests) == 1
