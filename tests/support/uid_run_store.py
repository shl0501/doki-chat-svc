"""Application-level test harness for the canonical UID service surface.

The HTTP ``RunStore`` remains a Task 6 boundary.  Task 5 tests inherit its assembly
and non-identity helpers, but dispatch identity-bearing calls straight to the
application services that this task owns.
"""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.adapters.http.service import (
    DEFAULT_LOCAL_USER_ID,
    RunStore,
)


class UidRunStore(RunStore):
    def __init__(self, **kwargs) -> None:
        repository = kwargs.get("repository")
        if kwargs.get("content_repository") is None and repository is not None:
            content_repository = getattr(repository, "content_repository", None)
            if content_repository is not None:
                kwargs["content_repository"] = content_repository
        super().__init__(**kwargs)

    def character_catalog(self, character_uid: UUID) -> dict[str, object]:
        return self._catalog.character_catalog(character_uid)

    def create(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        playthrough_id: str | None = None,
        run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
    ) -> dict[str, object]:
        return self._journey.create(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            playthrough_id=playthrough_id,
            run_id=run_id,
            user_id=user_id,
            voice_set=voice_set,
            user_display_name=user_display_name,
            opening_line=opening_line,
        )

    def character_journey(
        self,
        character_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, object]:
        return self._journey.character_journey(character_uid, user_id=user_id)

    def resume_or_create_session(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        idempotency_key: str,
        voice_set: str | None = None,
        user_display_name: str | None = None,
        opening_line: str | None = None,
    ) -> dict[str, object]:
        return self._journey.resume_or_create_session(
            character_uid,
            chapter_uid,
            user_id=user_id,
            meeting_context=meeting_context,
            carryover_from_run_id=carryover_from_run_id,
            idempotency_key=idempotency_key,
            voice_set=voice_set,
            user_display_name=user_display_name,
            opening_line=opening_line,
        )

    def carryover_options(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, object]:
        return self._journey.carryover_options(
            character_uid, chapter_uid, user_id=user_id
        )

    def _resolve_carryover(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        from_run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ):
        return self._journey._resolve_carryover(
            character_uid, chapter_uid, from_run_id, user_id=user_id
        )
