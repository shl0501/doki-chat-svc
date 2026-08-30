from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, QuestSpecError

if TYPE_CHECKING:
    from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot


class ChapterProgressionViolation(ValueError):
    """Raised when canonical chapter archives would become ambiguous or unordered."""


class ChapterProgressionStore:
    """Process-local canonical archive store for one quest sequence."""

    def __init__(self) -> None:
        self._archives_by_session: dict[str, dict[UUID, ChapterDialogueArchive]] = {}
        self._run_ids_by_session: dict[str, set[str]] = {}

    def record(
        self,
        snapshot: ChapterSnapshot,
        quest_session_id: str,
        *,
        quest: QuestSpec,
        chapter_uid: UUID,
    ) -> ChapterDialogueArchive:
        archive = build_successful_chapter_archive(
            snapshot, quest_session_id, chapter_uid=chapter_uid
        )
        self._require_supported_chapter(archive.chapter_uid, quest)

        by_chapter = self._archives_by_session.get(quest_session_id, {})
        if archive.chapter_uid in by_chapter:
            raise ChapterProgressionViolation(
                "quest session already has an immutable archive for this chapter"
            )
        run_ids = self._run_ids_by_session.get(quest_session_id, set())
        if archive.run_id in run_ids:
            raise ChapterProgressionViolation(
                "quest session already has an immutable archive for this run"
            )

        predecessors = self.archive_for_next_chapter(
            quest_session_id,
            archive.chapter_uid,
            quest=quest,
        )
        if (
            predecessors
            and predecessors[-1].resulting_stage is not snapshot.contract.entry_stage
        ):
            raise ChapterProgressionViolation(
                "predecessor resulting stage does not match chapter entry stage"
            )

        # Copy-on-write keeps a previously returned archive tuple authoritative: stored
        # archives are frozen and no existing per-session mapping is mutated in place.
        self._archives_by_session[quest_session_id] = {
            **by_chapter,
            archive.chapter_uid: archive,
        }
        self._run_ids_by_session[quest_session_id] = {*run_ids, archive.run_id}
        return archive

    def archive_for_next_chapter(
        self,
        quest_session_id: str,
        next_chapter_uid: UUID,
        *,
        quest: QuestSpec,
    ) -> tuple[ChapterDialogueArchive, ...]:
        if not quest_session_id.strip():
            raise ChapterProgressionViolation("quest_session_id must not be empty")
        self._require_supported_chapter(next_chapter_uid, quest)
        by_chapter = self._archives_by_session.get(quest_session_id, {})
        predecessor_uids = quest.predecessors(next_chapter_uid)
        missing = tuple(
            chapter_uid
            for chapter_uid in predecessor_uids
            if chapter_uid not in by_chapter
        )
        if missing:
            raise ChapterProgressionViolation(
                "missing required predecessor archive(s): "
                + ", ".join(str(chapter_uid) for chapter_uid in missing)
            )
        return tuple(by_chapter[chapter_uid] for chapter_uid in predecessor_uids)

    @staticmethod
    def _require_supported_chapter(chapter_uid: UUID, quest: QuestSpec) -> None:
        try:
            quest.binding_for(chapter_uid)
        except QuestSpecError as exc:
            raise ChapterProgressionViolation(
                f"unsupported chapter progression target: {chapter_uid}"
            ) from exc


__all__ = ["ChapterProgressionStore", "ChapterProgressionViolation"]
