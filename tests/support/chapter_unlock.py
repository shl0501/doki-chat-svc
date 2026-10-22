"""Test-only predecessor seed so wiring tests can open later chapters.

`create()` 는 later 챕터를 열 때 이 소유자가 선행을 통과했는지 본다. 그리고 조상을
지정하지 않은 재시도에서도 저장소의 PASS run 들로 기억을 다시 모은다(ADR-0017 4단계) —
회차가 사라지면서 "빈 기억으로 새 회차를 연다"는 갈래가 없어졌기 때문이다.

그래서 이 시드는 장부용 기록이 아니라 **저장소에 실제 COMPLETED PASS run** 을 남긴다.
많은 테스트가 ch2/ch3 를 진행 서사가 아니라 런타임 하니스로 열 뿐이므로, 그 준비를
여기 한 곳에 모아 둔다.
"""

from __future__ import annotations

import uuid
from uuid import UUID

from relationship_quest_chat.adapters.http.service import (
    DEFAULT_LOCAL_USER_ID,
    RunStore,
)
from relationship_quest_chat.ports.chapter_run_repository import NewRun
from tests.support.pass_snapshot import completed_pass_snapshot


def seed_chapter_unlock(
    store: RunStore,
    character_uid: UUID,
    chapter_uid: UUID,
    *,
    user_id: str = DEFAULT_LOCAL_USER_ID,
) -> None:
    """Make `create(chapter_uid)` without carryover legal for this owner.

    No-op when the chapter has no predecessors. 선행 챕터마다 완료된 PASS run 을 하나씩
    저장소에 넣고 `carryover_from_run_id` 로 사슬을 잇는다 — 실제 진행이 남기는 모양과
    같아서, 뒤이은 `create` 가 그 전사를 그대로 다시 모은다.
    """

    target = store._handle.current_content(character_uid, chapter_uid, locale="ko")
    required = target.chapter.required_predecessors
    if not required:
        return

    repository = store._handle._repository
    previous_run_id: str | None = None
    for predecessor_uid in required:
        content = store._handle.current_content(
            character_uid,
            predecessor_uid,
            release_id=target.ref.release_id,
            locale="ko",
        )
        run_id = f"run_unlock_{uuid.uuid4().hex[:12]}"
        snapshot = completed_pass_snapshot(
            content.chapter.contract,
            run_id=run_id,
            assets=content.chapter.assets,
        )
        repository.create_run(
            NewRun(
                run_id=run_id,
                user_id=user_id,
                character_uid=character_uid,
                chapter_uid=predecessor_uid,
                meeting_context=None,
                carryover_from_run_id=previous_run_id,
                content=content,
            ),
            initial_snapshot=snapshot,
        )
        previous_run_id = run_id
