"""Actor-facing v3 prompt assembly shared by dialogue, opening, and final turns."""

from __future__ import annotations

from collections.abc import Iterable

from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.prompting.frame import PromptFrame, render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import (
    ResolvedCharacterContext,
    render_current_relationship_context,
    render_fixed_persona_v5,
    render_prior_chapter_messages,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split_writer import (
    MeetingContextFactResolver,
    writer_visible_context,
)

ARCHIVED_DIALOGUE_START = "[ARCHIVED_DIALOGUE_START: {chapter_uid}]"
ARCHIVED_DIALOGUE_END = "[ARCHIVED_DIALOGUE_END]"
CURRENT_DIALOGUE_HISTORY_START = "[CURRENT_DIALOGUE_HISTORY_START]"
CURRENT_DIALOGUE_HISTORY_END = "[CURRENT_DIALOGUE_HISTORY_END]"


def actor_system_message(
    *,
    frame: PromptFrame,
    persona: PersonaSpecV5,
    context: ResolvedCharacterContext,
    meeting_context: MeetingContext | None,
    meeting_context_fact: MeetingContextFactResolver,
    user_display_name: str | None,
    history: tuple[ChatMessage, ...],
    role_blocks: Iterable[str],
) -> ChatMessage:
    """Render one authoritative actor contract before all dialogue evidence."""

    context = writer_visible_context(frame, context)
    blocks = [
        render_field(frame.writer.author_frame, character_name=persona.display_name),
        frame.writer.spoken_register_norm,
    ]
    if user_display_name:
        blocks.append(
            render_field(
                frame.writer.partner_name_block,
                user_display_name=user_display_name,
            )
        )
    blocks.extend(
        (
            render_fixed_persona_v5(
                persona,
                templates=frame.context.character_context,
            ),
            render_current_relationship_context(
                context,
                past_to_current_rules=frame.context.past_to_current_rules,
                meeting_context=meeting_context,
                meeting_context_fact_override=meeting_context_fact(meeting_context),
                templates=frame.context.character_context,
            ),
        )
    )
    history_status_block = frame.writer.current_history_status_block(has_history=bool(history))
    if history_status_block is not None:
        blocks.append(history_status_block)
    blocks.extend(block for block in role_blocks if block.strip())

    templates = frame.context.character_context
    if templates.speech_level_blocks is not None:
        profile = context.relationship_profile
        speech_level = profile.speech_level.value
        blocks.append(
            f"[ACTIVE_SPEECH_LEVEL: {speech_level}]\n"
            + render_field(
                templates.speech_level_block(speech_level),
                character_name=persona.display_name,
                addressee_stance=profile.addressee_stance,
            )
        )
    return ChatMessage(ChatRole.SYSTEM, "\n\n".join(blocks))


def actor_dialogue_evidence_messages(
    *,
    context: ResolvedCharacterContext,
    history: tuple[ChatMessage, ...],
    archive_reference_template: str | None = None,
) -> tuple[ChatMessage, ...]:
    """Keep past and current conversations distinct after provider normalization.

    A frame can encode each archive as one USER context document, keeping historical
    roles inside JSON data. Legacy frames retain the bounded native-role replay that
    predates the archive-reference policy. Current history keeps its existing bounds.
    """

    if archive_reference_template is not None:
        messages = list(
            render_prior_chapter_messages(
                context.prior_chapter_transcripts,
                reference_template=archive_reference_template,
            )
        )
    else:
        messages = []
        for archive in context.prior_chapter_transcripts:
            messages.extend(
                _bounded_messages(
                    archive.messages,
                    start=ARCHIVED_DIALOGUE_START.format(chapter_uid=archive.chapter_uid),
                    end=ARCHIVED_DIALOGUE_END,
                )
            )
    messages.extend(
        _bounded_messages(
            history,
            start=CURRENT_DIALOGUE_HISTORY_START,
            end=CURRENT_DIALOGUE_HISTORY_END,
        )
    )
    return tuple(messages)


def _bounded_messages(
    messages: tuple[ChatMessage, ...],
    *,
    start: str,
    end: str,
) -> tuple[ChatMessage, ...]:
    if not messages:
        return ()
    if len(messages) == 1:
        message = messages[0]
        return (ChatMessage(message.role, f"{start}\n{message.content}\n{end}"),)
    bounded = list(messages)
    first = bounded[0]
    last = bounded[-1]
    bounded[0] = ChatMessage(first.role, f"{start}\n{first.content}")
    bounded[-1] = ChatMessage(last.role, f"{last.content}\n{end}")
    return tuple(bounded)


__all__ = [
    "actor_dialogue_evidence_messages",
    "actor_system_message",
]
