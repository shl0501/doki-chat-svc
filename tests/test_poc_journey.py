"""User/character journey projection and resumable session command."""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from tests.content_contracts import (
    ACTIVE_CH1,
    ACTIVE_CH2,
    ACTIVE_CHARACTER_ID,
    ArchivedDonorContentSource,
)
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
    musical_preference_disclosed,
    simple_assessment,
)
from tests.test_poc_store_persistence import (
    _CH1_PASS_MESSAGES,
    _CH1_PROPOSAL,
    _ch1_pass_pipeline,
)

# 승격 뒤 활성 pointer에서 내려간 donor — 그 팩이 저작한 게이트 의미를 고정하는
# 테스트만 이 id를 쓴다.
_ARCHIVED_HAN = "han-seoyun"


def _ch1_failed_attempt(
    pipeline: ScriptedPipeline,
    messages: tuple[str, ...],
    *,
    character_id: str = ACTIVE_CHARACTER_ID,
    chapter_id: str = ACTIVE_CH1,
    content_source=None,
) -> dict:
    """Run ch1 to a terminal proposal under `pipeline` and return the journey card."""

    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        repository=InMemoryChapterRunRepository(),
        **({} if content_source is None else {"content_source": content_source}),
    )
    created = store.create(
        character_id=character_id, chapter_id=chapter_id, user_id="oauth-user"
    )
    for message in messages:
        store.send_message(created["runId"], message, user_id="oauth-user")
    terminal = store.send_message(created["runId"], _CH1_PROPOSAL, user_id="oauth-user")
    journey = store.character_journey(character_id, user_id="oauth-user")
    return {
        "terminal": terminal,
        "journey": journey,
        "store": store,
        "characterId": character_id,
        "chapterId": chapter_id,
    }


def test_readiness_failure_defers_and_stays_retryable() -> None:
    """A proposal that clears the prerequisite but not the readiness thresholds:
    the attempt fails, the character defers, and the chapter stays retryable."""

    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저는 뮤지컬을 자주 보러 가요.")],
        assess_script=[
            StubAssessment(
                simple_assessment(
                    "RESPECTFUL_CURIOSITY",
                    RelationshipAxis.FAMILIARITY,
                    topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
                )
            )
        ],
        user_final_script=[StubUserFinalMessage(_CH1_PROPOSAL)],
        final_script=[StubDialogue("조금만 더 이야기해 봐요.")],
    )
    result = _ch1_failed_attempt(pipeline, ("뮤지컬 좋아하세요?",))
    run_dto = result["terminal"]
    chapter_card = result["journey"]["chapters"][0]

    assert run_dto["evaluation"] == {
        "phase": "TERMINAL",
        "outcome": "FAIL",
        "completionAction": "RETRY_CHAPTER",
        "summary": "FAIL_RELATIONSHIP_READINESS_UNMET",
    }
    assert run_dto["settlement"]["requiredCharacterAct"] == "DEFER"
    assert chapter_card["status"] == "FAILED"
    assert chapter_card["latestOutcome"] == "FAIL"

    retried = result["store"].resume_or_create_session(
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="retry-after-defer",
    )
    assert retried["runId"] != run_dto["runId"]


def test_prerequisite_failure_declines_and_stays_retryable() -> None:
    """A proposal with no musical disclosure fails the prerequisite gate: the
    character declines, and the chapter is still retryable.

    `FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`는 한서윤 ch1이 저작한 topic 전제 게이트다
    (archived donor behavior). 승격된 5인 ch1은 `prerequisiteKind`가 없으므로 이
    실패 코드 자체가 존재하지 않는다 — 따라서 이 테스트는 활성 카탈로그가 아니라
    아카이브된 한서윤 revision 위에서 그 저작 의미를 그대로 고정한다.
    """

    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("오늘 날씨가 좋네요.")],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            )
        ],
        user_final_script=[StubUserFinalMessage(_CH1_PROPOSAL)],
        final_script=[StubDialogue("미안해요, 아직은 어려울 것 같아요.")],
    )
    result = _ch1_failed_attempt(
        pipeline,
        ("이 동네 자주 오세요?",),
        character_id=_ARCHIVED_HAN,
        chapter_id="FIRST_MEETING_CAFE",
        content_source=ArchivedDonorContentSource(_ARCHIVED_HAN),
    )
    run_dto = result["terminal"]
    chapter_card = result["journey"]["chapters"][0]

    assert run_dto["evaluation"] == {
        "phase": "TERMINAL",
        "outcome": "FAIL",
        "completionAction": "RETRY_CHAPTER",
        "summary": "FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",
    }
    assert run_dto["settlement"]["requiredCharacterAct"] == "DECLINE"
    assert chapter_card["status"] == "FAILED"
    assert chapter_card["latestOutcome"] == "FAIL"

    retried = result["store"].resume_or_create_session(
        result["characterId"],
        result["chapterId"],
        user_id="oauth-user",
        idempotency_key="retry-after-decline",
    )
    assert retried["runId"] != run_dto["runId"]


def _store() -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )


