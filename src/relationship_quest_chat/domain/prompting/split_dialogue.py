"""r5 normal-turn dialogue writer compile path."""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_JSON_SCHEMA,
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.prompting.actor_dialogue import (
    actor_dialogue_evidence_messages,
    actor_system_message,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import (
    PromptFrame,
    PromptFrameError,
    render_field,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import R5Persona, persona_voice
from relationship_quest_chat.domain.prompting.observation import render_observation_block
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split_inputs import (
    DialoguePromptInput,
    SplitCompiledPrompt,
    compiled_prompt,
    modular_metadata,
    resolve_modular_context,
)
from relationship_quest_chat.domain.prompting.split_writer import (
    MeetingContextFactResolver,
    character_context_messages,
    dialogue_output_contract,
    dialogue_turn_block,
    r5_author_frame_text,
)


def compile_dialogue_prompt(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    writer_register: str,
    persona: R5Persona,
    relationship_profile: ChapterRelationshipProfileSpec,
    prompt_input: DialoguePromptInput,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    model_config_version: str,
    meeting_context_fact: MeetingContextFactResolver,
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
    chapter_uid: UUID | None = None,
) -> SplitCompiledPrompt:
    context = resolve_modular_context(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prompt_input=prompt_input,
        carryover_policy=carryover_policy,
        required_predecessors=required_predecessors,
        chapter_uid=chapter_uid,
    )
    writer = frame.writer
    # 고리를 쓰지 않는 frame이면 장면 계약만 남기고 고리 적용 규칙은 붙이지 않는다.
    contract_block = (
        bundle.dialogue.contract
        if writer.loop_application_rules is None
        else bundle.dialogue.contract + "\n\n" + writer.loop_application_rules
    )
    if writer_register == "v3":
        current_turn = dialogue_turn_block(frame=frame, bundle=bundle, persona=persona)
        if writer.current_response_priority is not None:
            current_turn += "\n" + render_field(
                writer.current_response_priority,
                character_name=persona.display_name,
                character_voice="\n".join(f"- {line}" for line in persona_voice(persona)),
            )
        messages = (
            actor_system_message(
                frame=frame,
                persona=persona,
                context=context,
                meeting_context=prompt_input.meeting_context,
                meeting_context_fact=meeting_context_fact,
                user_display_name=prompt_input.user_display_name,
                history=prompt_input.history,
                role_blocks=(
                    contract_block,
                    dialogue_output_contract(
                        frame,
                        schema_version=bundle.dialogue.response_schema_version,
                    ),
                    current_turn,
                ),
            ),
            *actor_dialogue_evidence_messages(
                context=context,
                history=prompt_input.history,
                archive_reference_template=frame.context.archived_dialogue_reference,
            ),
            ChatMessage(ChatRole.USER, prompt_input.current_user_message.strip()),
        )
    else:
        messages = (
            ChatMessage(
                ChatRole.USER,
                r5_author_frame_text(
                    frame=frame,
                    display_name=persona.display_name,
                    writer_register=writer_register,
                    user_display_name=prompt_input.user_display_name,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, writer.author_acceptance),
            *character_context_messages(
                frame=frame,
                persona=persona,
                context=context,
                meeting_context=prompt_input.meeting_context,
                meeting_context_fact=meeting_context_fact,
            ),
            ChatMessage(
                ChatRole.USER,
                contract_block,
            ),
            ChatMessage(ChatRole.ASSISTANT, writer.service_acceptance),
            ChatMessage(
                ChatRole.USER,
                dialogue_output_contract(
                    frame,
                    schema_version=bundle.dialogue.response_schema_version,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, writer.output_acceptance),
            *prompt_input.history,
            ChatMessage(
                ChatRole.SYSTEM,
                "[CURRENT_BEAT / WRITE_CURRENT_TURN]\n"
                + dialogue_turn_block(frame=frame, bundle=bundle, persona=persona),
            ),
            ChatMessage(ChatRole.USER, prompt_input.current_user_message.strip()),
        )
    mood_block = mood_turn_message(
        frame=frame,
        persona=persona,
        relationship_profile=relationship_profile,
        prompt_input=prompt_input,
    )
    # 앞쪽 긴 시스템 프롬프트는 매 턴 같게 두고(캐시), 턴마다 바뀌는 블록은 사용자
    # 마지막 말 바로 앞에만 둔다. 순서는 지금 마음 → 카메라 관찰 → 사용자 말이다.
    turn_blocks = tuple(
        block
        for block in (mood_block, observation_turn_message(prompt_input))
        if block is not None
    )
    if turn_blocks:
        messages = (*messages[:-1], *turn_blocks, messages[-1])
    return compiled_prompt(
        messages=messages,
        prompt_version=bundle.dialogue.prompt_version,
        response_schema_version=bundle.dialogue.response_schema_version,
        response_schema=(
            None
            if bundle.dialogue.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
            else CHARACTER_DIALOGUE_JSON_SCHEMA
        ),
        model_config_version=model_config_version,
        prompt_frame_revision=frame.revision,
        prompt_frame_digest=frame.source_digest,
        speech_edit_policy=frame.writer.speech_edit_policy,
        **modular_metadata(context, history=prompt_input.history),
    )


__all__ = ["compile_dialogue_prompt"]


def observation_turn_message(prompt_input: DialoguePromptInput) -> ChatMessage | None:
    """이번 턴 카메라 관찰 SYSTEM 블록. 관찰이 없으면 None이라 wire가 지금과 같다."""

    text = render_observation_block(prompt_input.observation, prompt_input.observation_locale)
    return None if text is None else ChatMessage(ChatRole.SYSTEM, text)


def mood_turn_message(
    *,
    frame: PromptFrame,
    persona: R5Persona,
    relationship_profile: ChapterRelationshipProfileSpec,
    prompt_input: DialoguePromptInput,
) -> ChatMessage | None:
    """관계 설정 v3의 원하는 것·이유·말하는 방식과 지금 마음을 한 SYSTEM 블록으로 만든다.

    frame과 관계 설정은 함께 바뀌어야 한다. 한쪽만 있으면 저작 오류이므로 실패한다.
    """

    template = frame.writer.mood_turn_block
    mood_range = relationship_profile.mood_range
    if template is None and mood_range is None:
        return None
    if template is None or mood_range is None:
        raise PromptFrameError(
            "writer.moodTurnBlock and a v3 relationship profile moodRange must come together"
        )
    scene_frame = " ".join(
        text
        for text in (
            relationship_profile.scene_want,
            relationship_profile.presence_reason,
            relationship_profile.speaking_way,
        )
        if text
    )
    current_mood = mood_range.text(prompt_input.mood)
    if relationship_profile.trusted_story is not None:
        current_mood += " " + relationship_profile.trusted_story
    return ChatMessage(
        ChatRole.SYSTEM,
        render_field(
            template,
            character_name=persona.display_name,
            scene_frame=scene_frame,
            current_mood=current_mood,
        ),
    )
