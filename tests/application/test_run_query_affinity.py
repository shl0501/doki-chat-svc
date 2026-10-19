"""DTO에 실리는 공략도와 반응 칩 (SDD 09 §7).

공략도 원장은 저장하지 않는다 — 읽을 때마다 evidence 원장에서 다시 계산한다(SDD 09 §9).
그래서 여기 있는 DTO 테스트는 전부 실제 run을 돌린 뒤 읽기 경로가 무엇을 내는지 본다.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from relationship_quest_chat.application.run_support import (
    PENALTY_DISPLAY_NAMES,
    affinity_payload,
    reaction,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
    TurnAffinity,
)
from relationship_quest_chat.domain.relationship.models import (
    RelationshipAxis,
    RelationshipState,
)
from tests.support.affinity import PASSING_REASON_CYCLE, evidence_ledger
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
from tests.support.proposals import impact
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    StubAssessment,
    StubDialogue,
    pass_ch1_run,
    simple_assessment,
    store_for_ch1_pass,
)

#: 세 턴에 서로 다른 카테고리를 하나씩 쌓는 대본. 같은 코드를 반복하지 않아 novelty
#: 감쇠가 없고 카테고리 상한에도 닿지 않으므로 기대값이 한눈에 읽힌다.
_THREE_TURNS = PASSING_REASON_CYCLE[:3]


def _three_turn_run():
    """공략도 게이트가 있는 ch1을 3턴 돌리고 (DTO, RunRecord)를 돌려준다."""

    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"대사 {index}") for index in range(3)],
        assess_script=[
            StubAssessment(simple_assessment(code, axis)) for code, axis in _THREE_TURNS
        ],
    )
    services = application_services(pipeline)
    run = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )
    for index in range(3):
        services.turns.send_message(run["runId"], f"사용자 말 {index}")
    drain_service_assessments(services)
    return services.query.get(run["runId"]), services.handle.require(run["runId"])


def test_run_dto_carries_the_affinity_ledger_recomputed_from_evidence() -> None:
    """읽기 경로가 낸 점수는 같은 원장으로 도메인이 계산한 점수와 같아야 한다."""

    dto, record = _three_turn_run()

    gate = record.snapshot.contract.gate_table.affinity
    expected = AffinityLedger.from_evidence(
        record.snapshot.evidence_ledger,
        gate=gate,
        rules=AffinityRules.for_version(gate.rules_version),
    )
    affinity = dto["affinity"]

    assert affinity["score"] == expected.score
    assert affinity["target"] == gate.target
    assert affinity["rulesVersion"] == gate.rules_version
    assert affinity["categoryTotals"] == {
        category.value: expected.category_totals[category] for category in AffinityCategory
    }
    assert affinity["lastTurn"]["turnNo"] == 3
    assert affinity["lastTurn"]["topCategory"] is None
    assert affinity["lastTurn"]["gains"] == [
        [code, points] for code, points in expected.turns[-1].gains
    ]
    assert affinity["lastTurn"]["penalty"] == 0


def test_a_run_with_no_turns_yet_has_an_affinity_block_without_a_last_turn() -> None:
    services = application_services(ScriptedPipeline())
    run = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )

    affinity = services.query.get(run["runId"])["affinity"]

    assert affinity["score"] == 0
    assert affinity["lastTurn"] is None


def test_free_chat_run_has_no_affinity() -> None:
    """통화 계약에는 게이트 표가 없다 — 칩도 목표도 없으므로 null이다."""

    store = free_chat_store()
    completed_park_sera_playthrough(store)
    store._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue("통화 대사")])
    call = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id="oauth-user",
        idempotency_key="call-1",
    )

    assert call["affinity"] is None


#: 이 run을 매긴 어휘보다 새로운 코드. assessor 어휘가 앞서 나간 run을 흉내 낸다.
_FUTURE_CODE = "FUTURE_VOCAB_CODE"


def test_unknown_reason_code_degrades_the_affinity_block_to_null(caplog) -> None:
    """모르는 이유 코드는 affinity만 null로 내린다 — run 조회 전체를 깨지 않는다.

    대본·정산·4축은 그대로 읽히는 run인데 표시용 점수 하나 때문에 GET /v1/runs/{runId}가
    500이 되면 사용자는 읽을 수 있는 자기 run을 못 본다. 대신 경고 한 줄을 남긴다.
    """
    _, record = _three_turn_run()
    codes: list[list[str]] = [[code] for code, _ in _THREE_TURNS]
    codes[-1] = [_FUTURE_CODE]
    old_gate = replace(
        record.snapshot.contract.gate_table.affinity,
        rules_version="affinity-rules-v1",
    )
    snapshot = replace(
        record.snapshot,
        contract=replace(
            record.snapshot.contract,
            gate_table=replace(record.snapshot.contract.gate_table, affinity=old_gate),
        ),
        evidence_ledger=evidence_ledger(codes, run_id=record.run_id),
    )

    with caplog.at_level(logging.WARNING):
        assert affinity_payload(snapshot) is None

    assert record.run_id in caplog.text
    assert _FUTURE_CODE in caplog.text


def test_unknown_rules_version_degrades_the_affinity_block_to_null(caplog) -> None:
    """게이트가 코드가 모르는 점수표를 pin해도 나머지 run은 그대로 읽힌다."""

    _, record = _three_turn_run()
    gate = record.snapshot.contract.gate_table.affinity
    contract = replace(
        record.snapshot.contract,
        gate_table=replace(
            record.snapshot.contract.gate_table,
            affinity=AffinityGate(
                target=gate.target,
                category_weights=dict(gate.category_weights),
                rules_version="affinity-rules-v9",
            ),
        ),
    )
    snapshot = replace(record.snapshot, contract=contract)

    with caplog.at_level(logging.WARNING):
        assert affinity_payload(snapshot) is None

    assert record.run_id in caplog.text
    assert "affinity-rules-v9" in caplog.text


def test_settlement_carries_the_affinity_score_target_and_category_totals() -> None:
    settlement = pass_ch1_run(store_for_ch1_pass())["settlement"]

    assert settlement["affinityTarget"] == 50
    assert settlement["affinityScore"] >= settlement["affinityTarget"]
    assert set(settlement["affinityCategoryTotals"]) == {
        category.value for category in AffinityCategory
    }
    assert sum(settlement["affinityCategoryTotals"].values()) == 0


def _turn(
    *,
    gains: tuple[tuple[str, int], ...],
    penalty: int,
    top_category: AffinityCategory | None,
) -> TurnAffinity:
    turn_total = sum(points for _, points in gains) - penalty
    return TurnAffinity(
        turn_no=1,
        gains=gains,
        penalty=penalty,
        turn_total=turn_total,
        top_category=top_category,
        score_after=max(0, turn_total),
    )


def _assessment(*reason_codes: str) -> TurnAssessment:
    return TurnAssessment(
        impacts=tuple(impact(RelationshipAxis.FAMILIARITY, code) for code in reason_codes),
        meaningful=False,
    )


def test_reaction_labels_a_positive_turn_with_its_category_name() -> None:
    chip = reaction(
        RelationshipState(),
        _assessment("RESPECTFUL_CURIOSITY"),
        turn_affinity=_turn(
            gains=(("RESPECTFUL_CURIOSITY", 10),),
            penalty=0,
            top_category=AffinityCategory.INTEREST,
        ),
        rules=AffinityRules.v1(),
    )

    assert chip["label"] == "관심"
    assert chip["category"] == "INTEREST"
    assert chip["turnTotal"] == 10
    assert chip["polarity"] == "POSITIVE"
    assert chip["reasonCodes"] == ["RESPECTFUL_CURIOSITY"]


def test_reaction_labels_a_negative_turn_with_its_largest_penalty_code() -> None:
    chip = reaction(
        RelationshipState(),
        _assessment("INCONSISTENT", "PRESSURE_OR_HOSTILITY"),
        turn_affinity=_turn(gains=(), penalty=13, top_category=None),
        rules=AffinityRules.v1(),
    )

    assert chip["label"] == PENALTY_DISPLAY_NAMES["PRESSURE_OR_HOSTILITY"]
    assert chip["category"] is None
    assert chip["turnTotal"] == -13
    assert chip["polarity"] == "NEGATIVE"


def test_reaction_reads_no_change_when_a_capped_gain_moves_nothing() -> None:
    """카테고리 상한에 걸려 0점이 된 턴은 칩도 "변화 없음"이다.

    top_category는 여전히 코드가 있는 쪽을 가리키지만 점수는 움직이지 않았다 — 칩이
    "관심"이라고 말하면 오르지 않은 점수가 오른 것처럼 읽힌다.
    """

    chip = reaction(
        RelationshipState(),
        _assessment("RESPECTFUL_CURIOSITY"),
        turn_affinity=_turn(
            gains=(("RESPECTFUL_CURIOSITY", 0),),
            penalty=0,
            top_category=AffinityCategory.INTEREST,
        ),
        rules=AffinityRules.v1(),
    )

    assert chip["label"] == "변화 없음"
    assert chip["category"] is None
    assert chip["turnTotal"] == 0
    assert chip["polarity"] == "NEUTRAL"


def test_reaction_without_a_gate_reads_no_change() -> None:
    """공략도가 없는 계약의 칩은 셀 것이 없다.

    예전에는 4축 변화 합을 읽었는데, 평가기가 축을 제안하지 않게 된 뒤로 그 합은 이미
    언제나 0이었다. 축이 상태에서 사라진 지금 칩은 같은 값을 다른 경로로 낸다 —
    극성은 중립이고 turnTotal은 비어 있으며 이유 코드만 남는다.
    """

    chip = reaction(RelationshipState(), _assessment("RESPECTFUL_CURIOSITY"))

    assert chip["polarity"] == "NEUTRAL"
    assert chip["category"] is None
    assert chip["turnTotal"] is None
    assert chip["label"] == "변화 없음"
    assert chip["reasonCodes"] == ["RESPECTFUL_CURIOSITY"]


def test_every_penalty_code_has_a_display_name() -> None:
    """차감 코드가 늘면 표시명도 함께 늘어야 한다 — 칩이 코드 문자열을 노출하지 않도록."""

    assert set(PENALTY_DISPLAY_NAMES) == set(AffinityRules.v1().penalty_by_code)
