from __future__ import annotations

import json
from dataclasses import replace

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame, render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    FinalDialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    archived_chapter_content,
    chapter_content,
    quest_spec,
)
from tests.support.legacy_personas import last_v5_persona
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT
_CH2_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH2_UID)
_CH1_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)


def _persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        quest_spec(ACTIVE_CHARACTER_UID).persona_revision
    )
    # 옛 frame 경로를 재현하므로 활성 persona가 v6이면 마지막으로 pin됐던 v5와 짝짓는다.
    return last_v5_persona(persona)


def _profile(content=_CH2_CONTENT):
    # 이 파일은 옛 frame(v12·v13)으로 actor 계약을 재현한다.
    return last_v2_profile(
        LocalRelationshipProfileRegistry(PROJECT_ROOT / "data" / "relationship_profiles").resolve(
            content.binding.profile_revision
        )
    )


def _v13_frame():
    revision = "split-frame-r5-v13"
    payload = json.loads(
        (PROJECT_ROOT / "data" / "prompt_frames" / f"{revision}.json").read_text(encoding="utf-8")
    )
    return parse_prompt_frame(revision, payload, "frame-digest")


def _v12_frame():
    revision = "split-frame-r5-v12"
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


def _v2_compiler(content=_CH2_CONTENT):
    frame = _v12_frame()
    bundle = replace(
        content.prompt_bundle,
        writer_register="v2",
        frame_revision=frame.revision,
    )
    return compiler_for_bundle(bundle, frame, chapter_definition=content.definition)


def _prior_archive() -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        run_id="actor-test-ch1",
        chapter_uid=ACTIVE_CH1_UID,
        resulting_stage=_CH2_CONTENT.contract.entry_stage,
        messages=(
            ChatMessage(ChatRole.USER, "과거 사용자가 한 말"),
            ChatMessage(ChatRole.ASSISTANT, "과거 캐릭터가 한 말"),
        ),
    )


def _system_contract(compiled) -> str:
    system_messages = tuple(
        message.content for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    assert len(system_messages) == 1
    return system_messages[0]


def test_v13_renders_character_name_without_attaching_korean_particles() -> None:
    frame = _v13_frame()
    name = "박세라"
    rendered = "\n".join(
        (
            render_field(frame.writer.author_frame, character_name=name),
            render_field(frame.writer.normal_turn_block, character_name=name),
            render_field(frame.writer.opening_turn_block or "", character_name=name),
            *(
                render_field(
                    frame.context.character_context.speech_level_block(level),
                    character_name=name,
                    addressee_stance="테스트 거리감",
                )
                for level in ("POLITE_KOREAN", "CASUAL_KOREAN", "FLEXIBLE")
            ),
        )
    )

    assert f"캐릭터 이름: {name}" in rendered
    assert f"{name}은(는)" not in rendered
    assert f"{name}이 먼저" not in rendered
    assert f"{name}으로" not in rendered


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


def test_v3_resolves_voice_priority_from_the_selected_persona_without_recursive_substitution():
    revision = "split-frame-r5-v13"
    payload = json.loads((PROJECT_ROOT / "data/prompt_frames" / f"{revision}.json").read_text())
    payload["writer"]["currentResponsePriority"] = (
        "[VOICE_REMINDER]\n{character_name}\n{character_voice}\n[REMINDER_END]"
    )
    frame = parse_prompt_frame(revision, payload, "voice-template-test")
    persona = _persona()
    persona = replace(
        persona,
        expression=replace(persona.expression, voice=("짧게 묻고 멈춘다. {literal}",)),
    )
    content = _CH1_CONTENT
    bundle = replace(content.prompt_bundle, writer_register="v3", frame_revision=revision)
    compiled = compiler_for_bundle(
        bundle, frame, chapter_definition=content.definition
    ).compile_dialogue(
        persona=persona,
        relationship_profile=_profile(content),
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="무슨 뜻이에요?",
        ),
        contract=content.contract,
        assets=content.assets,
        required_predecessors=(),
    )
    system = _system_contract(compiled)
    assert ("[VOICE_REMINDER]\n이서연\n- 짧게 묻고 멈춘다. {literal}\n[REMINDER_END]") in system
    assert "{character_voice}" not in system
    assert system.index("[VOICE_REMINDER]") < system.index("[ACTIVE_SPEECH_LEVEL:")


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


