"""공략도 점수로 판정하는 정산 readiness (SDD 09 §5).

gate.affinity가 있으면 5단계 readiness는 긍정 턴 수·코드 종수 대신 AffinityLedger.score를
본다. 앞 단계(blocker·proposal·phase·prerequisite)와 6단계 PASS는 그대로다. affinity가 없는
계약(아카이브 한서윤)은 decision digest까지 바이트 동일해야 한다.
"""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    GateTable,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.models import ChapterCompletionAction, ChapterOutcome
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.affinity import (
    AFFINITY_RULES_V1,
    AffinityCategory,
    AffinityGate,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventKind,
    TopicEventLedger,
    TopicEventRecord,
)
from tests.support.active_content import active_chapter_revisions
from tests.support.affinity import evidence_ledger
from tests.support.content import (
    ACTIVE_CHARACTER_UIDS,
    ARCHIVED_HAN_QUEST_REVISION,
    active_chapter_count,
    chapter_contract,
)
from tests.support.paths import DATA_DIR

#: PRD §9.1.2 동반 상향 표가 정한 v6 이름. 공략도 게이트를 저작한 계약만 이 값을 싣는다.
AFFINITY_SETTLEMENT_RULE_SET_VERSION = "affinity-settlement-rules-v1"
AFFINITY_METRIC_CATALOG_VERSION = "affinity-metrics-v6"

#: 카테고리 계수 1.0(가중치 10_000 basis points)로 고정한 챕터 목표 50 게이트.
_AFFINITY_GATE = AffinityGate(
    target=50,
    category_weights=dict.fromkeys(AffinityCategory, 10_000),
    rules_version=AFFINITY_RULES_V1,
)

#: 긍정 4턴·코드 2종. 레거시 4/2 판정은 통과하지만 공략도는 34점뿐이다.
_FOUR_POSITIVE_TWO_CODES = (
    ("RESPECTFUL_CURIOSITY",),
    ("EMPATHETIC_RESPONSE",),
    ("RESPECTFUL_CURIOSITY",),
    ("EMPATHETIC_RESPONSE",),
)

#: 같은 턴에 코드를 더해 목표를 넘긴 원장(74점). 턴 수·긍정 턴 수는 그대로다.
_SAME_TURNS_MORE_CODES = (
    ("RESPECTFUL_CURIOSITY", "PLAYFUL_BANTER"),
    ("EMPATHETIC_RESPONSE", "THOUGHTFUL_SELF_DISCLOSURE"),
    ("RESPECTFUL_CURIOSITY", "FLIRTATIOUS_TENSION"),
    ("EMPATHETIC_RESPONSE", "SINCERE_COMPLIMENT"),
)

#: 두 카테고리의 상한(40)을 채워 100점에 닿는 원장.
_FULL_SCORE = (
    ("RESPECTFUL_CURIOSITY", "SHARED_INTEREST"),
    ("RESPECTFUL_CURIOSITY", "SHARED_INTEREST"),
    ("RESPECTFUL_CURIOSITY", "SHARED_INTEREST"),
    ("EMPATHETIC_RESPONSE", "BOUNDARY_RESPECT"),
    ("EMPATHETIC_RESPONSE", "BOUNDARY_RESPECT"),
    ("EMPATHETIC_RESPONSE", "BOUNDARY_RESPECT"),
    ("SINCERE_COMPLIMENT", "THOUGHTFUL_SELF_DISCLOSURE"),
    ("SINCERE_COMPLIMENT", "THOUGHTFUL_SELF_DISCLOSURE"),
)


def _contract(affinity: AffinityGate | None) -> ChapterContract:
    gate_table = GateTable(
        terminal_blockers=frozenset({"BOUNDARY_VIOLATION"}),
        fail_blocker_code="FAIL_TERMINAL_BLOCKER",
        phase_gate=None,
        prerequisite_kind=None,
        prerequisite_activity=None,
        fail_prerequisite_code="FAIL_PREREQUISITE_NOT_DISCLOSED",
        # 레거시 임계값을 그대로 둔 채 affinity만 얹는다 — 두 판정이 갈리는지 보려는 픽스처다.
        min_positive_meaningful=4,
        min_distinct_reasons=2,
        required_reason_code=None,
        readiness_failure_code="FAIL_RELATIONSHIP_READINESS_UNMET",
        no_proposal_failure_code="FAIL_NO_USER_PROPOSAL",
        pass_codes=("PASS_SYNTHETIC",),
        pass_act=ObjectiveAct.ACCEPT,
        affinity=affinity,
    )
    return ChapterContract(
        chapter_key="SYNTHETIC_AFFINITY_CHAPTER",
        scene_key="SYNTHETIC_SCENE",
        entry_stage=Stage.ACQUAINTANCE,
        turn_limit=10,
        starting_relationship_canon=(),
        dialogue_policy_id="synthetic-v1",
        terminal_action=TerminalActionType.USER_PROPOSE_ACTIVITY,
        gate_table=gate_table,
        target_stage=Stage.FLIRTING,
        next_chapter_id=None,
        completion_events=(),
        settlement_rule_set_version="synthetic-settlement-rules-v1",
        metric_catalog_version="synthetic-success-metrics-v1",
    )


