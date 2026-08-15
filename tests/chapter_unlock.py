"""Test-only predecessor seed so wiring tests can open later chapters.

Production `create()` now rejects a later chapter unless the owner has an
eligible carryover chain. Many tests open ch2/ch3 as a runtime harness, not as
a progression story — they inject the same bookkeeping PASS record the
carryover suite already uses, then create without attaching it.
"""

from __future__ import annotations

import uuid

from relationship_quest_chat.adapters.http.service import (
    DEFAULT_POC_USER_ID,
    PocRunStore,
    RunRecord,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.test_poc_generation import make_pass_archive

_RESULTING_STAGE = {
    "FIRST_MEETING_CAFE": Stage.ACQUAINTANCE,
    "FIRST_DATE_MUSICAL": Stage.FLIRTING,
    "SOME_DATE_YAJANG": Stage.DATING,
    "WANG_FIRST_MEETING_NIGHT_STORE": Stage.ACQUAINTANCE,
    "WANG_FIRST_DATE_PHOTO_BOOTH": Stage.FLIRTING,
    "WANG_SOME_DATE_POJANG": Stage.DATING,
}


def seed_chapter_unlock(
    store: PocRunStore,
    character_id: str,
    chapter_id: str,
    *,
    user_id: str = DEFAULT_POC_USER_ID,
) -> None:
    """Make `create(chapter_id)` without carryover legal for this owner.

    No-op when the chapter has no predecessors. The seeded run lives only in
    the process-local cache (repository does not know it) and is not attached
    to the subsequent create — prior archives on the new run stay empty.
    """

    quest = store._quest(character_id)
    required = quest.predecessors(chapter_id)
    if not required:
        return

    session_id = f"quest_unlock_{uuid.uuid4().hex[:8]}"
    own_chapter = required[-1]
    prior_archives = tuple(
        make_pass_archive(
            chapter_id=predecessor_id,
            resulting_stage=_RESULTING_STAGE[predecessor_id],
            quest_session_id=session_id,
        )
        for predecessor_id in required[:-1]
    )
    rec = RunRecord(
        run_id=f"run_unlock_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        character_id=character_id,
        chapter_id=own_chapter,
        quest_session_id=session_id,
        snapshot=None,  # bookkeeping-only; never reaches send_message
        pipeline=None,
        persona=store._pipeline_factory.persona_for(quest.persona_revision),
        meeting_context=None,
        prior_archives=prior_archives,
        pass_archive=make_pass_archive(
            chapter_id=own_chapter,
            resulting_stage=_RESULTING_STAGE[own_chapter],
            quest_session_id=session_id,
        ),
    )
    store._runs[rec.run_id] = rec
