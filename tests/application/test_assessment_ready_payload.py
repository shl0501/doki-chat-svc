"""턴 칩 전달용 payload 조립기 (SDD 09 §7).

칩은 원장이 그 턴을 매긴 뒤에만 나간다. 그래서 여기 있는 시험은 전부 실제 run을 돌리고
그 스냅샷을 읽는다 — 원장과 칩이 같은 값을 보는지가 이 조립기의 유일한 계약이다.
"""

from __future__ import annotations

from relationship_quest_chat.application.run_support import assessment_ready_payload
from tests.support.affinity import PASSING_REASON_CYCLE
from tests.support.application_services import application_services
from tests.support.assessment_drain import drain_service_assessments
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.free_chat_ids import (
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)

_FIRST_CODE, _FIRST_AXIS = PASSING_REASON_CYCLE[0]


def _one_turn_run():
    """공략도 게이트가 있는 ch1을 한 턴 돌리고 RunRecord를 돌려준다."""

    services = application_services(
        ScriptedPipeline(
            dialogue_script=[StubDialogue("대사 0")],
            assess_script=[StubAssessment(simple_assessment(_FIRST_CODE, _FIRST_AXIS))],
        )
    )
    run = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID
    )
    services.turns.send_message(run["runId"], "사용자 말 0")
    drain_service_assessments(services)
    return services.handle.require(run["runId"])


def test_payload_carries_the_turn_chip_and_the_affinity_block() -> None:
    record = _one_turn_run()
    gate = record.snapshot.contract.gate_table.affinity

    payload = assessment_ready_payload(
        record.snapshot,
        turn_no=1,
        assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS),
    )

    assert payload["turnNo"] == 1
    assert payload["reaction"]["polarity"] == "POSITIVE"
    assert payload["reaction"]["turnTotal"] > 0
    # 첫 턴이라 누적 점수가 곧 이 턴의 변화량이다. 칩과 게이지가 같은 원장을 읽는다는
    # 것을 이 한 줄이 못 박는다.
    assert payload["affinity"]["score"] == payload["reaction"]["turnTotal"]
    assert payload["affinity"]["target"] == gate.target
    assert payload["reaction"]["category"] == payload["affinity"]["lastTurn"]["topCategory"]


def test_payload_is_none_without_an_affinity_gate() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("통화 대사")]
    )
    call = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id="oauth-user",
        idempotency_key="call-1",
    )
    snapshot = store._app.handle.require(call["runId"], user_id="oauth-user").snapshot

    assert (
        assessment_ready_payload(
            snapshot, turn_no=1, assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS)
        )
        is None
    )


def test_payload_is_none_for_a_turn_the_ledger_has_not_scored() -> None:
    record = _one_turn_run()

    assert (
        assessment_ready_payload(
            record.snapshot,
            turn_no=2,
            assessment=simple_assessment(_FIRST_CODE, _FIRST_AXIS),
        )
        is None
    )
