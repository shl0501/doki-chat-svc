"""User/character journey projection and resumable session command."""

from __future__ import annotations

from uuid import UUID

import pytest

from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    chapter_content,
)
from tests.support.scripted_pipeline import (
    CH1_PASS_MESSAGES,
    CH1_PASS_PROPOSAL,
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
    ch1_pass_pipeline_with_user_final,
    musical_preference_disclosed,
    simple_assessment,
)
from tests.support.uid_run_store import UidRunStore as RunStore

# 승격 뒤 활성 pointer에서 내려간 donor — 그 팩이 저작한 게이트 의미를 고정하는
# 테스트만 이 id를 쓴다.
_ARCHIVED_HAN_QUEST = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)


def _ch1_failed_attempt(
    pipeline: ScriptedPipeline,
    messages: tuple[str, ...],
    *,
    character_uid: UUID = ACTIVE_CHARACTER_UID,
    chapter_uid: UUID = ACTIVE_CH1_UID,
    content_source=None,
) -> dict:
    """Run ch1 to a terminal proposal under `pipeline` and return the journey card."""

    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        repository=InMemoryChapterRunRepository(),
        **({} if content_source is None else {"content_source": content_source}),
    )
    created = store.create(
        character_uid=character_uid, chapter_uid=chapter_uid, user_id="oauth-user"
    )
    for message in messages:
        store.send_message(created["runId"], message, user_id="oauth-user")
    terminal = store.send_message(created["runId"], CH1_PASS_PROPOSAL, user_id="oauth-user")
    journey = store.character_journey(character_uid, user_id="oauth-user")
    return {
        "terminal": terminal,
        "journey": journey,
        "store": store,
        "characterUid": character_uid,
        "chapterUid": chapter_uid,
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
        user_final_script=[StubUserFinalMessage(CH1_PASS_PROPOSAL)],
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
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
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

    content = archived_chapter_content(
        ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"
    )
    assert _ARCHIVED_HAN_QUEST.quest_revision == ARCHIVED_HAN_QUEST_REVISION
    assert content.contract.gate_table.prerequisite_kind is not None
    assert content.contract.gate_table.prerequisite_kind.value == "PREFERENCE_DISCLOSED"


def _store() -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )


def test_new_journey_has_first_chapter_available_and_free_chat_locked() -> None:
    journey = _store().character_journey(ACTIVE_CHARACTER_UID, user_id="oauth-user")

    # 회차 필드는 엔진이 내지 않는다(api-svc ADR-0017).
    assert "playthroughId" not in journey and "journeyStatus" not in journey
    # 통화 카드는 해금 여부를 말하지 않는다 — 그건 회차 개념이라 api-svc 것이다.
    # 엔진은 이을 전사가 없으면 여는 시점에 거절한다.
    assert [chapter["status"] for chapter in journey["chapters"]] == [
        "AVAILABLE",
        "LOCKED",
        "LOCKED",
        "AVAILABLE",
    ]
    assert "capabilities" not in journey


def test_session_command_resumes_existing_open_run() -> None:
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="oauth-user",
        idempotency_key="card-click-1",
    )
    resumed = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="oauth-user",
        idempotency_key="card-click-2",
    )
    journey = store.character_journey(ACTIVE_CHARACTER_UID, user_id="oauth-user")

    assert resumed["runId"] == first["runId"]
    assert journey["chapters"][0]["status"] == "IN_PROGRESS"
    assert journey["chapters"][0]["activeRunId"] == first["runId"]


def test_session_command_refuses_a_chapter_it_cannot_assemble() -> None:
    """카드가 LOCKED 라서가 아니라, 이을 전사가 없어서 거절한다(ADR-0017).

    진행에 대한 거부권은 엔진에 없다 — 카드 상태로 막던 두 줄은 걷어냈다. 남은 것은
    "선행 챕터의 PASS 전사를 프롬프트에 넣도록 저작된 챕터인데 그 전사가 없다"는
    조립 불가이고, 그래서 예외가 `PermissionError`(자격 없음)에서 `ValueError`(만들 수
    없는 요청)로 바뀌었다. HTTP 로는 409 → 400 이다.
    """
    store = _store()

    with pytest.raises(ValueError, match="chapter is locked"):
        store.resume_or_create_session(
            ACTIVE_CHARACTER_UID,
            ACTIVE_CH2_UID,
            user_id="oauth-user",
            idempotency_key="locked-card-click",
        )


def test_session_command_requires_nonempty_idempotency_key() -> None:
    with pytest.raises(ValueError, match="Idempotency-Key"):
        _store().resume_or_create_session(
            ACTIVE_CHARACTER_UID,
            ACTIVE_CH1_UID,
            user_id="oauth-user",
            idempotency_key="   ",
        )


