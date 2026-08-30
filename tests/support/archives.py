"""Serving-side test helpers shared by several test modules (no evaluation imports)."""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.relationship.models import Stage


def make_pass_archive(
    chapter_uid: UUID, resulting_stage: Stage, quest_session_id: str = "quest_test"
) -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=f"run_{chapter_uid.hex}",
        chapter_uid=chapter_uid,
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(role=ChatRole.USER, content="안녕하세요"),
            ChatMessage(role=ChatRole.ASSISTANT, content="안녕하세요, 반가워요"),
        ),
    )