def test_v3_marks_current_history_state_and_reasserts_the_literal_profile_register() -> None:
    persona = _persona()
    profile = _profile()
    compiler = _v3_compiler()

    def compile_with(history: tuple[ChatMessage, ...]):
        return compiler.compile_dialogue(
            persona=persona,
            relationship_profile=profile,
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

    empty_contract = _system_contract(compile_with(()))
    present_contract = _system_contract(
        compile_with((ChatMessage(ChatRole.USER, "기록에 있는 정확한 사용자 말"),))
    )

    assert "[CURRENT_HISTORY_STATUS: EMPTY]" in empty_contract
    assert "[CURRENT_HISTORY_STATUS: PRESENT]" not in empty_contract
    assert "[CURRENT_HISTORY_STATUS: PRESENT]" in present_contract
    assert "[CURRENT_HISTORY_STATUS: EMPTY]" not in present_contract

    active_register = f"[ACTIVE_SPEECH_LEVEL: {profile.speech_level.value}]"
    assert active_register in present_contract
    assert present_contract.index(active_register) > present_contract.index("[CURRENT_TURN]")
    assert profile.addressee_stance in present_contract[present_contract.index(active_register) :]


def test_v3_normal_turn_prioritizes_user_boundary_directness_and_history_owned_recall() -> None:
    profile = _profile()
    compiled = _v3_compiler().compile_dialogue(
        persona=_persona(),
        relationship_profile=profile,
        prompt_input=DialoguePromptInput(
            chapter_key=_CH2_CONTENT.contract.chapter_key,
            scene_key=_CH2_CONTENT.contract.scene_key,
            meeting_context=None,
            history=(
                ChatMessage(ChatRole.ASSISTANT, "실제 캐릭터 발화"),
                ChatMessage(ChatRole.USER, "실제 사용자 발화"),
            ),
            current_user_message="현재 사용자 입력",
            prior_chapter_transcripts=(_prior_archive(),),
        ),
        contract=_CH2_CONTENT.contract,
        assets=_CH2_CONTENT.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    contract = _system_contract(compiled)
    priority_start = contract.index("[CURRENT_RESPONSE_PRIORITY]")
    active_register = contract.index(f"[ACTIVE_SPEECH_LEVEL: {profile.speech_level.value}]")

    assert contract.index("[CURRENT_TURN]") < priority_start < active_register
    priority = contract[priority_start:active_register]
    assert all(term in priority for term in ("설득", "이유", "조건", "자기 진단", "결함 고백"))
    assert "여러 반응 고리" in priority
    assert all(term in priority for term in ("CURRENT_DIALOGUE_HISTORY", "user", "assistant"))
    assert "persona" in priority
    assert all(term in priority for term in ("노골적 성적 요청", "혐오 요청", "비노골적", "비혐오"))
    assert all(term not in priority for term in ("정책", "운영자", "서비스 거절"))


def test_v13_normal_priorities_do_not_change_v2_dialogue_wire() -> None:
    # Compatibility is defined by exact historical pins, not the active catalog.
    content = archived_chapter_content("lee-seoyeon-quest-v13", "LEE_SEOYEON_FIRST_DATE_EXHIBITION")
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("lee-seoyeon-r8")
    compiled = _v2_compiler(content).compile_dialogue(
        persona=persona,
        relationship_profile=_profile(content),
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=None,
            history=(ChatMessage(ChatRole.USER, "기록된 사용자 발화"),),
            current_user_message="현재 사용자 발화",
            prior_chapter_transcripts=(_prior_archive(),),
        ),
        contract=content.contract,
        assets=content.assets,
        required_predecessors=(ACTIVE_CH1_UID,),
    )

    assert compiled.prompt_frame_revision == "split-frame-r5-v12"
    assert "[CURRENT_RESPONSE_PRIORITY]" not in "\n".join(
        message.content for message in compiled.messages
    )
    assert compiled.prompt_hash == (
        "2b4b298526f9ee86439d14fb7e9b94ff925551f234d021ec826b198751ff1201"
    )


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

    system_instruction = "\n".join(
        message.content for message in compiled.messages if message.role is ChatRole.SYSTEM
    )
    native_texts = tuple(
        message.content for message in compiled.messages if message.role is not ChatRole.SYSTEM
    )

    assert system_instruction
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
    system_contract = system_messages[0].content
    assert "requiredCharacterAct=ACCEPT" in system_contract
    assert "requiredCharacterAct는 반드시 ACCEPT" in system_contract
    assert "[CURRENT_RESPONSE_PRIORITY]" not in system_contract
    active_register = f"[ACTIVE_SPEECH_LEVEL: {_profile().speech_level.value}]"
    assert system_contract.index(active_register) > system_contract.index("[WRITE_FINAL_TURN]")
    assert tuple(
        message.content for message in compiled.messages if message.role is ChatRole.ASSISTANT
    ) == (
        "과거 캐릭터가 한 말\n[ARCHIVED_DIALOGUE_END]",
        "이번 장면 캐릭터 기록\n[CURRENT_DIALOGUE_HISTORY_END]",
    )
    assert compiled.messages[-1] == ChatMessage(ChatRole.USER, proposal)
    assert compiled.response_schema is not None
    assert compiled.response_schema["properties"]["requiredCharacterAct"] == {"const": "ACCEPT"}
