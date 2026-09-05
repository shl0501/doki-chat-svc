from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.gemini_native import _native_messages
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    FinalDialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_CH2_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
_CH1_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)


def _persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        quest_spec(ACTIVE_CHARACTER_UID).persona_revision
    )
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _profile(content=_CH2_CONTENT):
    return LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(content.binding.profile_revision)


def _v13_frame():
    revision = "split-frame-r5-v13"
    payload = json.loads(
        (PROJECT_ROOT / "data" / "prompt_frames" / f"{revision}.json").read_text(encoding="utf-8")
    )
    return parse_prompt_frame(revision, payload, "frame-digest")


def _v3_compiler(content=_CH2_CONTENT):
    frame = _v13_frame()
    bundle = replace(
        content.prompt_bundle,
        writer_register="v3",
        frame_revision=frame.revision,
    )
    return compiler_for_bundle(bundle, frame, chapter_definition=content.definition)


def _prior_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id="actor-test-session",
        run_id="actor-test-ch1",
        chapter_uid=ACTIVE_CH1_UID,
        resulting_stage=_CH2_CONTENT.contract.entry_stage,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자가 한 말"),
            ChatMessage(ChatRole.ASSISTANT, "과거 캐릭터가 한 말"),
        ),
    )


def test_bundle_parser_accepts_opt_in_actor_writer_register() -> None:
    revision = _CH2_CONTENT.prompt_bundle.revision
    payload = json.loads(
        (PROJECT_ROOT / "data" / "split_prompt_bundles" / f"{revision}.json").read_text(
            encoding="utf-8"
        )
    )
    payload["compilerOptions"]["writerRegister"] = "v3"
    payload["frameRevision"] = "split-frame-r5-v13"

    bundle = parse_split_prompt_bundle(revision, payload, "digest")

    assert bundle.writer_register == "v3"
    assert bundle.effective_frame_revision == "split-frame-r5-v13"


def test_v3_dialogue_has_one_actor_contract_and_only_real_character_history() -> None:
    persona = _persona()
    profile = _profile()
    history = (
        ChatMessage(ChatRole.USER, "이번 장면의 앞선 사용자 말"),
        ChatMessage(ChatRole.ASSISTANT, "이번 장면의 앞선 캐릭터 말"),
    )
    compiled = _v3_compiler().compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=DialoguePromptInput(
            chapter_key=_CH2_CONTENT.contract.chapter_key,
            scene_key=_CH2_CONTENT.contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="방금 사용자가 한 말",
            prior_chapter_transcripts=(_prior_archive(),),
            user_display_name="민준",
        ),
        contract=_CH2_CONTENT.contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    system_messages = tuple(
        message for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert len(system_messages) == 1
    actor_contract = system_messages[0].content
    assert actor_contract.count(f"[ACTOR: {persona.display_name}]") == 1
    assert "Iris" not in actor_contract
    assert persona.canon.facts[0] in actor_contract
    assert persona.core_psyche.needs[0].text in actor_contract
    assert persona.expression.voice[0] in actor_contract
    assert persona.life_material.conversation_material[0] in actor_contract
    assert profile.entry_posture[0] in actor_contract
    assert profile.addressee_stance in actor_contract
    for loop_ref in profile.enabled_loop_refs:
        assert loop_ref in actor_contract
    for scene_fact in _CH2_CONTENT.assets.scene_facts:
        assert scene_fact in actor_contract

    assert tuple(
        message.content for message in compiled.messages if message.role is ChatRole.ASSISTANT
    ) == (
        "과거 캐릭터가 한 말\n[ARCHIVED_DIALOGUE_END]",
        "이번 장면의 앞선 캐릭터 말\n[CURRENT_DIALOGUE_HISTORY_END]",
    )
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, "방금 사용자가 한 말")


def test_v3_history_boundaries_survive_gemini_system_hoisting() -> None:
    history = (
        ChatMessage(ChatRole.USER, "현재 기록 사용자"),
        ChatMessage(ChatRole.ASSISTANT, "현재 기록 캐릭터"),
    )
    compiled = _v3_compiler().compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile(),
        prompt_input=DialoguePromptInput(
            chapter_key=_CH2_CONTENT.contract.chapter_key,
            scene_key=_CH2_CONTENT.contract.scene_key,
            meeting_context=None,
            history=history,
            current_user_message="현재 입력",
            prior_chapter_transcripts=(_prior_archive(),),
        ),
        contract=_CH2_CONTENT.contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    system_instruction, native_contents = _native_messages(compiled.messages)
    native_texts = tuple(content.parts[0].text for content in native_contents)

    assert system_instruction is not None
    assert "[ARCHIVED_DIALOGUE_START]" not in system_instruction
    assert "[CURRENT_DIALOGUE_HISTORY_START]" not in system_instruction
    assert native_texts == (
        f"[ARCHIVED_DIALOGUE_START: {ACTIVE_CH1_UID}]\n과거 사용자가 한 말",
        "과거 캐릭터가 한 말\n[ARCHIVED_DIALOGUE_END]",
        "[CURRENT_DIALOGUE_HISTORY_START]\n현재 기록 사용자",
        "현재 기록 캐릭터\n[CURRENT_DIALOGUE_HISTORY_END]",
        "현재 입력",
    )


