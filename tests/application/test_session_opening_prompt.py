from __future__ import annotations

import json
from dataclasses import replace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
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
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_SCHEMA_VERSION,
    OPENING_SENTENCE_CEILING,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame, render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    R5_PERSONA_TYPES,
    PersonaSpecV5,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    SESSION_OPENING_COMPILER_VERSION,
    DialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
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
DATA = PROJECT_ROOT / "data" / "prompt_frames"
FROZEN_CH1_DIALOGUE_HASH = "515004c6cf7b0e58c23e0b65703da5c22c347a32a935ae5621adda928118199c"


def _r5() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _profile(revision: str) -> ChapterRelationshipProfileSpec:
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(revision)


def _active_r5() -> R5Persona:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        quest_spec(ACTIVE_CHARACTER_UID).persona_revision
    )
    assert isinstance(persona, R5_PERSONA_TYPES)
    return persona


def _active_profile(content) -> ChapterRelationshipProfileSpec:
    return _profile(content.binding.profile_revision)


def _v9_frame():
    payload = json.loads((DATA / "split-frame-r5-v10.json").read_text(encoding="utf-8"))
    return parse_prompt_frame("split-frame-r5-v10", payload, "digest")


def _v9_compiler(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
):
    content = archived_chapter_content(quest_revision, chapter_key)
    bundle = replace(content.prompt_bundle, frame_revision="split-frame-r5-v10")
    return compiler_for_bundle(
        bundle,
        _v9_frame(),
        chapter_definition=content.definition,
    )


def _active_v9_compiler(content):
    return compiler_for_bundle(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    )


def _opening_input(
    *,
    chapter_key: str,
    scene_key: str,
    meeting_context: MeetingContext | None,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    user_display_name: str | None = "민준",
) -> OpeningPromptInput:
    return OpeningPromptInput(
        chapter_key=chapter_key,
        scene_key=scene_key,
        meeting_context=meeting_context,
        prior_chapter_transcripts=prior,
        user_display_name=user_display_name,
    )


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


def _r5_context(
    *,
    profile_revision: str,
    prior: tuple[ChapterDialogueArchive, ...] = (),
    required_predecessors: tuple[UUID, ...] | None = None,
) -> R5SplitGenerationContext:
    return R5SplitGenerationContext(
        persona=_r5(),
        relationship_profile=_profile(profile_revision),
        required_predecessors=(
            required_predecessors
            if required_predecessors is not None
            else tuple(archive.chapter_uid for archive in prior)
        ),
    )


def test_opening_prompt_input_rejects_blank_chapter_scene_and_name() -> None:
    with pytest.raises(ValueError, match="chapter_key and scene_key must not be empty"):
        OpeningPromptInput(
            chapter_key=" ",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=None,
        )
    with pytest.raises(ValueError, match="chapter_key and scene_key must not be empty"):
        OpeningPromptInput(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="",
            meeting_context=None,
        )
    with pytest.raises(ValueError, match="user display name must not be blank"):
        OpeningPromptInput(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=None,
            user_display_name="   ",
        )


