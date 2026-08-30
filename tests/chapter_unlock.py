"""Test-only predecessor seed so wiring tests can open later chapters.

Production `create()` now rejects a later chapter unless the owner has an
eligible carryover chain. Many tests open ch2/ch3 as a runtime harness, not as
a progression story — they inject the same bookkeeping PASS record the
carryover suite already uses, then create without attaching it.
"""

from __future__ import annotations

import uuid
from uuid import UUID

from relationship_quest_chat.adapters.http.service import (
    DEFAULT_LOCAL_USER_ID,
    RunRecord,
    RunStore,
)
from relationship_quest_chat.domain.content.resolvers import resolve_quest_chapter
from tests.support.archives import make_pass_archive


def _chapter_content(store: RunStore, quest, chapter_uid: UUID):
    """선행 챕터를 PASS 완주했을 때의 도달 stage를 저작 정의에서 읽는다.

    챕터별 리터럴 표를 두면 새 활성 캐릭터가 늘 때마다 헬퍼를 다시 저작해야 하고,
    표와 실제 정의가 어긋나도 아무도 못 잡는다. 정의의 target_stage가 SSOT다.

    해석은 **store 자신의 content source**로 한다 — 파일 로더를 막아 둔 테스트에서도
    이 헬퍼가 디스크를 새로 열지 않게 하기 위해서다.
    """

    return resolve_quest_chapter(store._content_source, quest, chapter_uid)


def seed_chapter_unlock(
    store: RunStore,
    character_uid: UUID,
    chapter_uid: UUID,
    *,
    user_id: str = DEFAULT_LOCAL_USER_ID,
) -> None:
    """Make `create(chapter_id)` without carryover legal for this owner.

    No-op when the chapter has no predecessors. The seeded run lives only in
    the process-local cache (repository does not know it) and is not attached
    to the subsequent create — prior archives on the new run stay empty.
    """

    quest = store._quest(character_uid)
    required = quest.predecessors(chapter_uid)
    if not required:
        return

    session_id = f"quest_unlock_{uuid.uuid4().hex[:8]}"
    own_chapter = required[-1]
    prior_archives = tuple(
        make_pass_archive(
            chapter_uid=predecessor_uid,
            resulting_stage=_chapter_content(
                store, quest, predecessor_uid
            ).definition.target_stage,
            quest_session_id=session_id,
        )
        for predecessor_uid in required[:-1]
    )
    own_content = _chapter_content(store, quest, own_chapter)
    rec = RunRecord(
        run_id=f"run_unlock_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        character_uid=character_uid,
        chapter_uid=own_chapter,
        chapter_key=own_content.definition.chapter_key,
        quest=quest,
        quest_session_id=session_id,
        snapshot=None,  # bookkeeping-only; never reaches send_message
        pipeline=None,
        persona=store._pipeline_factory.persona_for(quest.persona_revision),
        meeting_context=None,
        prior_archives=prior_archives,
        pass_archive=make_pass_archive(
            chapter_uid=own_chapter,
            resulting_stage=own_content.definition.target_stage,
            quest_session_id=session_id,
        ),
    )
    store._runs[rec.run_id] = rec
