"""`chapter_serde` 라운드트립 — 실제 runtime 산출 스냅샷의 무손실 왕복 고정.

모든 시나리오는 **실제 `ChapterRuntime`**을 합성 `TurnAssessment`로 구동해 만든다
(도메인 수정 없음). 저장 표현을 손으로 조립한 스냅샷으로 검증하면 실제로 도달 가능한
상태가 아닌 것을 왕복시키게 되므로, 빌더는 전부 runtime API(`commit_dialogue` /
`submit_assessment` / `begin_final_proposal` / `settle` / `complete`)만
쓴다.

게이트는 네 가지다.

1. `rebuilt == snapshot` — frozen dataclass 깊은 등가.
2. 세 ledger의 `digest` 등가 — 정산 판정이 digest를 다시 읽으므로 byte-동일이어야 한다.
3. `snapshot_to_rows(rebuilt) == rows` — 고정점.
4. 모든 행 dict가 JSON 안전(`json.loads(json.dumps(x)) == x`)이고 키가 태스크 1의 DB
   컬럼명 부분집합.
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.storage import chapter_serde as chapter_serde_module
from relationship_quest_chat.adapters.storage.chapter_serde import (
    ChapterSerdeError,
    RunRows,
    snapshot_from_rows,
    snapshot_to_rows,
    turn_assessment_from_payload,
    turn_assessment_to_payload,
)
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime, ChapterSnapshot
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from tests.support.proposals import impact
from tests.support.run_scenarios import (
    MUSICAL_EVIDENCE,
    SCENARIOS,
    ch1_ready,
    scenario_active_assessed,
    scenario_ch2_active_with_selection,
    scenario_completed_pass,
    scenario_meaningful_not_positive,
    scenario_no_proposal_fail,
    scenario_pending_out_of_order,
    scenario_resolving_pass,
    scenario_settlement_only_completed,
    start_run,
    start_run_kwargs,
)

# ---------------------------------------------------------------------------
# 시나리오 빌더 (전부 실제 runtime 구동)
# ---------------------------------------------------------------------------


def _from_rows(
    snapshot: ChapterSnapshot,
    rows: RunRows | None = None,
    **kwargs,
) -> ChapterSnapshot:
    kwargs.setdefault("contract", snapshot.contract)
    kwargs.setdefault("assets", snapshot.assets)
    kwargs.setdefault(
        "initial_state",
        RelationshipState(stage=snapshot.contract.entry_stage),
    )
    return snapshot_from_rows(
        run_id=snapshot.run_id,
        chapter_key=snapshot.contract.chapter_key,
        rows=rows if rows is not None else snapshot_to_rows(snapshot),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 공통 어서션
# ---------------------------------------------------------------------------


def _json_view(rows: RunRows) -> dict:
    return {
        "dialogue_turns": list(rows.dialogue_turns),
        "turn_assessments": list(rows.turn_assessments),
        "relationship_events": list(rows.relationship_events),
        "topic_events": list(rows.topic_events),
        "objective_events": list(rows.objective_events),
        "aggregate": rows.aggregate,
        "final_proposal": rows.final_proposal,
        "settlement": rows.settlement,
        "run_fields": rows.run_fields,
    }


def assert_json_safe(rows: RunRows) -> None:
    """모든 payload/jsonb 바인딩 값이 순수 JSON 값만 담는지."""

    view = _json_view(rows)
    assert json.loads(json.dumps(view)) == view


def assert_roundtrip(snapshot: ChapterSnapshot) -> RunRows:
    rows = snapshot_to_rows(snapshot)
    assert_json_safe(rows)
    rebuilt = _from_rows(snapshot, rows)
    # 전체 등가가 게이트다. `contract`/`assets`는 값 등가 frozen dataclass라
    # 필드별 비교로 낮출 필요가 없다(낮춰야 한다면 어느 필드가 왜인지 주석 필수).
    assert rebuilt == snapshot
    assert rebuilt.evidence_ledger.digest == snapshot.evidence_ledger.digest
    assert rebuilt.topic_ledger.digest == snapshot.topic_ledger.digest
    assert rebuilt.objective_ledger.digest == snapshot.objective_ledger.digest
    assert snapshot_to_rows(rebuilt) == rows
    return rows


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_snapshot_rows_roundtrip_is_lossless(name: str) -> None:
    assert_roundtrip(SCENARIOS[name]())


def test_settlement_next_chapter_uid_round_trips_as_canonical_json() -> None:
    runtime, snapshot = ch1_ready("run_uid_settlement")
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="다음에 같이 뮤지컬 보러 가실래요?",
        evidence="뮤지컬 보러 가실래요",
    )
    assert snapshot.settlement_cutoff_turn is not None
    next_chapter_uid = UUID("21111111-1111-4111-8111-222222222222")
    decision = ChapterSettlementJudge().decide(
        contract=snapshot.contract,
        state_before_proposal=snapshot.state,
        evidence_ledger=snapshot.evidence_ledger,
        topic_ledger=snapshot.topic_ledger,
        assessed_through_turn=snapshot.assessed_through_turn,
        settlement_cutoff_turn=snapshot.settlement_cutoff_turn,
        next_chapter_uid=next_chapter_uid,
    )
    snapshot = replace(snapshot, settlement=decision)

    rows = snapshot_to_rows(snapshot)
    assert rows.settlement is not None
    assert rows.settlement["payload"]["nextChapterUid"] == str(next_chapter_uid)
    assert "nextChapterId" not in rows.settlement["payload"]
    rebuilt = _from_rows(snapshot, rows)

    assert rebuilt.settlement is not None
    assert rebuilt.settlement.next_chapter_uid == next_chapter_uid
    assert isinstance(rebuilt.settlement.next_chapter_uid, UUID)
    with pytest.raises(TypeError, match="next_chapter_uid"):
        replace(decision, next_chapter_uid="FIRST_DATE_MUSICAL")  # type: ignore[arg-type]


def test_settlement_affinity_metrics_round_trip_byte_for_byte() -> None:
    """공략도 네 필드(SDD 09 §5)가 저장 payload를 지나서도 값·digest 그대로 돌아오는지."""
    snapshot = scenario_completed_pass()
    assert snapshot.settlement is not None
    metrics = replace(
        snapshot.settlement.metrics,
        affinity_score=57,
        affinity_target=50,
        affinity_category_totals=(
            ("INTEREST", 17),
            ("CARE", 17),
            ("CHARM", 10),
            ("SINCERITY", 13),
            ("CERTAINTY", 0),
        ),
        affinity_rules_version="affinity-rules-v1",
    )
    snapshot = replace(snapshot, settlement=replace(snapshot.settlement, metrics=metrics))

    rows = assert_roundtrip(snapshot)

    stored = rows.settlement["payload"]["metrics"]
    assert stored["affinityScore"] == 57
    assert stored["affinityTarget"] == 50
    assert stored["affinityCategoryTotals"] == [
        ["INTEREST", 17],
        ["CARE", 17],
        ["CHARM", 10],
        ["SINCERITY", 13],
        ["CERTAINTY", 0],
    ]
    assert stored["affinityRulesVersion"] == "affinity-rules-v1"
    rebuilt = _from_rows(snapshot, rows)
    assert rebuilt.settlement is not None
    assert rebuilt.settlement.metrics == metrics
    assert rebuilt.settlement.digest == snapshot.settlement.digest


def test_legacy_settlement_payload_without_affinity_keys_loads_defaults() -> None:
    """이 변경 전에 쓰인 행에는 affinity 키가 없다 — 실패하지 않고 기본값으로 읽어야 한다."""
    snapshot = scenario_completed_pass()
    rows = snapshot_to_rows(snapshot)
    assert rows.settlement is not None
    legacy_metrics = {
        key: value
        for key, value in rows.settlement["payload"]["metrics"].items()
        if not key.startswith("affinity")
    }
    assert "affinityScore" not in legacy_metrics
    legacy_payload = {**rows.settlement["payload"], "metrics": legacy_metrics}
    legacy_rows = replace(rows, settlement={**rows.settlement, "payload": legacy_payload})

    rebuilt = _from_rows(snapshot, legacy_rows)

    assert rebuilt.settlement is not None
    assert rebuilt.settlement.metrics.affinity_score is None
    assert rebuilt.settlement.metrics.affinity_target is None
    assert rebuilt.settlement.metrics.affinity_category_totals == ()
    assert rebuilt.settlement.metrics.affinity_rules_version is None
    assert rebuilt == snapshot


# ---------------------------------------------------------------------------
# 행 모양이 태스크 1 스키마의 컬럼명과 일치하는지
# ---------------------------------------------------------------------------


def _columns(table) -> set[str]:
    return {column.name for column in table.columns}


def test_row_keys_are_db_column_names() -> None:
    rows = snapshot_to_rows(scenario_completed_pass())

    for row in rows.dialogue_turns:
        assert set(row) <= _columns(schema.dialogue_turns)
    for row in rows.turn_assessments:
        assert set(row) == {"turn_no", "payload"}
        assert set(row) <= _columns(schema.turn_assessments)
    for row in rows.relationship_events:
        assert set(row) <= _columns(schema.relationship_events)
    for row in rows.topic_events:
        assert set(row) <= _columns(schema.topic_events)
    for row in rows.objective_events:
        assert set(row) <= _columns(schema.objective_events)
    assert set(rows.aggregate) <= _columns(schema.chapter_run_aggregate)
    assert set(rows.run_fields) <= _columns(schema.chapter_runs)
    assert rows.final_proposal is not None
    assert set(rows.final_proposal) <= _columns(schema.final_proposals)
    assert rows.settlement is not None
    assert set(rows.settlement) <= _columns(schema.settlements)

    # run_id/assessor_version/client_message_id는 adapter가 채운다(행 dict에 없다).
    assert not any("run_id" in row for row in rows.dialogue_turns)
    assert not any("assessor_version" in row for row in rows.turn_assessments)


def test_aggregate_meaningful_count_is_not_the_readiness_input() -> None:
    """두 비정규화 컬럼의 정의가 서로 다르다는 것을 고정한다.

    `meaningful_count`는 관측용(엔진이 evidence를 반영한 턴 수)이고
    `distinct_positive_reasons`는 judge와 같은 정의(positive 레코드의 reason 합집합)다.
    한쪽이 다른 쪽 정의로 드리프트하면 이 테스트가 깨진다.
    """

    snapshot = scenario_meaningful_not_positive()
    rows = snapshot_to_rows(snapshot)
    records = snapshot.evidence_ledger.records
    meaningful = [record for record in records if record.meaningful]
    positive = [record for record in records if record.positive]
    # 두 정의가 실제로 갈라지는 시나리오여야 아래 어서션이 의미를 가진다.
    assert len(meaningful) == 2
    assert len(positive) == 1

    assert rows.aggregate["meaningful_count"] == len(meaningful) == 2
    # positive 기준으로 드리프트하면 1이 된다.
    assert rows.aggregate["meaningful_count"] != len(positive)

    judge_reasons = sorted(
        {reason for record in positive for reason in record.reason_codes}
    )
    assert rows.aggregate["distinct_positive_reasons"] == judge_reasons
    assert rows.aggregate["distinct_positive_reasons"] == ["SHARED_INTEREST"]
    # meaningful 기준으로 드리프트하면 부정 reason이 섞여 들어온다.
    assert "PRESSURE_OR_HOSTILITY" not in rows.aggregate["distinct_positive_reasons"]


def test_aggregate_positive_reasons_match_the_settled_judge_metrics() -> None:
    """정산이 난 run에서는 judge가 낸 metrics와 글자 그대로 같아야 한다."""

    snapshot = scenario_completed_pass()
    rows = snapshot_to_rows(snapshot)
    assert snapshot.settlement is not None

    assert rows.aggregate["distinct_positive_reasons"] == list(
        snapshot.settlement.metrics.distinct_positive_reasons
    )
    assert (
        rows.settlement is not None
        and rows.settlement["payload"]["metrics"]["positiveMeaningfulTurns"]
        == snapshot.settlement.metrics.positive_meaningful_turns
    )


def test_run_fields_and_aggregate_carry_projector_state() -> None:
    snapshot = scenario_pending_out_of_order()
    rows = snapshot_to_rows(snapshot)

    assert rows.run_fields == {
        "status": "ACTIVE",
        "current_turn_no": 3,
        "assessed_through_turn": 1,
        "opening_dialogue": None,
    }
    assert rows.aggregate["assessed_through_turn"] == 1
    # 네 축 컬럼은 은퇴했다. aggregate가 여전히 싣는 것은 projector가 움직이는 값뿐이다.
    assert "familiarity" not in rows.aggregate
    assert sorted(rows.aggregate["flags"]) == sorted(snapshot.state.flags)


def test_opening_dialogue_survives_row_round_trip() -> None:
    """Catch a pin that dies because run_fields omit opening_dialogue."""
    snapshot = ChapterRuntime().start(
        "run_open",
        opening_dialogue="안녕하세요, 반가워요.",
        **start_run_kwargs(),
    )
    rows = snapshot_to_rows(snapshot)
    assert rows.run_fields["opening_dialogue"] == "안녕하세요, 반가워요."
    rebuilt = _from_rows(snapshot, rows)
    assert rebuilt.opening_dialogue == "안녕하세요, 반가워요."
    assert rebuilt.dialogue_turns == ()


def test_missing_opening_dialogue_round_trips_as_none() -> None:
    snapshot = ChapterRuntime().start("run_old", **start_run_kwargs())
    rebuilt = _from_rows(snapshot)
    assert rebuilt.opening_dialogue is None


# ---------------------------------------------------------------------------
# D1 relationship_events 규약
# ---------------------------------------------------------------------------


def test_empty_evidence_turn_is_envelope_only() -> None:
    snapshot = scenario_pending_out_of_order()
    rows = snapshot_to_rows(snapshot)

    turn_rows = [row for row in rows.relationship_events if row["turn_no"] == 1]
    assert len(turn_rows) == 1
    envelope = turn_rows[0]
    assert envelope["seq"] == 0
    assert envelope["kind"] == "TURN"
    assert envelope["axis"] is None
    assert envelope["delta"] is None
    assert envelope["payload"]["reasonCodes"] == []
    assert envelope["payload"]["meaningful"] is False


def test_impact_and_flag_rows_follow_the_envelope() -> None:
    snapshot = scenario_completed_pass()
    rows = snapshot_to_rows(snapshot)

    turn_rows = sorted(
        (row for row in rows.relationship_events if row["turn_no"] == 1),
        key=lambda row: row["seq"],
    )
    assert [row["kind"] for row in turn_rows] == ["TURN", "IMPACT", "IMPACT", "FLAG"]
    assert [row["seq"] for row in turn_rows] == [0, 1, 2, 3]
    first_impact = turn_rows[1]
    assert first_impact["axis"] == "FAMILIARITY"
    assert first_impact["reason"] == "SHARED_INTEREST"
    assert first_impact["delta"] == snapshot.evidence_ledger.records[0].applied_impacts[0].delta
    assert set(first_impact["payload"]) == {
        "direction",
        "requestedMagnitude",
        "appliedMagnitude",
        "noveltyBasisPoints",
    }
    assert turn_rows[3]["reason"] == "SHARED_INTEREST_DISCOVERED"
    assert turn_rows[3]["payload"] == {}


def test_topic_and_objective_event_types_use_the_documented_format() -> None:
    rows = snapshot_to_rows(scenario_completed_pass())

    assert [row["event_type"] for row in rows.topic_events] == [
        "CHARACTER_PREFERENCE_DISCLOSED:MUSICAL"
    ]
    assert [row["event_type"] for row in rows.objective_events] == [
        "USER/PROPOSE:MUSICAL",
        "CHARACTER/ACCEPT_WITH_CONDITION:MUSICAL",
    ]
    assert [row["seq"] for row in rows.objective_events] == [0, 1]


# ---------------------------------------------------------------------------
# D4 recent_turn_reasons 창
# ---------------------------------------------------------------------------


def test_recent_turn_reasons_window_is_stored_truncated() -> None:
    snapshot = scenario_no_proposal_fail()
    rows = snapshot_to_rows(snapshot)

    stored = rows.aggregate["recent_turn_reasons"]
    # 엔진의 novelty 창은 5턴이다 — 10턴 run이어도 5개만 남는다.
    assert len(snapshot.state.recent_turn_reasons) == 5
    assert stored == [sorted(reasons) for reasons in snapshot.state.recent_turn_reasons]
    rebuilt = _from_rows(snapshot, rows)
    # 바깥 순서(턴 순)는 보존, 안쪽 frozenset은 정렬 list로 왕복.
    assert rebuilt.state.recent_turn_reasons == snapshot.state.recent_turn_reasons


# ---------------------------------------------------------------------------
# Legacy beat columns remain nullable for database migration compatibility.


def test_dialogue_rows_leave_legacy_beat_columns_null() -> None:
    rows = snapshot_to_rows(scenario_ch2_active_with_selection())

    assert all(row["beat_id"] is None for row in rows.dialogue_turns)
    assert all(row["beat_variant"] is None for row in rows.dialogue_turns)
    assert all(row["beat_candidate_id"] is None for row in rows.dialogue_turns)


def test_nonnull_legacy_beat_columns_are_ignored_when_reading() -> None:
    snapshot = scenario_ch2_active_with_selection()
    rows = snapshot_to_rows(snapshot)
    legacy_rows = replace(
        rows,
        dialogue_turns=tuple(
            {
                **row,
                "beat_id": "SHOW_BEGINS",
                "beat_variant": "WITH_SELECTION",
                "beat_candidate_id": "moonlight-library",
            }
            for row in rows.dialogue_turns
        ),
    )

    assert _from_rows(snapshot, legacy_rows) == snapshot


# 최종 대사·정산 행
# ---------------------------------------------------------------------------


def test_final_dialogue_row_only_exists_after_completion() -> None:
    resolving = snapshot_to_rows(scenario_resolving_pass())
    assert [row["route"] for row in resolving.dialogue_turns] == ["NORMAL"] * 4
    assert resolving.final_proposal == {
        "proposal_turn_no": 5,
        "user_message": "그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        "router_evidence": "뮤지컬 같이 보러 가실래요",
    }

    completed = snapshot_to_rows(scenario_completed_pass())
    final_rows = [row for row in completed.dialogue_turns if row["route"] == "FINAL"]
    assert len(final_rows) == 1
    assert final_rows[0]["turn_no"] == 5
    assert final_rows[0]["character_dialogue"] == "좋아요. 대신 제가 작품은 고를게요."


def test_settlement_row_flattens_query_columns_and_keeps_full_payload() -> None:
    snapshot = scenario_completed_pass()
    rows = snapshot_to_rows(snapshot)
    assert rows.settlement is not None
    assert snapshot.settlement is not None

    assert rows.settlement["outcome"] == "PASS"
    assert rows.settlement["character_act"] == "ACCEPT_WITH_CONDITION"
    assert rows.settlement["failure_reason"] is None
    assert rows.settlement["decision_digest"] == snapshot.settlement.digest
    assert rows.settlement["rules_version"] == "first-meeting-settlement-rules-v2"
    assert rows.settlement["metrics_version"] == "first-meeting-success-metrics-v5"
    # 축이 사라진 뒤 새 정산은 이 열을 비운다. 열 자체는 과거 행이 실제 값을 들고 있어
    # 남아 있고, 재수화는 이 열을 읽지 않는다.
    assert rows.settlement["axes_snapshot"] == {}
    assert rows.settlement["payload"]["metrics"]["settlementCutoffTurn"] == 4


def test_no_proposal_fail_stores_settlement_without_a_proposal() -> None:
    rows = snapshot_to_rows(scenario_no_proposal_fail())

    assert rows.final_proposal is None
    assert rows.settlement is not None
    assert rows.settlement["outcome"] == "FAIL"
    # required_character_act가 None인 정산은 NO_ACT로 평탄화한다(컬럼 NOT NULL).
    assert rows.settlement["character_act"] == "NO_ACT"
    assert rows.settlement["failure_reason"] == "FAIL_NO_USER_PROPOSAL"
    assert rows.settlement["payload"]["completionAction"] == "RETRY_CHAPTER"
    assert rows.run_fields["status"] == "COMPLETED"


def test_completed_run_without_final_dialogue_replays_empty_completion_events() -> None:
    snapshot = scenario_no_proposal_fail()
    rebuilt = _from_rows(snapshot)
    assert snapshot.completion_events == ()
    assert rebuilt.completion_events == ()


def test_settlement_only_completion_round_trips_without_completion_events() -> None:
    """종결 커맨드로만 끝난 COMPLETED run이 저장 표현으로 왕복되는지.

    `completion_events`의 파생 규칙은 "최종 대사가 있는 COMPLETED run이면
    `contract.completion_events`, 아니면 ()"다. 대사 없이 끝난 이 run에 계약의 이벤트를
    실어두면 재수화가 ()를 돌려주므로 왕복이 깨지고 `ChapterSerdeError`가 난다 — 그
    이벤트들이 애초에 *일어나지 않은* 사용자 제안 증거를 서술하기 때문이다.
    """
    snapshot = scenario_settlement_only_completed()

    assert snapshot.completion_events == ()
    rows = assert_roundtrip(snapshot)

    assert rows.final_proposal is None
    assert rows.run_fields["status"] == "COMPLETED"
    assert _from_rows(snapshot, rows).completion_events == ()


# ---------------------------------------------------------------------------
# TurnAssessment payload
# ---------------------------------------------------------------------------


def test_turn_assessment_payload_roundtrip() -> None:
    assessment = TurnAssessment(
        impacts=(
            impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
            ImpactProposal(
                axis=RelationshipAxis.COMFORT,
                direction=Direction.DOWN,
                magnitude=Magnitude.SMALL,
                reason_code="PRESSURE_OR_HOSTILITY",
                evidence="빨리 대답해요",
            ),
        ),
        flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED", "ZZZ_LAST"}),
        blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
        topic_event_candidates=(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.PREFERENCE_DISCLOSED,
                actor=TopicActor.CHARACTER,
                evidence=MUSICAL_EVIDENCE,
            ),
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시",
                candidate_id="glass-city",
            ),
        ),
        meaningful=True,
    )

    payload = turn_assessment_to_payload(assessment)
    assert json.loads(json.dumps(payload)) == payload
    # frozenset은 정렬 list로 나간다.
    assert payload["flagCandidates"] == ["SHARED_INTEREST_DISCOVERED", "ZZZ_LAST"]
    assert turn_assessment_from_payload(payload) == assessment
    assert turn_assessment_to_payload(turn_assessment_from_payload(payload)) == payload


def test_empty_turn_assessment_payload_roundtrip() -> None:
    payload = turn_assessment_to_payload(TurnAssessment())
    assert turn_assessment_from_payload(payload) == TurnAssessment()
    assert payload["impacts"] == []
    assert payload["schemaVersion"] == "turn-assessment-v1"


def test_stored_assessment_rows_include_unprojected_turns() -> None:
    snapshot = scenario_pending_out_of_order()
    rows = snapshot_to_rows(snapshot)

    assert [row["turn_no"] for row in rows.turn_assessments] == [1, 3]
    rebuilt = _from_rows(snapshot, rows)
    assert rebuilt.assessment_submissions == snapshot.assessment_submissions
    assert rebuilt.assessed_through_turn == 1


# ---------------------------------------------------------------------------
# 재수화가 meeting_context에 의존하지 않는지
# ---------------------------------------------------------------------------


def test_rehydration_requires_contract_and_initial_state() -> None:
    """Serde has no chapter-definition fallback. meeting_context is still omitted
    because it is prompt input, not runtime state.
    """

    snapshot = scenario_active_assessed()
    rows = snapshot_to_rows(snapshot)
    with pytest.raises(ChapterSerdeError, match="requires contract and initial_state"):
        snapshot_from_rows(
            run_id="run_serde0001", chapter_key="FIRST_MEETING_CAFE", rows=rows
        )
    rebuilt = _from_rows(snapshot, rows)

    assert rebuilt.contract == snapshot.contract
    assert rebuilt.assets == snapshot.assets
    assert rebuilt.template == snapshot.template
    assert rebuilt.state.stage is snapshot.state.stage


# ---------------------------------------------------------------------------
# 자산 주입 seam (§9.2)
# ---------------------------------------------------------------------------


def test_snapshot_from_rows_uses_injected_assets() -> None:
    """§9.2의 자산 주입 seam — 재수화가 파일 폴백이 아니라 넘겨받은 자산을 쓴다."""

    _, snapshot = start_run("run_injected_assets", "FIRST_DATE_MUSICAL")
    rows = snapshot_to_rows(snapshot)
    injected = replace(
        load_chapter_assets("FIRST_DATE_MUSICAL"),
        chapter_asset_id="fixture-first-date-musical-context-v9",
        relationship_canon=("픽스처 관계 정본 한 줄",),
    )

    rebuilt = _from_rows(snapshot, rows, assets=injected)

    assert rebuilt.assets == injected


def test_snapshot_from_rows_requires_assets() -> None:
    snapshot = scenario_active_assessed()
    rows = snapshot_to_rows(snapshot)
    with pytest.raises(ChapterSerdeError, match="requires assets"):
        snapshot_from_rows(
            run_id=snapshot.run_id,
            chapter_key=snapshot.contract.chapter_key,
            rows=rows,
            contract=snapshot.contract,
            initial_state=RelationshipState(stage=snapshot.contract.entry_stage),
        )


def test_split_serde_does_not_import_the_poc_api_layer() -> None:
    """`adapters/storage`는 `poc_api`를 import하지 않는다(설계 §8.4의 방향 규약).

    챕터 카탈로그가 `poc_api`에 있던 시절의 역방향 결합이었고, 모듈 registry가 domain으로
    옮겨오면서 해소됐다. 다시 생기면 여기서 잡는다 — 서빙 어댑터가 HTTP 계층을 끌어오면
    Phase 2의 콘텐츠 adapter도 같은 방향으로 오염된다.
    """

    tree = ast.parse(Path(chapter_serde_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)

    assert [name for name in sorted(imported) if "poc_api" in name] == []


def test_split_serde_does_not_import_application() -> None:
    tree = ast.parse(Path(chapter_serde_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
    leaked = [
        name
        for name in sorted(imported)
        if name.startswith("relationship_quest_chat.application")
    ]
    assert leaked == []
