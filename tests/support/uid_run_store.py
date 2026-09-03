"""Application-level test harness for the canonical UID service surface.

The HTTP ``RunStore`` remains a Task 6 boundary.  Task 5 tests inherit its assembly
and non-identity helpers, but dispatch identity-bearing calls straight to the
application services that this task owns.

**Assessment 드레인.** 운영에서는 별도 `assessment_worker` 프로세스가 outbox의 평가 잡을
비운다. 이 하네스는 기본적으로 다음 입력(`send_message`·`finalize`) 직전에 그 워커를
같은 프로세스에서 돌려서(`drain_store_assessments`) 잡을 비운다 — 인라인 평가 시절의
"다음 턴 전에 이전 턴은 평가되어 있다"는 순서를 재현하되, 방금 보낸 턴의 응답은 운영과
같이 `pendingAssessmentTurns`에 남는다. 워커 타이밍 자체를 검증하는 테스트는
`auto_drain_assessments=False`로 끈다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from relationship_quest_chat.adapters.http.service import (
    DEFAULT_LOCAL_USER_ID,
    RunStore,
)
from tests.support.assessment_drain import drain_store_assessments


class UidRunStore(RunStore):
    def __init__(self, *, auto_drain_assessments: bool = True, **kwargs) -> None:
        repository = kwargs.get("repository")
        if kwargs.get("content_repository") is None and repository is not None:
            content_repository = getattr(repository, "content_repository", None)
            if content_repository is not None:
                kwargs["content_repository"] = content_repository
        super().__init__(**kwargs)
        self._auto_drain_assessments = auto_drain_assessments

    def drain_assessments(self) -> int:
        """outbox의 assessment 잡을 워커로 비우고 처리한 잡 수를 돌려준다."""

        return drain_store_assessments(self)

    def send_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        on_sentence: Callable[[str], None] | None = None,
        allow_terminal_route: bool = True,
    ) -> dict[str, Any]:
        if self._auto_drain_assessments:
            self.drain_assessments()
        return super().send_message(
            run_id,
            user_message,
            user_id=user_id,
            client_message_id=client_message_id,
            on_sentence=on_sentence,
            allow_terminal_route=allow_terminal_route,
        )

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        if self._auto_drain_assessments:
            self.drain_assessments()
        return super().finalize(
            run_id,
            user_id=user_id,
            client_action_id=client_action_id,
            tts_client_id=tts_client_id,
        )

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
        background: str | None = None,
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
            background=background,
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
        background: str | None = None,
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
            background=background,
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
