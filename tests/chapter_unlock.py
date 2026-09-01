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
from tests.support.archives import make_pass_archive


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

    target = store._handle.current_content(character_uid, chapter_uid)
    required = target.chapter.required_predecessors
    if not required:
        return

    session_id = f"quest_unlock_{uuid.uuid4().hex[:8]}"
    own_chapter = required[-1]
    prior_archives = tuple(
        make_pass_archive(
            chapter_uid=predecessor_uid,
            resulting_stage=store._handle.current_content(
                character_uid,
                predecessor_uid,
                release_id=target.ref.release_id,
            ).chapter.definition.target_stage,
            quest_session_id=session_id,
        )
        for predecessor_uid in required[:-1]
    )
    own_content = store._handle.current_content(
        character_uid,
        own_chapter,
        release_id=target.ref.release_id,
    )
    rec = RunRecord(
        run_id=f"run_unlock_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        character_uid=character_uid,
        chapter_uid=own_chapter,
        chapter_key=own_content.chapter.definition.chapter_key,
        quest_session_id=session_id,
        snapshot=None,  # bookkeeping-only; never reaches send_message
        pipeline=None,
        persona=own_content.character.persona,
        meeting_context=None,
        prior_archives=prior_archives,
        content=own_content,
        chapter_content=own_content.chapter,
        pass_archive=make_pass_archive(
            chapter_uid=own_chapter,
            resulting_stage=own_content.chapter.definition.target_stage,
            quest_session_id=session_id,
        ),
    )
    store._runs[rec.run_id] = rec
