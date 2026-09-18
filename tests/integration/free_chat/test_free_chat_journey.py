"""통화 세션의 journey 거동 — 잠금·새 run·계보·배경 pin·자동 닫기."""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import (
    BadRequest,
    ChapterNotActive,
    ChapterNotAvailable,
)
from relationship_quest_chat.ports.chapter_run_repository import OpenRunExists
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.support.scripted_pipeline import ScriptedPipeline, StubDialogue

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


def test_video_call_is_refused_until_there_is_a_lineage_to_continue() -> None:
    """거절의 근거가 자격에서 **조립 불가**로 바뀌었다(api-svc ADR-0017).

    예전에는 "완주한 playthrough 가 있는가"로 잠갔다. 완주는 회차 개념이라 api-svc 것이고,
    엔진은 이을 전사가 없을 때만 거절한다. 카드도 해금 여부를 말하지 않는다.
    """
    store = free_chat_store()
    journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
    card = next(
        item
        for item in journey["chapters"]
        if item["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID)
    )
    assert card["status"] == "AVAILABLE"
    assert "capabilities" not in journey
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
    """끊기를 못 받은 통화는 다음 접속이 닫고, 그 전사는 곧바로 계보에 들어간다."""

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

    # 세 번째 접속이 (역시 끊기를 못 받은) 두 번째 통화를 닫고, 자동으로 닫힌 첫
    # 통화의 전사를 그대로 이어받는다 — 자동 닫기가 계보까지 확정한다는 뜻이다.
    third = _call(store, "call3", turns=1)
    assert third["runId"] not in {first["runId"], second["runId"]}
    chain = store._pipeline_factory.pipeline.dialogue_prompt_inputs[
        -1
    ].prior_chapter_transcripts
    assert [archive.chapter_uid for archive in chain][-1] == PARK_SERA_VIDEO_CALL_UID
    assert len(chain) == 4
    assert chain[-1].run_id == first["runId"]


def test_journey_card_counts_turns_across_calls() -> None:
    """카드 `turnCount` 는 통화 전체의 누적 턴 — 관계도 표시값.

    통화가 닫혀도 턴은 사라지지 않고, 다음 통화의 커밋 턴과 합쳐진다. 아직 통화를
    연 적 없는 카드는 0이고, 게이트 챕터 카드는 이 필드를 싣지 않는다.
    """
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(10)]
    )

    def call_card() -> dict:
        journey = store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)
        return next(
            item
            for item in journey["chapters"]
            if item["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID)
        )

    assert call_card()["turnCount"] == 0
    first = _call(store, "call1", turns=2)
    assert call_card()["turnCount"] == 2
    store.end(first["runId"], user_id=U, client_action_id="hangup-1")
    _call(store, "call2", turns=1)
    assert call_card()["turnCount"] == 3
    assert "turnCount" not in next(
        item
        for item in store.character_journey(PARK_SERA_CHARACTER_UID, user_id=U)[
            "chapters"
        ]
        if item["chapterUid"] == str(PARK_SERA_CH3_UID)
    )


def test_empty_call_is_closed_but_not_remembered() -> None:
    """한 마디도 못 하고 끊긴 통화는 닫히되 계보에는 남지 않는다."""

    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("세라")]
    )
    first = _call(store, "call1", turns=0)
    second = _call(store, "call2", turns=1)
    assert second["runId"] != first["runId"]
    assert store.get(first["runId"], user_id=U)["chapter"]["status"] == "COMPLETED"
    chain = store._pipeline_factory.pipeline.dialogue_prompt_inputs[
        -1
    ].prior_chapter_transcripts
    assert len(chain) == 3


def test_a_concurrent_open_call_is_reported_as_a_free_chat_race(monkeypatch) -> None:
    """통화가 `create_run` 경합에서 지면 carryover 계보가 아니라 통화 표현으로 답한다.

    통화의 계보는 호출자가 고르지 않으므로 `CARRYOVER_LINEAGE_OPEN`은 사용자가 할 수
    있는 일을 잘못 가리킨다 — 여기서 옳은 처방은 재시도다.
    """

    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("세라")]
    )

    def _lost_the_race(new_run, *, initial_snapshot):
        raise OpenRunExists("quest session still has an open run: run_other")

    monkeypatch.setattr(store._repository, "create_run", _lost_the_race)

    with pytest.raises(BadRequest, match="a free chat run is already open"):
        _call(store, "call1")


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


def test_starting_a_replay_hangs_up_the_open_call() -> None:
    """다시 시작하면 열려 있던 통화가 먼저 끊긴다.

    아무도 닫지 않으면 그 통화는 영원히 ACTIVE 로 남아 여정에 유령으로 걸린다.

    열린 run 은 이제 **사용자×캐릭터당 하나**이므로(migration 0004), 재시작한 게이트 run 이
    열려 있는 동안에는 통화를 못 연다 — 그래서 다음 통화를 걸기 전에 그 run 을 접는다.
    예전에는 둘이 다른 playthrough 에 있어 동시에 열릴 수 있었다.
    """

    store = free_chat_store()
    completed = completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(10)]
    )
    call = _call(store, "call1", turns=1)

    replay = store.create(
        character_uid=PARK_SERA_CHARACTER_UID,
        chapter_uid=PARK_SERA_CH1_UID,
        user_id=U,
    )
    assert replay["runId"] != call["runId"]
    assert store.get(call["runId"], user_id=U)["chapter"]["status"] == "COMPLETED"

    # 열린 게이트 run 이 통화를 막는다 — 이유를 정확히 말한다.
    with pytest.raises(PermissionError, match="another chapter session"):
        _call(store, "blocked")
    store.abandon(replay["runId"], user_id=U)

    # 끊긴 통화의 전사는 그대로 계보에 들어간다 — 다음 통화가 이어받는다.
    next_call = _call(store, "call2", turns=1)
    chain = store._pipeline_factory.pipeline.dialogue_prompt_inputs[
        -1
    ].prior_chapter_transcripts
    assert chain[-1].run_id == call["runId"]
    assert next_call["runId"] not in {call["runId"], replay["runId"]}
    assert completed
