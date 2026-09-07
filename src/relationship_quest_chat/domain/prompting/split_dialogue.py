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
from relationship_quest_chat.domain.prompting.frame import PromptFrame, render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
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
    persona: PersonaSpecV5,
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
    if writer_register == "v3":
        current_turn = dialogue_turn_block(frame=frame, bundle=bundle, persona=persona)
        if writer.current_response_priority is not None:
            current_turn += "\n" + render_field(
                writer.current_response_priority,
                character_name=persona.display_name,
                character_voice="\n".join(f"- {line}" for line in persona.expression.voice),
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
                    bundle.dialogue.contract + "\n\n" + writer.loop_application_rules,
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
                bundle.dialogue.contract + "\n\n" + writer.loop_application_rules,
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
