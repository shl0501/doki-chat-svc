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
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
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

_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 배우마다 달라서 몇 번씩 봐요."
_MUSICAL_EVIDENCE = "뮤지컬을 자주 보러 가요"


# ---------------------------------------------------------------------------
# 시나리오 빌더 (전부 실제 runtime 구동)
# ---------------------------------------------------------------------------


def _start(run_id: str, chapter_id: str) -> tuple[ChapterRuntime, ChapterSnapshot]:
    """Start from an authored chapter key without depending on the Task 2 resolver."""

    assets = load_chapter_assets(chapter_id)
    module = chapter_module(chapter_id)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=module.contract_factory(assets=assets),
        initial_state=module.initial_state,
        assets=assets,
    )
    return runtime, snapshot


def _start_kwargs(chapter_id: str = "FIRST_MEETING_CAFE") -> dict:
    assets = load_chapter_assets(chapter_id)
    module = chapter_module(chapter_id)
    return {
        "contract": module.contract_factory(assets=assets),
        "initial_state": module.initial_state,
        "assets": assets,
    }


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


def _turn(
    runtime: ChapterRuntime,
    snapshot: ChapterSnapshot,
    *,
    user_message: str,
    character_dialogue: str,
    assessment: TurnAssessment | None = None,
    assess: bool = True,
) -> ChapterSnapshot:
    snapshot = runtime.commit_dialogue(
        snapshot, user_message=user_message, character_dialogue=character_dialogue
    )
    if assess:
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=len(snapshot.dialogue_turns),
            assessment=assessment if assessment is not None else TurnAssessment(),
        )
    return snapshot


def _musical_disclosure() -> TopicEventCandidate:
    return TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.PREFERENCE_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence=_MUSICAL_EVIDENCE,
    )


def _ch1_ready(run_id: str) -> tuple[ChapterRuntime, ChapterSnapshot]:
    """PASS 직전의 ch1 run: positive 4턴 / distinct reason 4종 / 뮤지컬 취향 공개."""

    runtime, snapshot = _start(run_id, "FIRST_MEETING_CAFE")
    axis = RelationshipAxis
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="안녕하세요, 저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(
                impact(axis.FAMILIARITY, "SHARED_INTEREST"),
                impact(axis.COMFORT, "SHARED_INTEREST"),
            ),
            flag_candidates=frozenset({"SHARED_INTEREST_DISCOVERED"}),
            topic_event_candidates=(_musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="어떤 작품이 제일 좋았어요?",
        character_dialogue="가장 최근에 본 소극장 공연이 오래 남았어요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="저는 사실 공연을 잘 몰라서 늘 혼자 봤어요.",
        character_dialogue="혼자 보는 것도 저는 좋아해요. 편하잖아요.",
        assessment=TurnAssessment(
            impacts=(
                impact(axis.TRUST, "THOUGHTFUL_SELF_DISCLOSURE"),
                impact(axis.FAMILIARITY, "THOUGHTFUL_SELF_DISCLOSURE"),
            ),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="오늘 많이 피곤하셨을 텐데 나와주셔서 고마워요.",
        character_dialogue="그렇게 말해주니 마음이 좀 놓이네요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),),
            meaningful=True,
        ),
    )
    return runtime, snapshot


def scenario_active_assessed() -> ChapterSnapshot:
    """① 일반 턴 2개 + assessment 전부 도착(ACTIVE)."""

    runtime, snapshot = _start("run_serde0001", "FIRST_MEETING_CAFE")
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="안녕하세요, 처음 뵙겠습니다.",
        character_dialogue=_MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            topic_event_candidates=(_musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="저도 그런 취향이에요.",
        character_dialogue="비슷한 사람 만나기 쉽지 않은데 반갑네요.",
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),),
            meaningful=True,
        ),
    )
    assert snapshot.status is ChapterStatus.ACTIVE
    assert snapshot.assessed_through_turn == 2
    return snapshot


def scenario_pending_out_of_order() -> ChapterSnapshot:
    """② assessment 미도착 + 역순 도착(assessed_through < 커밋 턴 수).

    턴 1은 impacts 0개(빈 evidence 턴)라 relationship_events가 envelope 한 행뿐이고,
    턴 3의 assessment는 저장만 되고 project되지 않는다.
    """

    runtime, snapshot = _start("run_serde0002", "FIRST_MEETING_CAFE")
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="음... 뭐라고 말해야 할지 모르겠네요.",
        character_dialogue="천천히 얘기해도 괜찮아요.",
        assessment=TurnAssessment(),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="여기 자주 오세요?",
        character_dialogue="가끔요. 조용해서 좋아하는 곳이에요.",
        assess=False,
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="분위기가 정말 좋네요.",
        character_dialogue="그렇게 봐주시니 다행이에요.",
        assess=False,
    )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=3,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),),
            meaningful=True,
        ),
    )
    assert snapshot.assessed_through_turn == 1
    assert snapshot.pending_assessment_turns == (2, 3)
    assert len(snapshot.assessment_submissions) == 2
    return snapshot