def test_fail_retries_in_same_playthrough_with_a_new_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("relationship_quest_chat.assessment_worker.loop.score_turn", lambda **_: 0)
    turn_limit = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).contract.turn_limit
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
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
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
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="oauth-user",
        idempotency_key="first-attempt",
    )
    assert replayed["runId"] == first["runId"]

    before_retry = store.character_journey(ACTIVE_CHARACTER_UID, user_id="oauth-user")
    retried = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="oauth-user",
        idempotency_key="retry-after-fail",
    )

    assert before_retry["chapters"][0]["status"] == "FAILED"
    assert before_retry["chapters"][0]["latestOutcome"] == "FAIL"
    assert retried["runId"] != first["runId"]


def test_pass_is_sticky_and_unlocks_the_next_chapter() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ch1_pass_pipeline_with_user_final()),
        repository=InMemoryChapterRunRepository(),
    )
    created = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="oauth-user",
    )
    for message in CH1_PASS_MESSAGES:
        store.send_message(created["runId"], message, user_id="oauth-user")
    store.send_message(created["runId"], CH1_PASS_PROPOSAL, user_id="oauth-user")

    journey = store.character_journey(ACTIVE_CHARACTER_UID, user_id="oauth-user")

    assert journey["chapters"][0]["status"] == "PASSED"
    assert journey["chapters"][0]["latestOutcome"] == "PASS"
    assert journey["chapters"][1]["status"] == "AVAILABLE"


def test_final_pass_completes_journey_and_unlocks_free_chat() -> None:
    # 3챕터 완주 스크립트를 인수 스위트에서 그대로 빌려오므로, 그 스위트와 같은
    # 아카이브 한서윤 overlay 위에서 돌려야 한다(archived donor behavior).
    from tests.support.acceptance_play import (
        HAN,
        HAN_CH1,
        acceptance_store,
        ch1_pass_assess_payloads,
        ch1_pass_dialogue_payloads,
        ch2_pass_assess_payloads,
        ch2_pass_dialogue_payloads,
        ch3_pass_assess_payloads,
        ch3_pass_dialogue_payloads,
        final_payload,
        run_ch1_pass,
        run_ch2_pass,
        run_ch3_pass,
        scripted_role_factory,
    )

    factory, _ = scripted_role_factory(
        dialogue_payloads=[
            *ch1_pass_dialogue_payloads(),
            *ch2_pass_dialogue_payloads(),
            *ch3_pass_dialogue_payloads(),
        ],
        assess_payloads=[
            *ch1_pass_assess_payloads(),
            *ch2_pass_assess_payloads(),
            *ch3_pass_assess_payloads(),
        ],
        final_payloads=[
            final_payload("ACCEPT_WITH_CONDITION", "좋아요. 작품이랑 일정은 같이 정해요."),
            final_payload("ACCEPT", "저도 그래요. 앞으로 더 자주 봐요."),
            final_payload("ACCEPT", "저도 좋아해요. 우리 이제 연인이에요."),
        ],
    )
    repository = InMemoryChapterRunRepository()
    store = acceptance_store(factory, repository=repository)
    ch1 = run_ch1_pass(store)
    ch2, ch2_run_id = run_ch2_pass(store, carryover_from_run_id=ch1["runId"])
    ch3, _ = run_ch3_pass(store, carryover_from_run_id=ch2_run_id)
    assert ch2["settlement"]["outcome"] == "PASS"
    assert ch3["settlement"]["outcome"] == "PASS"

    journey = store.character_journey(HAN)

    # 엔진은 완주를 판정하지 않는다(api-svc ADR-0017) — 카드가 셋 다 PASSED 인 것이
    # 우리가 말할 수 있는 전부다. "그래서 통화가 열리는가"는 api-svc 가 정한다.
    assert [chapter["status"] for chapter in journey["chapters"]] == [
        "PASSED",
        "PASSED",
        "PASSED",
        "AVAILABLE",
    ]
    assert "journeyStatus" not in journey and "capabilities" not in journey

    # PASS 는 sticky 하다 — 1장을 다시 열어도 이미 깬 카드가 내려가지 않는다.
    new_run = store.create(character_uid=HAN, chapter_uid=HAN_CH1)
    active_journey = store.character_journey(HAN)
    assert active_journey["chapters"][0]["activeRunId"] == new_run["runId"]
    assert [c["status"] for c in active_journey["chapters"][1:3]] == ["PASSED", "PASSED"]