def test_new_journey_has_first_chapter_available_and_free_chat_locked() -> None:
    journey = _store().character_journey(ACTIVE_CHARACTER_ID, user_id="oauth-user")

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
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="card-click-1",
    )
    resumed = store.resume_or_create_session(
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="card-click-2",
    )
    journey = store.character_journey(ACTIVE_CHARACTER_ID, user_id="oauth-user")

    assert resumed["runId"] == first["runId"]
    assert journey["journeyStatus"] == "IN_PROGRESS"
    assert journey["chapters"][0]["status"] == "IN_PROGRESS"
    assert journey["chapters"][0]["activeRunId"] == first["runId"]


def test_session_command_rejects_locked_chapter() -> None:
    store = _store()

    with pytest.raises(PermissionError, match="chapter is locked"):
        store.resume_or_create_session(
            ACTIVE_CHARACTER_ID,
            ACTIVE_CH2,
            user_id="oauth-user",
            idempotency_key="locked-card-click",
        )


def test_session_command_requires_nonempty_idempotency_key() -> None:
    with pytest.raises(ValueError, match="Idempotency-Key"):
        _store().resume_or_create_session(
            ACTIVE_CHARACTER_ID,
            ACTIVE_CH1,
            user_id="oauth-user",
            idempotency_key="   ",
        )


def test_fail_retries_in_same_playthrough_with_a_new_run() -> None:
    from tests.content_contracts import chapter_contract

    turn_limit = chapter_contract(ACTIVE_CHARACTER_ID, ACTIVE_CH1).turn_limit
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(
            ScriptedPipeline(
                dialogue_script=[StubDialogue(f"대사 {turn}.") for turn in range(turn_limit)],
                assess_script=[StubAssessment(simple_assessment()) for _ in range(turn_limit)],
            )
        ),
        repository=InMemoryChapterRunRepository(),
    )
    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="first-attempt",
    )
    terminal = None
    for turn in range(turn_limit):
        terminal = store.send_message(
            first["runId"], f"일반 대화 {turn}.", user_id="oauth-user"
        )
    assert terminal is not None
    # 턴 소진은 입력만 닫는다 — FAIL 판정은 finalize의 것이다.
    assert terminal["chapter"]["status"] == "RESOLVING"
    assert terminal["settlement"] is None

    settled = store.finalize(
        first["runId"], user_id="oauth-user", client_action_id="fail-finalize"
    )
    assert settled["settlement"]["outcome"] == "FAIL"
    assert settled["evaluation"]["completionAction"] == "RETRY_CHAPTER"

    replayed = store.resume_or_create_session(
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="first-attempt",
    )
    assert replayed["runId"] == first["runId"]

    before_retry = store.character_journey(ACTIVE_CHARACTER_ID, user_id="oauth-user")
    retried = store.resume_or_create_session(
        ACTIVE_CHARACTER_ID,
        ACTIVE_CH1,
        user_id="oauth-user",
        idempotency_key="retry-after-fail",
    )

    assert before_retry["chapters"][0]["status"] == "FAILED"
    assert before_retry["chapters"][0]["latestOutcome"] == "FAIL"
    assert retried["runId"] != first["runId"]
    assert retried["debug"]["questSessionId"] == first["debug"]["questSessionId"]


def test_pass_is_sticky_and_unlocks_the_next_chapter() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(_ch1_pass_pipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    created = store.create(
        character_id=ACTIVE_CHARACTER_ID, chapter_id=ACTIVE_CH1, user_id="oauth-user"
    )
    for message in _CH1_PASS_MESSAGES:
        store.send_message(created["runId"], message, user_id="oauth-user")
    store.send_message(created["runId"], _CH1_PROPOSAL, user_id="oauth-user")

    journey = store.character_journey(ACTIVE_CHARACTER_ID, user_id="oauth-user")

    assert journey["chapters"][0]["status"] == "PASSED"
    assert journey["chapters"][0]["latestOutcome"] == "PASS"
    assert journey["chapters"][1]["status"] == "AVAILABLE"


def test_final_pass_completes_journey_and_unlocks_free_chat() -> None:
    # 3챕터 완주 스크립트를 인수 스위트에서 그대로 빌려오므로, 그 스위트와 같은
    # 아카이브 한서윤 overlay 위에서 돌려야 한다(archived donor behavior).
    from tests.test_poc_live_play_acceptance import (
        _HAN,
        _acceptance_store,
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
    store = _acceptance_store(factory, repository=repository)
    ch1 = _run_ch1_pass(store)
    ch2, ch2_run_id = _run_ch2_pass(store, carryover_from_run_id=ch1["runId"])
    ch3, _ = _run_ch3_pass(store, carryover_from_run_id=ch2_run_id)
    assert ch2["settlement"]["outcome"] == "PASS"
    assert ch3["settlement"]["outcome"] == "PASS"

    journey = store.character_journey(_HAN)
    completed = repository.find_latest_completed_playthrough(
        user_id="local-dev-user", character_id=_HAN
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
    new_run = store.create(character_id=_HAN, chapter_id="FIRST_MEETING_CAFE")
    active_journey = store.character_journey(_HAN)
    assert active_journey["journeyStatus"] == "IN_PROGRESS"
    assert active_journey["chapters"][0]["activeRunId"] == new_run["runId"]
    assert active_journey["capabilities"]["freeChat"]["unlocked"] is True
    assert active_journey["capabilities"]["freeChat"]["unlockedAt"] is not None