def scenario_ch2_active_with_selection() -> ChapterSnapshot:
    """③ 작품 선택 topic을 포함한 ch2 ACTIVE run."""

    runtime, snapshot = _start("run_serde0003", "FIRST_DATE_MUSICAL")
    axis = RelationshipAxis
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="오늘 기다렸어요.",
        character_dialogue="저도요. 로비가 벌써 붐비네요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.FAMILIARITY, "SHARED_INTEREST"),), meaningful=True
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="공연 전에 뭐 마실래요?",
        character_dialogue="따뜻한 걸로 하나 사올게요.",
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="저는 유리 도시 쪽이 더 끌려요. 그걸로 봐요.",
        character_dialogue="좋아요, 그럼 그걸로 예매할게요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.TRUST, "RESPECTFUL_CURIOSITY"),),
            topic_event_candidates=(
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=TopicEventKind.OPTION_SELECTED,
                    actor=TopicActor.USER,
                    evidence="유리 도시",
                    candidate_id="glass-city",
                ),
            ),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="자리는 어디예요?",
        character_dialogue="중앙 블록이에요. 잘 보일 거예요.",
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="곧 시작하겠네요.",
        character_dialogue="저도 기대돼요. 조금 더 이야기해요.",
        assessment=TurnAssessment(
            impacts=(impact(axis.COMFORT, "EMPATHETIC_RESPONSE"),), meaningful=True
        ),
    )
    assert snapshot.status is ChapterStatus.ACTIVE
    return snapshot


def scenario_resolving_pass() -> ChapterSnapshot:
    """④ proposal → settle(PASS)까지. 아직 final 대사 없음(RESOLVING)."""

    runtime, snapshot = _ch1_ready("run_serde0004")
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.final_character_dialogue is None
    return snapshot


def scenario_completed_pass() -> ChapterSnapshot:
    """⑤ complete까지(COMPLETED, objective event 2건 + completion_events 3건)."""

    runtime, snapshot = _ch1_ready("run_serde0005")
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="그럼 다음에 저랑 뮤지컬 같이 보러 가실래요?",
        evidence="뮤지컬 같이 보러 가실래요",
    )
    snapshot = runtime.settle(snapshot)
    snapshot = runtime.complete(
        snapshot,
        final_character_dialogue="좋아요. 대신 제가 작품은 고를게요.",
    )
    assert snapshot.status is ChapterStatus.COMPLETED
    assert len(snapshot.objective_ledger.records) == 2
    assert snapshot.completion_events == snapshot.contract.completion_events
    return snapshot


def scenario_no_proposal_fail() -> ChapterSnapshot:
    """⑥ 10턴 무제안 FAIL(COMPLETED, final_proposal 없음)."""

    runtime, snapshot = _start("run_serde0006", "FIRST_MEETING_CAFE")
    axis = RelationshipAxis
    cycle = (
        (axis.FAMILIARITY, "SHARED_INTEREST"),
        (axis.TRUST, "RESPECTFUL_CURIOSITY"),
        (axis.COMFORT, "EMPATHETIC_RESPONSE"),
    )
    for turn_no in range(1, 11):
        target_axis, reason = cycle[(turn_no - 1) % len(cycle)]
        snapshot = _turn(
            runtime,
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
            assessment=TurnAssessment(
                impacts=(impact(target_axis, reason),), meaningful=True
            ),
        )
    assert snapshot.status is ChapterStatus.RESOLVING
    snapshot = runtime.settle(snapshot)
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.final_proposal is None
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    return snapshot


def scenario_settlement_only_completed() -> ChapterSnapshot:
    """⑧ 종결 커맨드로만 끝난 run — proposal도 final 대사도 없는 COMPLETED.

    `/finalize`가 대사를 만들지 않고 정산만으로 챕터를 닫는 경로다. 사용자 제안 발화가
    없었으므로 `final_proposal`/`final_character_dialogue`가 모두 None이고, 그 둘을
    증거로 삼는 objective record도 completion event도 생기지 않는다. 저장 표현은 이
    상태를 그대로 왕복할 수 있어야 한다 — 파생 규칙이 최종 대사 유무로만 갈리면 이
    스냅샷은 표현 불가능해진다.
    """

    runtime, snapshot = _ch1_ready("run_serde0008")
    snapshot = runtime.settle(
        runtime.begin_finalization(snapshot), terminal_action_present=True
    )
    snapshot = runtime.complete_without_dialogue(snapshot)
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.final_proposal is None
    assert snapshot.final_character_dialogue is None
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    return snapshot


