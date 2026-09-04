from __future__ import annotations

from typing import Any

from relationship_quest_chat.application.chapter_runtime import ChapterRuntimeViolation
from relationship_quest_chat.application.errors import BadRequest, RuntimeUseCaseError
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import DEFAULT_LOCAL_USER_ID
from relationship_quest_chat.domain.chapter.models import ChapterStatus


class ChapterAbandon:
    """챕터 도전을 정산 없이 포기한다.

    `/abandon`은 게이트가 있는 챕터의 중도 이탈만 소유한다. 관계 완주 뒤의
    FREE_CHAT은 실패 가능한 도전이 아니므로 `/end`로 `COMPLETED` 처리한다.
    """

    def __init__(self, handle: RunHandle, query: RunQuery) -> None:
        self._handle = handle
        self._query = query

    def abandon(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        rec = self._handle.require(run_id, user_id=user_id)
        if rec.snapshot.contract.gate_table is None:
            raise BadRequest("free chat uses /end")
        if rec.snapshot.status in {ChapterStatus.COMPLETED, ChapterStatus.ABANDONED}:
            return self._query.get(run_id, user_id=user_id)

        before = rec.snapshot
        try:
            after = self._handle._runtime.abandon_without_settlement(before)
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        self._handle._repository.abandon_run(
            run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=after,
        )
        return self._query.get(run_id, user_id=user_id)
