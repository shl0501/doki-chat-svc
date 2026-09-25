"""Writer-side (dialogue / opening / final) message helpers shared by r5 compile paths.

Anything that renders the author-role frame, the acceptance prefills, or the writer
output contract lives here so `split_dialogue`, `split_opening`, and `split_final`
assemble their message sequences from one source.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame, render_field
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import (
    ResolvedCharacterContext,
    render_current_relationship_context,
    render_fixed_persona_v5,
    render_prior_chapter_messages,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5

# ---------------------------------------------------------------------------
# writer-spoken-register-username design spec (2026-08-11): the r5 writer (dialogue +
# final) author-role frame gains an always-on spoken-register norm and an optional
# partner-name block once `writer_register="v2"`. Both are appended to the SAME
# author-frame message `frame.writer.author_frame` already renders (that field is also
# the legacy, non-r5 writer's author frame body source and must stay byte-identical),
# and assessment never renders the author frame or this helper at all, so neither axis
# can leak into an assessor render.
# ---------------------------------------------------------------------------


def r5_author_frame_text(
    *,
    frame: PromptFrame,
    display_name: str,
    writer_register: str,
    user_display_name: str | None,
) -> str:
    """Author-role frame text for the r5 dialogue/final writer compile paths.

    `writer_register="v1"` (default) returns `frame.writer.author_frame` rendered
    unchanged — byte-identical to every render from before this knob existed.
    `writer_register="v2"` appends the always-on spoken-register norm
    (`frame.writer.spoken_register_norm`) and, only when `user_display_name` is set, a
    short partner-naming block (`frame.writer.partner_name_block`). The two v2
    features are independently gate-able (norm always renders under v2; the name
    block only when supplied), but both still resolve to exactly one prompt-version
    string (r5-v2) — see `split_versions.r5_prompt_version_for`.

    A `user_display_name` supplied while `writer_register="v1"` is rejected rather
    than silently dropped: that combination can only mean the caller forgot to opt
    into v2, and dropping it silently would hide a real wiring bug.
    """
    if writer_register not in {"v1", "v2"}:
        raise ValueError(f"unsupported writer register: {writer_register}")
    text = render_field(frame.writer.author_frame, character_name=display_name)
    if writer_register == "v1":
        if user_display_name is not None:
            raise ValueError(
                'user_display_name requires writer_register="v2" (got writer_register="v1")'
            )
        return text
    blocks = [text, frame.writer.spoken_register_norm]
    if user_display_name:
        blocks.append(
            render_field(frame.writer.partner_name_block, user_display_name=user_display_name)
        )
    return "\n\n".join(blocks)


def dialogue_output_contract(frame: PromptFrame, *, schema_version: str) -> str:
    return render_field(frame.writer.dialogue_output_contract, schema_version=schema_version)


# 번들이 실은 턴 블록이 frame 블록을 대체한다. 로더 규칙상 `turnBlock`/`openingBlock`은
# FREE_CHAT 번들에만 존재하므로 여기서 `contract.mode`를 다시 읽지 않는다 — 값의 유무가
# 곧 분기다.
def dialogue_turn_block(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    persona: PersonaSpecV5,
) -> str:
    block = bundle.dialogue.turn_block or frame.writer.normal_turn_block
    return render_field(block, character_name=persona.display_name)


def opening_turn_block(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    persona: PersonaSpecV5,
) -> str:
    block = bundle.dialogue.opening_block or frame.writer.opening_turn_block
    if block is None:
        raise ValueError("opening prompt frame is unavailable")
    return render_field(block, character_name=persona.display_name)


# Resolves the chapter-definition meeting-context fact for the relationship-context
# SYSTEM message. Passed as a callable (not a pre-computed value) so it is evaluated at
# the same point in message assembly as before the role-module split — after context
# resolution and the author frame — keeping error precedence for bad inputs unchanged.
MeetingContextFactResolver = Callable[[MeetingContext | None], str | None]


def writer_visible_context(
    frame: PromptFrame, context: ResolvedCharacterContext
) -> ResolvedCharacterContext:
    """frame이 반응 고리를 쓰지 않으면(loopApplicationRules=None) 켜진 고리를 비운 문맥을 준다.

    이 frame으로 인물 문맥을 그리는 모든 역할에 같이 적용된다. 서빙 frame의 assessor는
    contextMode=scene이라 원래 persona와 고리를 보지 않는다.
    """

    if frame.writer.loop_application_rules is None:
        return replace(context, enabled_loops=())
    return context


def character_context_messages(
    *,
    frame: PromptFrame,
    persona: PersonaSpecV5,
    context: ResolvedCharacterContext,
    meeting_context: MeetingContext | None,
    meeting_context_fact: MeetingContextFactResolver,
) -> tuple[ChatMessage, ...]:
    """The persona → prior transcripts → current relationship context block.

    Every r5 compile path (writer and assessor alike) renders these three in this
    order; only what surrounds them differs per role.
    """
    context = writer_visible_context(frame, context)
    return (
        ChatMessage(
            ChatRole.SYSTEM,
            render_fixed_persona_v5(persona, templates=frame.context.character_context),
        ),
        *render_prior_chapter_messages(
            context.prior_chapter_transcripts,
            reference_template=frame.context.archived_dialogue_reference,
        ),
        ChatMessage(
            ChatRole.SYSTEM,
            render_current_relationship_context(
                context,
                past_to_current_rules=frame.context.past_to_current_rules,
                meeting_context=meeting_context,
                meeting_context_fact_override=meeting_context_fact(meeting_context),
                templates=frame.context.character_context,
            ),
        ),
    )


__all__ = [
    "MeetingContextFactResolver",
    "character_context_messages",
    "dialogue_output_contract",
    "dialogue_turn_block",
    "opening_turn_block",
    "r5_author_frame_text",
]
