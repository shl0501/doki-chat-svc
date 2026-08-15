from __future__ import annotations

from typing import Any

from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

# Final-proposal assessment barrier (spec §6). Only enqueue mode ever waits: inline
# mode has already projected every turn by the time a proposal is routed.
DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS: float = 10.0
FINAL_BARRIER_POLL_SECONDS: float = 0.25


def history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]:
    """Committed dialogue turns as an alternating user/character `ChatMessage`
    tuple — the same shape `evaluation/split_chapter_live.py`'s turn loop builds
    for `DialoguePromptInput.history`/`AssessmentPromptInput.history`."""

    messages: list[ChatMessage] = []
    for turn in turns:
        messages.append(ChatMessage(ChatRole.USER, turn.user_message))
        messages.append(ChatMessage(ChatRole.ASSISTANT, turn.character_dialogue))
    return tuple(messages)