def _settle(
    turns: tuple[tuple[str, ...], ...],
    *,
    affinity: AffinityGate | None = _AFFINITY_GATE,
    blockers: frozenset[str] = frozenset(),
):
    run_id = "affinity-settlement-run"
    cutoff = len(turns)
    return ChapterSettlementJudge().decide(
        contract=_contract(affinity),
        state_before_proposal=RelationshipState(
            stage=Stage.ACQUAINTANCE, version=cutoff, blockers=blockers
        ),
        evidence_ledger=evidence_ledger(turns, run_id=run_id, meaningful=True, positive=True),
        topic_ledger=TopicEventLedger(run_id=run_id, processed_turns=cutoff, records=()),
        assessed_through_turn=cutoff,
        settlement_cutoff_turn=cutoff,
        proposal_present=True,
    )


def test_gate_with_affinity_uses_score_not_counts() -> None:
    """긍정 4턴·코드 2종이라 레거시 4/2 판정은 통과하지만 34점이라 DEFER.

    같은 턴에 코드를 더해 74점이 되면 PASS — 판정을 움직인 것은 턴 수가 아니라 점수다.
    """
    deferred = _settle(_FOUR_POSITIVE_TWO_CODES)

    # 진단 지표는 그대로 채워지고, 레거시 임계값(4/2)을 만족한다.
    assert deferred.metrics.positive_meaningful_turns == 4
    assert len(deferred.metrics.distinct_positive_reasons) == 2
    assert deferred.outcome is ChapterOutcome.FAIL
    assert deferred.required_character_act is ObjectiveAct.DEFER
    assert deferred.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert deferred.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    assert deferred.metrics.affinity_score == 34
    assert deferred.metrics.affinity_target == 50
    assert deferred.metrics.affinity_rules_version == AFFINITY_RULES_V1
    assert deferred.metrics.affinity_category_totals == (
        ("INTEREST", 17),
        ("CARE", 17),
        ("CHARM", 0),
        ("SINCERITY", 0),
        ("CERTAINTY", 0),
    )

    passed = _settle(_SAME_TURNS_MORE_CODES)

    assert passed.metrics.positive_meaningful_turns == 4
    assert passed.metrics.affinity_score == 74
    assert passed.outcome is ChapterOutcome.PASS
    assert passed.required_character_act is ObjectiveAct.ACCEPT
    assert passed.reason_codes == ("PASS_SYNTHETIC",)
    assert passed.completion_action is ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
    assert passed.digest != deferred.digest