def test_v3_preserves_both_boundaries_for_an_opening_only_history() -> None:
    compiled = _v3_compiler().compile_dialogue(
        persona=_persona(),
        relationship_profile=_profile(),
        prompt_input=DialoguePromptInput(
            chapter_key=_CH2_CONTENT.contract.chapter_key,
            scene_key=_CH2_CONTENT.contract.scene_key,
            meeting_context=None,
            history=(ChatMessage(ChatRole.ASSISTANT, "이 장면에서 먼저 건넨 말"),),
            current_user_message="그 말에 대한 사용자 답",
            prior_chapter_transcripts=(_prior_archive(),),
        ),
        contract=_CH2_CONTENT.contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    opening = next(
        message.content
        for message in compiled.messages
        if "이 장면에서 먼저 건넨 말" in message.content
    )
    assert opening == (
        "[CURRENT_DIALOGUE_HISTORY_START]\n이 장면에서 먼저 건넨 말\n[CURRENT_DIALOGUE_HISTORY_END]"
    )


def test_v3_opening_grounds_an_empty_session_in_the_established_scene() -> None:
    compiled = _v3_compiler(_CH1_CONTENT).compile_opening(
        persona=_persona(),
        relationship_profile=_profile(_CH1_CONTENT),
        prompt_input=OpeningPromptInput(
            chapter_key=_CH1_CONTENT.contract.chapter_key,
            scene_key=_CH1_CONTENT.contract.scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            user_display_name="민준",
        ),
        contract=_CH1_CONTENT.contract,
        assets=_CH1_CONTENT.assets,
        required_predecessors=(),
    )

    system_messages = tuple(
        message for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert len(system_messages) == 1
    system_contract = system_messages[0].content
    assert "사용자는 이 세션에서 아직 아무 말이나 행동을 하지 않았다" in system_contract
    assert "현재 history만 이 장면에서 이미 오간 말" in system_contract
    for scene_fact in _CH1_CONTENT.assets.scene_facts:
        assert scene_fact in system_contract
    assert not any(message.role is ChatRole.ASSISTANT for message in compiled.messages)
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, "[WRITE_SESSION_OPENING]")


def test_v3_final_keeps_the_engine_act_inside_the_same_actor_contract() -> None:
    history = (
        ChatMessage(ChatRole.USER, "이번 장면 사용자 기록"),
        ChatMessage(ChatRole.ASSISTANT, "이번 장면 캐릭터 기록"),
    )
    proposal = "앞으로도 계속 만나고 싶어요."
    compiled = _v3_compiler().compile_final_dialogue(
        persona=_persona(),
        relationship_profile=_profile(),
        prompt_input=FinalDialoguePromptInput(
            chapter_key=_CH2_CONTENT.contract.chapter_key,
            scene_key=_CH2_CONTENT.contract.scene_key,
            meeting_context=None,
            history=history,
            user_proposal=proposal,
            outcome=ChapterOutcome.PASS,
            required_character_act=ObjectiveAct.ACCEPT,
            response_context="상대의 제안을 받아들이고 관계를 이어 간다.",
            prior_chapter_transcripts=(_prior_archive(),),
            user_display_name="민준",
        ),
        contract=_CH2_CONTENT.contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    system_messages = tuple(
        message for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert len(system_messages) == 1
    assert "requiredCharacterAct=ACCEPT" in system_messages[0].content
    assert "requiredCharacterAct는 반드시 ACCEPT" in system_messages[0].content
    assert tuple(
        message.content for message in compiled.messages if message.role is ChatRole.ASSISTANT
    ) == (
        "과거 캐릭터가 한 말\n[ARCHIVED_DIALOGUE_END]",
        "이번 장면 캐릭터 기록\n[CURRENT_DIALOGUE_HISTORY_END]",
    )
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, proposal)
    assert compiled.response_schema is not None
    assert compiled.response_schema["properties"]["requiredCharacterAct"] == {"const": "ACCEPT"}
