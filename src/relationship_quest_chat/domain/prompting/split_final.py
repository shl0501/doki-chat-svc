"""r5 final-chapter dialogue writer compile path (settlement-driven, act is fixed)."""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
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
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
    compiled_prompt,
    modular_metadata,
    resolve_modular_context,
)
from relationship_quest_chat.domain.prompting.split_writer import (
    MeetingContextFactResolver,
    character_context_messages,
    r5_author_frame_text,
)


def compile_final_dialogue_prompt(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    writer_register: str,
    persona: PersonaSpecV5,
    relationship_profile: ChapterRelationshipProfileSpec,
    prompt_input: FinalDialoguePromptInput,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    model_config_version: str,
    meeting_context_fact: MeetingContextFactResolver,
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
) -> SplitCompiledPrompt:
    context = resolve_modular_context(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prompt_input=prompt_input,
        carryover_policy=carryover_policy,
        required_predecessors=required_predecessors,
    )
    writer = frame.writer
    final_contract = (
        final_settlement_contract(prompt_input, bundle, frame)
        + "\n\n"
        + frame.final_dialogue.loop_priority
    )
    output_contract = render_field(
        frame.final_dialogue.output_contract,
        schema_version=FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
        required_act=prompt_input.required_character_act.value,
        character_name=persona.display_name,
    )
    if writer_register == "v3":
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
                    final_contract,
                    output_contract,
                    frame.final_dialogue.write_final_turn,
                ),
            ),
            *actor_dialogue_evidence_messages(
                context=context,
                history=prompt_input.history,
                archive_reference_template=frame.context.archived_dialogue_reference,
            ),
            ChatMessage(ChatRole.USER, prompt_input.user_proposal.strip()),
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
            ChatMessage(ChatRole.USER, final_contract),
            ChatMessage(ChatRole.ASSISTANT, writer.service_acceptance),
            ChatMessage(ChatRole.USER, output_contract),
            ChatMessage(ChatRole.ASSISTANT, writer.output_acceptance),
            *prompt_input.history,
            ChatMessage(ChatRole.SYSTEM, frame.final_dialogue.write_final_turn),
            ChatMessage(ChatRole.USER, prompt_input.user_proposal.strip()),
        )
    response_schema = {
        **FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
        "properties": {
            **FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA["properties"],
            "requiredCharacterAct": {"const": prompt_input.required_character_act.value},
        },
    }
    return compiled_prompt(
        messages=messages,
        prompt_version=bundle.final_dialogue.prompt_version,
        response_schema_version=bundle.final_dialogue.response_schema_version,
        response_schema=response_schema,
        model_config_version=model_config_version,
        prompt_frame_revision=frame.revision,
        prompt_frame_digest=frame.source_digest,
        **modular_metadata(context, history=prompt_input.history),
    )


def final_settlement_contract(
    prompt_input: FinalDialoguePromptInput, bundle: SplitPromptBundle, frame: PromptFrame
) -> str:
    header = "[FINAL_SETTLEMENT_CONTRACT]\n"
    if bundle.final_dialogue.response_focus is not None:
        header += (
            render_field(
                frame.final_dialogue.response_focus_template,
                response_focus=bundle.final_dialogue.response_focus,
            )
            + "\n"
        )
    return (
        header
        + bundle.final_dialogue.contract
        + "\n"
        + f"- outcome={prompt_input.outcome.value}\n"
        + f"- requiredCharacterAct={prompt_input.required_character_act.value}\n"
        + f"- responseContext={prompt_input.response_context.strip()}"
    )


__all__ = ["compile_final_dialogue_prompt", "final_settlement_contract"]
