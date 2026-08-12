from __future__ import annotations

from typing import TYPE_CHECKING

from relationship_quest_chat.domain.chapter.module_registry import (
    UnknownChapterModule,
    chapter_module,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    build_successful_chapter_archive,
    required_predecessor_chapter_ids,
)

if TYPE_CHECKING:
    from relationship_quest_chat.application.split_runtime import SplitChapterSnapshot


class ChapterProgressionViolation(ValueError):
    """Raised when canonical chapter archives would become ambiguous or unordered."""


class ChapterProgressionStore:
    """Process-local canonical archive store for one three-chapter quest sequence."""

    def __init__(self) -> None:
        self._archives_by_session: dict[str, dict[str, ChapterDialogueArchive]] = {}
        self._run_ids_by_session: dict[str, set[str]] = {}

    def record(
        self,
        snapshot: SplitChapterSnapshot,
        quest_session_id: str,
    ) -> ChapterDialogueArchive:
        archive = build_successful_chapter_archive(snapshot, quest_session_id)
        self._require_supported_chapter(archive.chapter_id)

        by_chapter = self._archives_by_session.get(quest_session_id, {})
        if archive.chapter_id in by_chapter:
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
            archive.chapter_id,
        )
        contract = chapter_module(archive.chapter_id).contract_factory()
        if predecessors and predecessors[-1].resulting_stage is not contract.entry_stage:
            raise ChapterProgressionViolation(
                "predecessor resulting stage does not match chapter entry stage"
            )

        # Copy-on-write keeps a previously returned archive tuple authoritative: stored
        # archives are frozen and no existing per-session mapping is mutated in place.
        self._archives_by_session[quest_session_id] = {
            **by_chapter,
            archive.chapter_id: archive,
        }
        self._run_ids_by_session[quest_session_id] = {*run_ids, archive.run_id}
        return archive

    def archive_for_next_chapter(
        self,
        quest_session_id: str,
        next_chapter_id: str,
    ) -> tuple[ChapterDialogueArchive, ...]:
        if not quest_session_id.strip():
            raise ChapterProgressionViolation("quest_session_id must not be empty")
        self._require_supported_chapter(next_chapter_id)
        by_chapter = self._archives_by_session.get(quest_session_id, {})
        predecessor_ids = required_predecessor_chapter_ids(next_chapter_id)
        missing = tuple(
            chapter_id for chapter_id in predecessor_ids if chapter_id not in by_chapter
        )
        if missing:
            raise ChapterProgressionViolation(
                "missing required predecessor archive(s): " + ", ".join(missing)
            )
        archives = tuple(by_chapter[chapter_id] for chapter_id in predecessor_ids)
        self._validate_stage_chain(archives, next_chapter_id)
        return archives

    @staticmethod
    def _require_supported_chapter(chapter_id: str) -> None:
        try:
            chapter_module(chapter_id)
        except UnknownChapterModule as exc:
            raise ChapterProgressionViolation(
                f"unsupported chapter progression target: {chapter_id}"
            ) from exc
        try:
            required_predecessor_chapter_ids(chapter_id)
        except ChapterTranscriptViolation as exc:
            raise ChapterProgressionViolation(str(exc)) from exc

    @staticmethod
    def _validate_stage_chain(
        archives: tuple[ChapterDialogueArchive, ...],
        next_chapter_id: str,
    ) -> None:
        predecessor_ids = required_predecessor_chapter_ids(next_chapter_id)
        following_chapter_ids = (
            (*predecessor_ids[1:], next_chapter_id) if predecessor_ids else ()
        )
        for archive, following_chapter_id in zip(
            archives,
            following_chapter_ids,
            strict=True,
        ):
            entry_stage = chapter_module(following_chapter_id).contract_factory().entry_stage
            if archive.resulting_stage is not entry_stage:
                raise ChapterProgressionViolation(
                    f"{archive.chapter_id} resulting stage does not match "
                    f"{following_chapter_id} entry stage"
                )


__all__ = ["ChapterProgressionStore", "ChapterProgressionViolation"]
