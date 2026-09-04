from __future__ import annotations

import logging
from typing import Any

from relationship_quest_chat.application.chapter_close import (
    _ACTIVE_GENERATION_STATUSES,
)
from relationship_quest_chat.application.errors import BadRequest, RuntimeUseCaseError
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    close_without_settlement,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.operations.events import (
    MAX_EVENT_TURN_COUNT,
    emit_operational_event,
)
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress

LOGGER = logging.getLogger("relationship_quest_chat.application.chapter_end")


class ChapterEnd:
    """통화를 끊는다 — 정산할 것이 없는 run을 그대로 닫는다.

    `/finalize`와 나뉘는 기준은 계약의 **부재값**이다: 게이트 표가 없으면 정산할
    것이 없으므로 이 명령이, 있으면 `/finalize`가 유일한 종료 경로다. `mode`는 보지
    않는다.
    """

    def __init__(self, handle: RunHandle, query: RunQuery) -> None:
        self._handle = handle
        self._query = query

    def end(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
    ) -> dict[str, Any]:
        """통화 한 통을 닫고 run DTO를 돌려준다.

        `/finalize`와 같이 멱등성은 저장된 action key가 아니라 **상태**의 성질이다 —
        이미 닫힌 통화는 어떤 `clientActionId`로 다시 불러도 같은 DTO를 돌려준다.
        전이 자체는 `close_without_settlement` 한 곳에만 있다(journey의 자동 닫기와
        같은 함수). 그래야 한쪽만 계보 archive를 갱신하는 식으로 갈라지지 않는다.
        """

        if not client_action_id.strip():
            raise RuntimeUseCaseError("clientActionId must not be empty")
        rec = self._handle.require(run_id, user_id=user_id)
        if rec.snapshot.contract.gate_table is not None:
            raise BadRequest("this run requires /finalize")
        if rec.snapshot.status is ChapterStatus.COMPLETED:
            return self._query._dto(
                rec, character_dialogue=None, route="END_REPLAY", reaction=None
            )
        job = self._handle._repository.generation_job_for_run(run_id)
        if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
            # 아직 커밋되지 않은 일반 턴이 있는 채로 닫으면 그 턴은 계보에서 사라진다.
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        close_without_settlement(self._handle, rec)
        emit_operational_event(
            LOGGER,
            "chapter.ended",
            runId=run_id,
            # 통화에는 턴 상한이 없으므로 실제 턴 수가 운영 이벤트의 정수 상한을 넘을 수
            # 있다. 관측 필드 하나 때문에 통화 끊기가 500이 되면 안 되므로 여기서 자른다 —
            # 상한에 붙은 값은 "1000턴 이상"으로 읽는다.
            turnCount=min(len(rec.snapshot.dialogue_turns), MAX_EVENT_TURN_COUNT),
        )
        return self._query._dto(rec, character_dialogue=None, route="END", reaction=None)
