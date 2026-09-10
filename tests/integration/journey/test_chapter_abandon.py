"""챕터 중도 이탈과 FREE_CHAT 종료는 서로 다른 생명주기를 가진다."""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import BadRequest
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.support.scripted_pipeline import ScriptedPipeline, StubDialogue

USER_ID = "oauth-user"


def test_abandon_closes_a_gated_chapter_without_settlement_and_does_not_resume_it() -> None:
    store = free_chat_store()
    first = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_CH1_UID,
        user_id=USER_ID,
        idempotency_key="first-attempt",
    )

    abandoned = store.abandon(first["runId"], user_id=USER_ID)

    assert abandoned["chapter"]["status"] == "ABANDONED"
    assert abandoned["settlement"] is None

    retried = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_CH1_UID,
        user_id=USER_ID,
        idempotency_key="second-attempt",
    )
    assert retried["runId"] != first["runId"]
    assert retried["chapter"]["status"] == "ACTIVE"


def test_abandon_rejects_free_chat_because_end_owns_that_lifecycle() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, USER_ID)
    call = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=USER_ID,
        idempotency_key="free-chat",
    )

    with pytest.raises(BadRequest, match="free chat uses /end"):
        store.abandon(call["runId"], user_id=USER_ID)


def test_abandon_discards_the_cutoff_of_an_exhausted_gated_chapter() -> None:
    store = free_chat_store(
        ScriptedPipeline(
            dialogue_script=[StubDialogue(f"대사 {turn}") for turn in range(1, 11)]
        )
    )
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_CH1_UID,
        user_id=USER_ID,
        idempotency_key="exhausted-attempt",
    )
    for turn in range(1, 11):
        current = store.send_message(run["runId"], f"대화 {turn}", user_id=USER_ID)
    assert current["chapter"]["status"] == "RESOLVING"

    abandoned = store.abandon(run["runId"], user_id=USER_ID)

    assert abandoned["chapter"]["status"] == "ABANDONED"
    assert abandoned["settlement"] is None