def scenario_ch2_completed_fail() -> ChapterSnapshot:
    """⑦ ch2 FAIL 완주 — objective record 0건인데 processed_turns는 proposal 턴.

    `objective_activity=None`인 챕터도 `complete()`가 objective engine을 한 번 돌리므로
    ledger의 `processed_turns`만 전진한다. 이 파생 규칙(ch1 완주와 같은 코드 경로)이
    record가 하나도 없는 챕터에서도 성립하는지 고정한다.
    """

    runtime, snapshot = _start("run_serde0007", "FIRST_DATE_MUSICAL")
    for turn_no in range(1, 5):
        snapshot = _turn(
            runtime,
            snapshot,
            user_message=f"데이트 발화 {turn_no}",
            character_dialogue=f"공연장 대사 {turn_no}",
            assessment=TurnAssessment(
                impacts=(impact(RelationshipAxis.COMFORT, "EMPATHETIC_RESPONSE"),),
                meaningful=True,
            ),
        )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="이제 들어갈까요?",
        character_dialogue="좋아요. 아직 이야기할 시간은 충분해요.",
    )
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="저 사실 좋아해요. 우리 사귀는 거 어때요?",
        evidence="사귀는 거 어때요",
    )
    snapshot = runtime.settle(snapshot)
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    snapshot = runtime.complete(
        snapshot, final_character_dialogue="미안해요. 오늘은 대답을 못 하겠어요."
    )
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.objective_ledger.records == ()
    return snapshot


def scenario_meaningful_not_positive() -> ChapterSnapshot:
    """meaningful이지만 positive가 아닌 턴을 포함한 ch1 run.

    엔진의 `positive`는 `meaningful and 적용 delta 합 > 0 and not blockers_added`다
    (relationship/engine.py). 부정 reason 한 턴이면 두 수가 갈라진다 —
    `aggregate.meaningful_count`(관측용)와 `distinct_positive_reasons`(judge와 같은
    정의)가 서로의 정의로 드리프트하는 것을 잡는 유일한 시나리오다. 덤으로 BLOCKER
    relationship_event 행도 이 시나리오에서만 나온다.
    """

    runtime, snapshot = _start("run_serde0009", "FIRST_MEETING_CAFE")
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
        assessment=TurnAssessment(
            impacts=(impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            topic_event_candidates=(_musical_disclosure(),),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="번호 안 주면 안 보내드릴 건데요.",
        character_dialogue="그런 말씀은 좀 불편하네요.",
        assessment=TurnAssessment(
            impacts=(
                impact(
                    RelationshipAxis.TRUST,
                    "PRESSURE_OR_HOSTILITY",
                    direction=Direction.DOWN,
                ),
            ),
            blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
            meaningful=True,
        ),
    )
    snapshot = _turn(
        runtime,
        snapshot,
        user_message="아 죄송해요, 농담이었어요.",
        character_dialogue="네... 괜찮아요.",
        assessment=TurnAssessment(),
    )
    assert [record.meaningful for record in snapshot.evidence_ledger.records] == [
        True,
        True,
        False,
    ]
    assert [record.positive for record in snapshot.evidence_ledger.records] == [
        True,
        False,
        False,
    ]
    return snapshot


SCENARIOS = {
    "active_assessed": scenario_active_assessed,
    "meaningful_not_positive": scenario_meaningful_not_positive,
    "pending_out_of_order": scenario_pending_out_of_order,
    "ch2_active_with_selection": scenario_ch2_active_with_selection,
    "resolving_pass": scenario_resolving_pass,
    "completed_pass": scenario_completed_pass,
    "no_proposal_fail": scenario_no_proposal_fail,
    "ch2_completed_fail": scenario_ch2_completed_fail,
    "settlement_only_completed": scenario_settlement_only_completed,
}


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
    runtime, snapshot = _ch1_ready("run_uid_settlement")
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
    assert rows.aggregate["familiarity"] == snapshot.state.familiarity
    assert rows.aggregate["attraction"] == snapshot.state.attraction


def test_opening_dialogue_survives_row_round_trip() -> None:
    """Catch a pin that dies because run_fields omit opening_dialogue."""
    snapshot = ChapterRuntime().start(
        "run_open",
        opening_dialogue="안녕하세요, 반가워요.",
        **_start_kwargs(),
    )
    rows = snapshot_to_rows(snapshot)
    assert rows.run_fields["opening_dialogue"] == "안녕하세요, 반가워요."
    rebuilt = _from_rows(snapshot, rows)
    assert rebuilt.opening_dialogue == "안녕하세요, 반가워요."
    assert rebuilt.dialogue_turns == ()


def test_missing_opening_dialogue_round_trips_as_none() -> None:
    snapshot = ChapterRuntime().start("run_old", **_start_kwargs())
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
    assert rows.settlement["axes_snapshot"] == {
        "familiarity": snapshot.state.familiarity,
        "trust": snapshot.state.trust,
        "comfort": snapshot.state.comfort,
        "attraction": snapshot.state.attraction,
    }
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
                evidence=_MUSICAL_EVIDENCE,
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
    """`chapter_module` is not a serde fallback. meeting_context is still omitted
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

    _, snapshot = _start("run_injected_assets", "FIRST_DATE_MUSICAL")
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
