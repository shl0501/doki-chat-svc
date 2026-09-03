"""통화 세션의 journey 거동 — 잠금·새 run·계보·배경 pin·자동 닫기."""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import (
    BadRequest,
    ChapterNotActive,
    ChapterNotAvailable,
)
from tests.free_chat_contracts import (
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.test_poc_live_generation import ScriptedPipeline, StubDialogue

U = "oauth-user"


def _call(store, idem, background=None, turns=0):
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=U,
        idempotency_key=idem,
        background=background,
    )
    for index in range(turns):
        store.send_message(run["runId"], f"통화 {index}", user_id=U)
    return run


def test_video_call_is_locked_until_the_playthrough_is_completed() -> None:
    store = free_chat_store()
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
    card = next(
        item
        for item in journey["chapters"]
        if item["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID)
    )
    assert card["status"] == "LOCKED"
    with pytest.raises(ChapterNotAvailable):
        _call(store, "c0")


def test_first_call_carries_all_three_chapters_and_pins_the_background() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(20)]
    )
    run = _call(store, "call1", background="CLUB", turns=18)
    assert run["turn"]["maximum"] is None
    dto = store.get(run["runId"], user_id=U)
    assert dto["chapter"]["status"] == "ACTIVE" and dto["turn"]["used"] == 18
    prompt_input = store._pipeline_factory.pipeline.dialogue_prompt_inputs[-1]
    assert [
        archive.chapter_uid for archive in prompt_input.prior_chapter_transcripts
    ][-1] == PARK_SERA_CH3_UID
    assert len(prompt_input.prior_chapter_transcripts) == 3
    make_call = store._pipeline_factory.make_calls[-1]
    assert make_call["background"] == "CLUB"


@pytest.mark.skip(reason="Task 10")
def test_end_closes_the_call_and_the_next_session_is_a_new_run_with_the_previous_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(10)]
    )
    first = _call(store, "call1", background="CLUB", turns=2)
    ended = store.end(first["runId"], user_id=U, client_action_id="hangup-1")
    assert ended["chapter"]["status"] == "COMPLETED" and ended["settlement"] is None
    assert (
        store.end(first["runId"], user_id=U, client_action_id="hangup-2")["chapter"][
            "status"
        ]
        == "COMPLETED"
    )
    with pytest.raises(ChapterNotActive):
        store.send_message(first["runId"], "더", user_id=U)
    second = _call(store, "call2", background="HOTEL_LOUNGE", turns=1)
    assert second["runId"] != first["runId"]
    prompt_input = store._pipeline_factory.pipeline.dialogue_prompt_inputs[-1]
    chain = [
        archive.chapter_uid for archive in prompt_input.prior_chapter_transcripts
    ]
    assert chain[-1] == PARK_SERA_VIDEO_CALL_UID and len(chain) == 4
    assert prompt_input.prior_chapter_transcripts[-1].run_id == first["runId"]


def test_reconnect_without_end_auto_closes_the_previous_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(10)]
    )
    first = _call(store, "call1", turns=1)
    second = _call(store, "call2", turns=0)
    assert second["runId"] != first["runId"]
    assert store.get(first["runId"], user_id=U)["chapter"]["status"] == "COMPLETED"
    with pytest.raises(ChapterNotActive):
        store.send_message(first["runId"], "더", user_id=U)


@pytest.mark.skip(reason="Task 10")
def test_empty_call_is_closed_but_not_remembered() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("세라")]
    )
    first = _call(store, "call1", turns=0)
    store.end(first["runId"], user_id=U, client_action_id="h")
    _call(store, "call2", turns=1)
    chain = store._pipeline_factory.pipeline.dialogue_prompt_inputs[
        -1
    ].prior_chapter_transcripts
    assert len(chain) == 3


def test_same_idempotency_key_replays_the_same_call() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    first = _call(store, "same")
    second = _call(store, "same")
    assert first["runId"] == second["runId"]


def test_bad_background_and_carryover_are_rejected() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    with pytest.raises(BadRequest, match="unsupported background"):
        _call(store, "c1", background="BEACH")
    with pytest.raises(BadRequest, match="background is FREE_CHAT only"):
        store.resume_or_create_session(
            PARK_SERA_CHARACTER_UID,
            PARK_SERA_CH3_UID,
            user_id=U,
            idempotency_key="x",
            background="CLUB",
        )


def test_third_chapter_pass_still_completes_the_playthrough_and_names_no_next_chapter() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
    ch3 = next(
        item
        for item in journey["chapters"]
        if item["chapterUid"] == str(PARK_SERA_CH3_UID)
    )
    assert ch3["status"] == "PASSED"
    call = next(
        item
        for item in journey["chapters"]
        if item["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID)
    )
    assert call["status"] == "AVAILABLE" and call["activeRunId"] is None