def test_blocker_beats_full_score() -> None:
    """만점이어도 terminal blocker가 1단계에서 이긴다 — 점수는 진단으로만 남는다."""
    decision = _settle(_FULL_SCORE, blockers=frozenset({"BOUNDARY_VIOLATION"}))

    assert decision.metrics.affinity_score == 100
    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is ObjectiveAct.DECLINE
    assert decision.reason_codes == ("FAIL_TERMINAL_BLOCKER",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    assert decision.metrics.terminal_blockers == ("BOUNDARY_VIOLATION",)


def _archived_chapter_two_decision():
    """아카이브 한서윤 2챕터의 PASS 정산.

    tests/domain/chapter/test_contract.py의
    test_chapter_settlement_judge_passes_ch2_gate_when_affection_disclosed와 같은 픽스처다.
    """
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    run_id = "affection-disclosed-run"
    ledger = evidence_ledger(
        (("REASON_ONE",), ("REASON_ONE",), ("REASON_ONE",), ("REASON_ONE",), ("REASON_TWO",)),
        run_id=run_id,
        meaningful=True,
        positive=True,
    )
    topic_record = TopicEventRecord(
        run_id=run_id,
        turn_no=3,
        rule_set_version=TopicEventLedger(run_id=run_id).rule_set_version,
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.AFFECTION_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence="너랑 있으면 편안해",
        source_message_digest="digest",
    )
    return ChapterSettlementJudge().decide(
        contract=contract,
        state_before_proposal=RelationshipState(stage=Stage.ACQUAINTANCE, version=5),
        evidence_ledger=ledger,
        topic_ledger=TopicEventLedger(run_id=run_id, processed_turns=5, records=(topic_record,)),
        assessed_through_turn=5,
        settlement_cutoff_turn=5,
        proposal_present=True,
    )


def test_gate_without_affinity_is_byte_identical() -> None:
    """affinity 슬롯이 빈 계약의 decision digest는 변경 전 값 그대로다.

    아래 상수는 이 작업 직전 HEAD(f8089e60)를 그대로 체크아웃한 워크트리에서 같은 픽스처로
    뽑은 값이다. 새 필드가 기본값이면 digest 재료에 들어가지 않는다는 것을 이 한 줄이 지킨다.
    """
    decision = _archived_chapter_two_decision()

    assert decision.outcome is ChapterOutcome.PASS
    assert decision.metrics.affinity_score is None
    assert decision.metrics.affinity_target is None
    assert decision.metrics.affinity_category_totals == ()
    assert decision.metrics.affinity_rules_version is None
    assert decision.digest == "9d4f6a8670e2e284ad311cc356f1484a2d29fbfcc4887485acdea47b7c4eae90"


def test_unknown_reason_code_still_raises_in_settlement() -> None:
    """정산은 모르는 코드 앞에서 멈춘다 — 조회 경로와 달리 여기서는 낮은 점수가 오류보다 나쁘다.

    읽기 경로(application/run_support.affinity_payload)는 같은 위반을 삼키고 affinity를
    null로 내려 나머지 run을 읽게 한다. 정산은 그 코드를 0점으로 세면 PASS/FAIL 판정 자체가
    틀리므로 예외를 그대로 올린다.
    """
    with pytest.raises(RelationshipRuleViolation, match="FUTURE_VOCAB_CODE"):
        _settle((("RESPECTFUL_CURIOSITY",), ("FUTURE_VOCAB_CODE",)))


def test_unknown_rules_version_still_raises_in_settlement() -> None:
    """게이트가 코드가 모르는 점수표를 pin했으면 정산은 판정하지 않는다."""
    gate = AffinityGate(
        target=50,
        category_weights=dict.fromkeys(AffinityCategory, 10_000),
        rules_version="affinity-rules-v9",
    )

    with pytest.raises(RelationshipRuleViolation, match="affinity-rules-v9"):
        _settle(_FOUR_POSITIVE_TWO_CODES, affinity=gate)


def _served_definition_runtimes() -> list[tuple[str, dict]]:
    """지금 서빙되는 정의만 (리비전, runtime) 으로 읽는다.

    포인터가 가리키는 것만 본다. 지나간 리비전은 불변이라 옛 버전 문자열을 그대로 싣고
    있어야 하고, 그것을 고치는 것은 재발급이 아니라 역사 위조다.
    """
    runtimes: list[tuple[str, dict]] = []
    for character_uid in ACTIVE_CHARACTER_UIDS:
        for revision in active_chapter_revisions(character_uid):
            path = DATA_DIR / "chapter_definitions" / f"{revision}.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            runtimes.append((revision, payload.get("runtime") or {}))
    return runtimes


def test_affinity_gated_definitions_declare_the_versions_that_judge_them() -> None:
    """공략도로 판정하는 계약이 개수 판정 시절의 버전을 선언하면 회귀가 짝이 안 맞는다.

    이름은 PRD §9.1.2 동반 상향 표가 정한 값이다. 챕터별(first-meeting·first-date·some-date)
    이던 여섯 문자열이 하나의 챕터 중립 쌍으로 모이는 이유는, 세 챕터가 전부 같은 공략도
    점수표(affinity-rules-v1)로 판정되기 때문이다.
    """
    mismatched = [
        name
        for name, runtime in _served_definition_runtimes()
        if (runtime.get("gate") or {}).get("affinity")
        and (
            runtime.get("settlementRuleSetVersion") != AFFINITY_SETTLEMENT_RULE_SET_VERSION
            or runtime.get("metricCatalogVersion") != AFFINITY_METRIC_CATALOG_VERSION
        )
    ]

    assert mismatched == []
    assert len(_served_definition_runtimes()) == active_chapter_count()


def test_definitions_without_an_affinity_gate_keep_their_old_versions() -> None:
    """게이트를 저작하지 않은 계약은 바이트 동일해야 한다 — 버전 문자열도 옛 값 그대로다."""
    for name, runtime in _served_definition_runtimes():
        if (runtime.get("gate") or {}).get("affinity"):
            continue
        assert runtime.get("settlementRuleSetVersion") != AFFINITY_SETTLEMENT_RULE_SET_VERSION, name
        assert runtime.get("metricCatalogVersion") != AFFINITY_METRIC_CATALOG_VERSION, name
