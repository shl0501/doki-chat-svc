"""Canonical cross-chapter settlement and archive identity.

Retired donor content is inspected only through immutable revisions. Runtime
progression uses the active v4 Quest binding, persisted chapter UIDs, and the exact
chapter content pinned by the created run.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_progression import (
    ChapterProgressionStore,
    ChapterProgressionViolation,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
)
from tests.test_poc_carryover_lineage import _pass_ch1_run, _store_for_ch1_pass


def test_archived_han_assertions_use_its_exact_quest_revision() -> None:
    quest = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)

    assert quest.quest_revision == ARCHIVED_HAN_QUEST_REVISION
    assert tuple(
        archived_chapter_content(
            ARCHIVED_HAN_QUEST_REVISION,
            chapter_key,
        ).definition.chapter_key
        for chapter_key in (
            "FIRST_MEETING_CAFE",
            "FIRST_DATE_MUSICAL",
            "SOME_DATE_YAJANG",
        )
    ) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_real_runtime_settlement_carries_the_bound_next_chapter_uid() -> None:
    store = _store_for_ch1_pass()

    final = _pass_ch1_run(store)

    settlement = final["settlement"]
    assert settlement is not None
    assert settlement["nextChapterUid"] == str(ACTIVE_CH2_UID)
    assert final["unlockedChapterUid"] == str(ACTIVE_CH2_UID)
    assert "nextChapterId" not in settlement
    assert "unlockedChapterId" not in final


def test_progression_records_and_reads_the_persisted_chapter_uid() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)
    rec = store._runs[final["runId"]]
    progression = ChapterProgressionStore()

    archive = progression.record(
        rec.snapshot,
        rec.quest_session_id,
        chapter_uid=rec.chapter_uid,
        quest=rec.quest,
    )

    assert archive.chapter_uid == ACTIVE_CH1_UID
    assert progression.archive_for_next_chapter(
        rec.quest_session_id,
        ACTIVE_CH2_UID,
        quest=rec.quest,
    ) == (archive,)


def test_progression_rejects_a_uid_outside_the_pinned_quest() -> None:
    store = _store_for_ch1_pass()
    final = _pass_ch1_run(store)
    rec = store._runs[final["runId"]]

    with pytest.raises(
        ChapterProgressionViolation,
        match="unsupported chapter progression target",
    ):
        ChapterProgressionStore().archive_for_next_chapter(
            rec.quest_session_id,
            ACTIVE_CH3_UID,
            quest=archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION),
        )