def test_compile_opening_omits_inworld_current_user_and_user_trigger_blocks() -> None:
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    contract = content.contract
    frame = content.prompt_frame
    compiled = _active_v9_compiler(content).compile_opening(
        persona=_active_r5(),
        relationship_profile=_active_profile(content),
        prompt_input=_opening_input(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            prior=(_ch1_archive(),),
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )
    wire = "\n".join(message.content for message in compiled.messages)
    assert "[REACTION_LOGIC]" not in wire
    if frame.writer.loop_application_rules is not None:
        assert frame.writer.loop_application_rules not in wire
    assert frame.writer.normal_turn_block not in wire
    assert "[BEHAVIOR_LOOP_APPLICATION]" not in wire
    assert "[NORMAL_DIALOGUE_TURN]" not in wire
    assert compiled.messages[-1].role is ChatRole.USER
    assert compiled.messages[-1].content == "[WRITE_SESSION_OPENING]"
    rendered = render_field(
        frame.writer.opening_turn_block or "",
        character_name=_active_r5().display_name,
    )
    assert rendered in next(
        message.content for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert _active_profile(content).addressee_stance in wire
    user_contents = [
        message.content for message in compiled.messages if message.role is ChatRole.USER
    ]
    assert "현재 사용자 발화" not in user_contents
    assert compiled.current_history_message_count == 0


def test_compile_opening_includes_archive_meeting_persona_and_profile() -> None:
    ch1_content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    ch1 = ch1_content.contract
    compiled_ch1 = _active_v9_compiler(ch1_content).compile_opening(
        persona=_active_r5(),
        relationship_profile=_active_profile(ch1_content),
        prompt_input=_opening_input(
            chapter_key=ch1.chapter_key,
            scene_key=ch1.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
        contract=ch1,
        assets=ch1_content.assets,
        required_predecessors=(),
    )
    ch1_wire = "\n".join(message.content for message in compiled_ch1.messages)
    assert _active_r5().display_name in ch1_wire
    assert "[CURRENT_RELATIONSHIP:" in ch1_wire
    assert "meeting_context=ARRANGED_INTRODUCTION" in ch1_wire

    ch2_content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
    ch2 = ch2_content.contract
    compiled_ch2 = _active_v9_compiler(ch2_content).compile_opening(
        persona=_active_r5(),
        relationship_profile=_active_profile(ch2_content),
        prompt_input=_opening_input(
            chapter_key=ch2.chapter_key,
            scene_key=ch2.scene_key,
            meeting_context=None,
            prior=(_ch1_archive(),),
        ),
        contract=ch2,
        assets=ch2_content.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )
    ch2_wire = "\n".join(message.content for message in compiled_ch2.messages)
    archive_reference = next(
        message
        for message in compiled_ch2.messages
        if message.content.startswith("[ARCHIVED_DIALOGUE_REFERENCE]\n")
    )
    start = archive_reference.content.index("{")
    end = archive_reference.content.rindex("}") + 1
    assert archive_reference.role is ChatRole.USER
    assert json.loads(archive_reference.content[start:end]) == _ch1_archive().as_dict()
    assert "[CURRENT_RELATIONSHIP:" in ch2_wire


def test_compile_opening_prompt_version_names_compiler_and_v9_frame() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiled = _v9_compiler().compile_opening(
        persona=_r5(),
        relationship_profile=_profile("han-seoyun-first-meeting-r1"),
        prompt_input=_opening_input(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
        contract=content.contract,
        assets=content.assets,
        required_predecessors=(),
    )
    assert compiled.prompt_version == (
        f"{content.prompt_bundle.dialogue.prompt_version}"
        f"+{SESSION_OPENING_COMPILER_VERSION}+split-frame-r5-v10"
    )
    assert compiled.prompt_frame_revision == "split-frame-r5-v10"
    assert compiled.response_schema_version == (
        content.prompt_bundle.dialogue.response_schema_version
    )
    assert compiled.model_config_version == (content.prompt_bundle.dialogue.model_config_revision)


def test_compile_opening_rejects_v8_frame() -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError, match="opening prompt frame is unavailable"):
        split_compiler().compile_opening(
            persona=_r5(),
            relationship_profile=_profile("han-seoyun-first-meeting-r1"),
            prompt_input=_opening_input(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            ),
            contract=contract,
            assets=load_chapter_assets(contract.chapter_key),
            required_predecessors=(),
        )


def test_compile_dialogue_frozen_prompt_hash_is_unchanged() -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiled = split_compiler().compile_dialogue(
        persona=_r5(),
        relationship_profile=_profile("han-seoyun-first-meeting-r1"),
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="현재 사용자 발화",
        ),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_key),
        required_predecessors=(),
    )
    assert compiled.prompt_hash == FROZEN_CH1_DIALOGUE_HASH
    assert compiled.prompt_frame_revision == "split-frame-r5-v8"


class _BoomDialogueVerifier:
    def verify_dialogue(self, **_kwargs) -> None:
        raise AssertionError("opening must not verify dialogue managed prompts")


def _opening_pipeline(*, dialogue_client, prompt_compiler=None, verifier=None):
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    return ChapterModelPipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        prompt_compiler=prompt_compiler or _v9_compiler(),
        r5_context=_r5_context(profile_revision="han-seoyun-first-meeting-r1"),
        dialogue_prompt_verifier=verifier,
    )


