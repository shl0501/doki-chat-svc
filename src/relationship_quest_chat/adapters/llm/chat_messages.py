"""Chat-completions message wire shared by the OpenAI-compatible adapters.

Compiled prompts carry several SYSTEM blocks (persona, relationship context, role
contract). Google's OpenAI-compatible endpoint keeps only the *last* system message and
silently drops the ones before it (verified 2026-09-14 with raw HTTP: 8,000 chars in a
leading system block reported prompt_tokens=27; the same text in the last block
reported 4,018 — see outputs/assessor-context-mode-compare-20260914/analysis.md).
Gemini native (`gemini_native._native_messages`) already joins every SYSTEM block into
one system_instruction, so this helper gives the chat-completions path the same
semantics: one leading system message, non-system messages unchanged and in order.
"""

from __future__ import annotations

from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole

SYSTEM_BLOCK_SEPARATOR = "\n\n"


def chat_completions_messages(messages: tuple[ChatMessage, ...]) -> list[dict[str, str]]:
    system_blocks = [m.content for m in messages if m.role == ChatRole.SYSTEM]
    wire: list[dict[str, str]] = []
    if system_blocks:
        wire.append(
            {"role": ChatRole.SYSTEM.value, "content": SYSTEM_BLOCK_SEPARATOR.join(system_blocks)}
        )
    wire.extend(m.as_dict() for m in messages if m.role != ChatRole.SYSTEM)
    return wire


__all__ = ["SYSTEM_BLOCK_SEPARATOR", "chat_completions_messages"]

