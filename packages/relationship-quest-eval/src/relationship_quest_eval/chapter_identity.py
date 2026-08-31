from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive

_CHAPTER_UID_BY_KEY = {
    "FIRST_MEETING_CAFE": UUID("e1000000-0000-4000-8000-000000000001"),
    "FIRST_DATE_MUSICAL": UUID("e1000000-0000-4000-8000-000000000002"),
    "SOME_DATE_YAJANG": UUID("e1000000-0000-4000-8000-000000000003"),
}
_CHAPTER_KEY_BY_UID = {uid: key for key, uid in _CHAPTER_UID_BY_KEY.items()}


def evaluation_chapter_uid(chapter_key: str) -> UUID:
    try:
        return _CHAPTER_UID_BY_KEY[chapter_key]
    except KeyError as error:
        raise ValueError(f"unknown evaluation chapter key: {chapter_key}") from error


def evaluation_chapter_key(chapter_uid: UUID) -> str:
    try:
        return _CHAPTER_KEY_BY_UID[chapter_uid]
    except KeyError as error:
        raise ValueError(f"unknown evaluation chapter uid: {chapter_uid}") from error


class EvaluationChapterDialogueArchive(ChapterDialogueArchive):
    """UID-backed archive with the immutable evaluation-v1 digest representation."""

    def as_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "questSessionId": self.quest_session_id,
            "runId": self.run_id,
            "chapterId": evaluation_chapter_key(self.chapter_uid),
            "resultingStage": self.resulting_stage.value,
            "messages": [message.as_dict() for message in self.messages],
        }


__all__ = [
    "EvaluationChapterDialogueArchive",
    "evaluation_chapter_key",
    "evaluation_chapter_uid",
]