# Openings are kept short by the writer frame's spoken-register norm; the validator only
# rejects a model that ignores it and monologues past the ceiling. These cases exercise
# that ceiling, so they must stay above it rather than merely exceeding two sentences.
_RUNAWAY_OPENING = " ".join(f"문장 {index}이에요." for index in range(OPENING_SENTENCE_CEILING + 1))


def test_generate_opening_plain_text_uses_session_opening_operation_once() -> None:
    client = StubTextAuthorClient(["안녕하세요. 오늘 날씨 좋네요."])
    pipeline = _opening_pipeline(dialogue_client=client)
    result = pipeline.generate_opening(
        persona=_r5(),
        prompt_input=_opening_input(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
    )
    assert result.dialogue == "안녕하세요. 오늘 날씨 좋네요."
    assert result.repaired is False
    assert result.attempt_count == 1
    assert len(client.requests) == 1
    assert client.requests[0].operation_name == "generate-session-opening"
    assert "+session-opening-v1+split-frame-r5-v10" in result.compiled_prompt.prompt_version


def test_generate_opening_plain_text_does_not_repair() -> None:
    client = StubTextAuthorClient([_RUNAWAY_OPENING])
    pipeline = _opening_pipeline(dialogue_client=client)
    with pytest.raises(SplitOutputValidationError) as captured:
        pipeline.generate_opening(
            persona=_r5(),
            prompt_input=_opening_input(
                chapter_key="FIRST_MEETING_CAFE",
                scene_key="CAFE_FIRST_MEETING",
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            ),
        )
    assert captured.value.codes == ("OPENING_SENTENCE_COUNT_INVALID",)
    assert len(client.requests) == 1


def test_generate_opening_structured_repair_uses_opening_repair_operation() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    json_bundle = replace(
        replace(content.prompt_bundle, frame_revision="split-frame-r5-v10"),
        dialogue=replace(
            content.prompt_bundle.dialogue,
            response_schema_version=CHARACTER_DIALOGUE_SCHEMA_VERSION,
        ),
    )
    compiler = compiler_for_bundle(json_bundle, _v9_frame(), chapter_definition=content.definition)
    client = StubStructuredAuthorClient(
        [
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": _RUNAWAY_OPENING,
            },
            {
                "schemaVersion": "character-dialogue-v1",
                "dialogue": "안녕하세요. 반가워요.",
            },
        ]
    )
    pipeline = _opening_pipeline(dialogue_client=client, prompt_compiler=compiler)
    result = pipeline.generate_opening(
        persona=_r5(),
        prompt_input=_opening_input(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
    )
    assert result.dialogue == "안녕하세요. 반가워요."
    assert result.repaired is True
    assert [request.operation_name for request in client.requests] == [
        "generate-session-opening",
        "generate-session-opening.repair",
    ]


def test_generate_opening_does_not_call_dialogue_managed_prompt_verifier() -> None:
    client = StubTextAuthorClient(["안녕하세요."])
    pipeline = _opening_pipeline(
        dialogue_client=client,
        verifier=_BoomDialogueVerifier(),
    )
    result = pipeline.generate_opening(
        persona=_r5(),
        prompt_input=_opening_input(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        ),
    )
    assert result.dialogue == "안녕하세요."
