"""Prompt message hashing shared by the r5 compiler, the pipeline and the eval mirrors."""

from __future__ import annotations

import hashlib
import json

from relationship_quest_chat.domain.prompting.models import ChatMessage


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_messages(messages: tuple[ChatMessage, ...]) -> str:
    payload = [message.as_dict() for message in messages]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _digest(canonical)


__all__ = ["hash_messages"]
