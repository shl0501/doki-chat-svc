"""User/character journey projection and resumable session command."""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.http.service import PocRunStore
from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemoryChapterRunRepository,
)
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)
from tests.test_poc_store_persistence import (
    _CH1_PASS_MESSAGES,
    _CH1_PROPOSAL,
    _ch1_pass_pipeline,
)


def _store() -> PocRunStore:
    return PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )


def test_new_journey_has_first_chapter_available_and_free_chat_locked() -> None:
    journey = _store().character_journey("han-seoyun", user_id="oauth-user")

    assert journey["playthroughId"] is None
    assert journey["journeyStatus"] == "NOT_STARTED"
    assert [chapter["status"] for chapter in journey["chapters"]] == [
        "AVAILABLE",
        "LOCKED",
        "LOCKED",
    ]
    assert journey["capabilities"]["freeChat"] == {
        "unlocked": False,
        "unlockedAt": None,
    }


def test_session_command_resumes_existing_open_run() -> None:
    store = _store()

    first = store.resume_or_create_session(
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        user_id="oauth-user",
        idempotency_key="card-click-1",
    )
    resumed = store.resume_or_create_session(
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        user_id="oauth-user",
        idempotency_key="card-click-2",
    )
    journey = store.character_journey("han-seoyun", user_id="oauth-user")

    assert resumed["runId"] == first["runId"]
    assert journey["journeyStatus"] == "IN_PROGRESS"
    assert journey["chapters"][0]["status"] == "IN_PROGRESS"
    assert journey["chapters"][0]["activeRunId"] == first["runId"]


def test_session_command_rejects_locked_chapter() -> None:
    store = _store()

    with pytest.raises(PermissionError, match="chapter is locked"):
        store.resume_or_create_session(
            "han-seoyun",
            "FIRST_DATE_MUSICAL",
            user_id="oauth-user",
            idempotency_key="locked-card-click",
        )


def test_session_command_requires_nonempty_idempotency_key() -> None:
    with pytest.raises(ValueError, match="Idempotency-Key"):
        _store().resume_or_create_session(
            "han-seoyun",
            "FIRST_MEETING_CAFE",
            user_id="oauth-user",
            idempotency_key="   ",
        )


def test_hold_retries_in_same_playthrough_with_a_new_run() -> None:
    from tests.content_contracts import chapter_contract

    turn_limit = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").turn_limit
    store = PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(
            ScriptedPipeline(
                dialogue_script=[StubDialogue(f"대사 {turn}.") for turn in range(turn_limit)],
                assess_script=[StubAssessment(simple_assessment()) for _ in range(turn_limit)],
            )
        ),
        repository=InMemoryChapterRunRepository(),
    )
    first = store.resume_or_create_session(
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        user_id="oauth-user",
        idempotency_key="first-attempt",
    )
    terminal = None
    for turn in range(turn_limit):
        terminal = store.send_message(
            first["runId"], f"일반 대화 {turn}.", user_id="oauth-user"
        )
    assert terminal is not None
    assert terminal["settlement"]["outcome"] == "HOLD"

    replayed = store.resume_or_create_session(
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        user_id="oauth-user",
        idempotency_key="first-attempt",
    )
    assert replayed["runId"] == first["runId"]

    before_retry = store.character_journey("han-seoyun", user_id="oauth-user")
    retried = store.resume_or_create_session(
        "han-seoyun",
        "FIRST_MEETING_CAFE",
        user_id="oauth-user",
        idempotency_key="retry-after-hold",
    )

    assert before_retry["chapters"][0]["status"] == "FAILED"
    assert retried["runId"] != first["runId"]
    assert retried["debug"]["questSessionId"] == first["debug"]["questSessionId"]


def test_pass_is_sticky_and_unlocks_the_next_chapter() -> None:
    store = PocRunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    created = store.create(
        character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE", user_id="oauth-user"
    )
    for message in _CH1_PASS_MESSAGES:
        store.send_message(created["runId"], message, user_id="oauth-user")
    store.send_message(created["runId"], _CH1_PROPOSAL, user_id="oauth-user")

    journey = store.character_journey("han-seoyun", user_id="oauth-user")

    assert journey["chapters"][0]["status"] == "PASSED"
    assert journey["chapters"][0]["latestOutcome"] == "PASS"
    assert journey["chapters"][1]["status"] == "AVAILABLE"


def test_final_pass_completes_journey_and_unlocks_free_chat() -> None:
    from tests.test_poc_live_play_acceptance import (
        _ch1_pass_assess_payloads,
        _ch1_pass_dialogue_payloads,
        _ch2_pass_assess_payloads,
        _ch2_pass_dialogue_payloads,
        _ch3_pass_assess_payloads,
        _ch3_pass_dialogue_payloads,
        _factory,
        _final,
        _run_ch1_pass,
        _run_ch2_pass,
        _run_ch3_pass,
    )

    factory, _ = _factory(
        dialogue_payloads=[
            *_ch1_pass_dialogue_payloads(),
            *_ch2_pass_dialogue_payloads(),
            *_ch3_pass_dialogue_payloads(),
        ],
        assess_payloads=[
            *_ch1_pass_assess_payloads(),
            *_ch2_pass_assess_payloads(),
            *_ch3_pass_assess_payloads(),
        ],
        final_payloads=[
            _final("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요."),
            _final("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요."),
            _final("ACCEPT", "저도 좋아해요. 우리 이제 연인이에요."),
        ],
    )
    repository = InMemoryChapterRunRepository()
    store = PocRunStore(pipeline_factory=factory, repository=repository)
    ch1 = _run_ch1_pass(store)
    ch2, ch2_run_id = _run_ch2_pass(store, carryover_from_run_id=ch1["runId"])
    ch3, _ = _run_ch3_pass(store, carryover_from_run_id=ch2_run_id)
    assert ch2["settlement"]["outcome"] == "PASS"
    assert ch3["settlement"]["outcome"] == "PASS"

    journey = store.character_journey("han-seoyun")
    completed = repository.find_latest_completed_playthrough(
        user_id="local-dev-user", character_id="han-seoyun"
    )

    assert journey["journeyStatus"] == "COMPLETED"
    assert [chapter["status"] for chapter in journey["chapters"]] == [
        "PASSED",
        "PASSED",
        "PASSED",
    ]
    assert journey["capabilities"]["freeChat"]["unlocked"] is True
    assert journey["capabilities"]["freeChat"]["unlockedAt"] is not None
    assert completed is not None
    assert completed.completed_at is not None

    # A later active journey owns card state, while the earned capability remains
    # derived from completed history.
    new_run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    active_journey = store.character_journey("han-seoyun")
    assert active_journey["journeyStatus"] == "IN_PROGRESS"
    assert active_journey["chapters"][0]["activeRunId"] == new_run["runId"]
    assert active_journey["capabilities"]["freeChat"]["unlocked"] is True
    assert active_journey["capabilities"]["freeChat"]["unlockedAt"] is not None
