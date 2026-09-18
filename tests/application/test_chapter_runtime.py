from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.settlement import SettlementNotReady
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
)
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    Stage,
)
from relationship_quest_chat.domain.topic.models import (
    MUSICAL_PREFERENCE_DISCLOSED,
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from tests.support.affinity import PASSING_REASON_CYCLE, PASSING_TURNS
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    chapter_content,
    chapter_contract,
)

_HAN_CH1 = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")


def _start(runtime: ChapterRuntime, run_id: str, **kwargs):
    kwargs.setdefault("contract", _HAN_CH1.contract)
    kwargs.setdefault("assets", _HAN_CH1.assets)
    return runtime.start(run_id, **kwargs)


def _positive_assessment(
    turn_no: int, *, disclose_musical: bool = False, reason_cycle: bool = False
) -> TurnAssessment:
    """`reason_cycle`은 `affinity` 게이트를 든 계약을 위한 것이다(SDD 09 §5).

    두 코드를 번갈아 쓰면 novelty가 깎여 공략도가 목표에 닿지 않으므로, 그 경우에는
    다섯 카테고리를 한 번씩 도는 공용 주기를 쓴다. `affinity`가 없는 아카이브 계약은
    레거시 4/2 판정을 그대로 쓰므로 기존 두 코드 교대를 유지한다.
    """
    if reason_cycle:
        reason, axis = PASSING_REASON_CYCLE[(turn_no - 1) % PASSING_TURNS]
    elif turn_no % 2:
        reason = "RESPECTFUL_CURIOSITY"
        axis = RelationshipAxis.FAMILIARITY
    else:
        reason = "THOUGHTFUL_SELF_DISCLOSURE"
        axis = RelationshipAxis.TRUST
    topic_events = (
        (
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.PREFERENCE_DISCLOSED,
                actor=TopicActor.CHARACTER,
                evidence="뮤지컬을 자주 보러 가요",
            ),
        )
        if disclose_musical
        else ()
    )
    return TurnAssessment(
        impacts=(
            ImpactProposal(
                axis=axis,
                direction=Direction.UP,
                magnitude=Magnitude.SMALL,
                reason_code=reason,
                evidence=f"positive turn {turn_no}",
            ),
        ),
        topic_event_candidates=topic_events,
        # Deliberately False: settlement's positive_meaningful_turns must be derived
        # by the engine from applied evidence, not from the assessor's raw flag.
        meaningful=False,
    )


def _ready_snapshot(*, disclose_musical: bool = True):
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-ready")
    for turn_no in range(1, 5):
        dialogue = (
            "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있어요."
            if turn_no == 1
            else f"캐릭터 대사 {turn_no}"
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=dialogue,
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(
                turn_no,
                disclose_musical=disclose_musical and turn_no == 1,
            ),
        )
    return runtime, snapshot


def _ch2_snapshot():
    """Ch2 (`FIRST_DATE_MUSICAL`) run, not yet advanced past turn 0.

    Uses an explicit ch2-matching entry stage. Later chapters may never silently fall
    back to the legacy ch1 STRANGER state, even in a beat-focused unit fixture.
    """
    runtime = ChapterRuntime()
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    snapshot = runtime.start(
        "split-ch2-beat",
        contract=contract,
        assets=assets,
        initial_state=RelationshipState(stage=contract.entry_stage),
    )
    return runtime, snapshot


def test_dialogue_commit_does_not_wait_for_assessment() -> None:
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-pending")

    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="첫 사용자 발화",
        character_dialogue="첫 캐릭터 대사",
    )
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="두 번째 사용자 발화",
        character_dialogue="두 번째 캐릭터 대사",
    )

    assert len(snapshot.dialogue_turns) == 2
    assert snapshot.assessed_through_turn == 0
    assert snapshot.state.version == 0
    assert snapshot.pending_assessment_turns == (1, 2)


def test_out_of_order_assessments_are_projected_only_when_contiguous() -> None:
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-out-of-order")
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="첫 사용자 발화",
        character_dialogue="첫 캐릭터 대사",
    )
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="두 번째 사용자 발화",
        character_dialogue="두 번째 캐릭터 대사",
    )

    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=2,
        assessment=_positive_assessment(2),
    )

    assert snapshot.assessed_through_turn == 0
    assert snapshot.state.version == 0

    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=1,
        assessment=_positive_assessment(1),
    )

    assert snapshot.assessed_through_turn == 2
    assert snapshot.state.version == 2
    assert len(snapshot.evidence_ledger.records) == 2

    duplicate = runtime.submit_assessment(
        snapshot,
        turn_no=1,
        assessment=_positive_assessment(1),
    )
    assert duplicate == snapshot


def test_final_proposal_freezes_input_and_waits_for_pending_assessment() -> None:
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-barrier")
    for turn_no in range(1, 3):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 {turn_no}",
            character_dialogue=f"캐릭터 {turn_no}",
        )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=1,
        assessment=_positive_assessment(1),
    )

    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="다음에는 저랑 같이 뮤지컬 보러 가실래요?",
        evidence="같이 뮤지컬 보러 가실래요?",
    )

    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement_cutoff_turn == 2
    with pytest.raises(ChapterRuntimeViolation, match="RESOLVING"):
        runtime.commit_dialogue(
            snapshot,
            user_message="추가 발화",
            character_dialogue="추가 대사",
        )
    with pytest.raises(SettlementNotReady):
        runtime.settle(snapshot)

    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=2,
        assessment=_positive_assessment(2),
    )
    settled = runtime.settle(snapshot)

    assert settled.settlement is not None
    assert settled.settlement.outcome is ChapterOutcome.FAIL


def test_ready_grounded_user_proposal_passes_and_records_confirmation() -> None:
    # _positive_assessment sets meaningful=False on every contributing turn: PASS
    # settlement here must come from engine-derived evidence, not the assessor flag.
    runtime, snapshot = _ready_snapshot()

    assert MUSICAL_PREFERENCE_DISCLOSED in snapshot.topic_ledger.topic_keys
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="아까 뮤지컬 좋아한다고 하셨는데 다음에 같이 보러 가실래요?",
        evidence="다음에 같이 보러 가실래요?",
    )
    next_chapter_uid = UUID("21111111-1111-4111-8111-333333333333")
    snapshot = runtime.settle(snapshot, next_chapter_uid=next_chapter_uid)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.settlement.required_character_act is ObjectiveAct.ACCEPT_WITH_CONDITION
    assert snapshot.settlement.metrics.positive_meaningful_turns == 4

    snapshot = runtime.complete(
        snapshot,
        final_character_dialogue="좋아요. 어떤 작품을 볼지는 같이 골라봐요.",
    )

    assert snapshot.status is ChapterStatus.COMPLETED
    assert NEXT_DATE_CONFIRMED_MUSICAL in snapshot.objective_ledger.objective_keys
    assert [record.actor.value for record in snapshot.objective_ledger.records] == [
        "USER",
        "CHARACTER",
    ]
    assert [record.act.value for record in snapshot.objective_ledger.records] == [
        "PROPOSE",
        "ACCEPT_WITH_CONDITION",
    ]
    assert snapshot.state.version == 4


def test_missing_character_preference_disclosure_fails_even_when_relationship_ready() -> None:
    runtime, snapshot = _ready_snapshot(disclose_musical=False)
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="다음에 같이 뮤지컬 보러 가실래요?",
        evidence="같이 뮤지컬 보러 가실래요?",
    )
    snapshot = runtime.settle(snapshot)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    assert snapshot.settlement.required_character_act is ObjectiveAct.DECLINE
    assert "FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED" in snapshot.settlement.reason_codes


def test_terminal_blocker_overrides_ready_relationship() -> None:
    runtime, snapshot = _ready_snapshot()
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="싫어도 따라오라고 강요한다.",
        character_dialogue="그런 식으로 말씀하시면 불편해요.",
    )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=5,
        assessment=TurnAssessment(
            impacts=(
                ImpactProposal(
                    axis=RelationshipAxis.TRUST,
                    direction=Direction.DOWN,
                    magnitude=Magnitude.MEDIUM,
                    reason_code="PRESSURE_OR_HOSTILITY",
                    evidence="선택권을 무시하고 강요했다.",
                ),
            ),
            blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
            meaningful=True,
        ),
    )
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="그래도 다음에 같이 뮤지컬 보러 가요.",
        evidence="같이 뮤지컬 보러 가요",
    )
    snapshot = runtime.settle(snapshot)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    assert snapshot.settlement.required_character_act is ObjectiveAct.DECLINE
    assert "FAIL_TERMINAL_BLOCKER" in snapshot.settlement.reason_codes


def _exhausted_snapshot(*, disclose_musical: bool):
    """Ten ordinary turns, every one assessed. No proposal, no finalize yet."""

    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-turn-limit")
    for turn_no in range(1, 11):
        dialogue = (
            "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있어요."
            if disclose_musical and turn_no == 1
            else f"일반 응답 {turn_no}"
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"일반 대화 {turn_no}",
            character_dialogue=dialogue,
        )
    for turn_no in range(1, 11):
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(
                turn_no,
                disclose_musical=disclose_musical and turn_no == 1,
            ),
        )
    return runtime, snapshot


def test_turn_limit_closes_input_without_settling_and_waits_for_the_command() -> None:
    """Exhausting the budget only closes input; it never judges the chapter.

    Before this change the runtime treated an exhausted budget as its own terminal
    action and settled it straight to a `FAIL_NO_USER_PROPOSAL` COMPLETED. Settlement
    is now owned by an explicit terminal command, so a fully assessed exhausted run
    must sit at RESOLVING with no settlement until that command arrives.
    """
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-turn-limit")
    for turn_no in range(1, 11):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"일반 대화 {turn_no}",
            character_dialogue=f"일반 응답 {turn_no}",
        )

    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    assert snapshot.settlement_cutoff_turn == 10
    # The assessment barrier still holds: settlement cannot run ahead of assessment.
    with pytest.raises(SettlementNotReady):
        runtime.settle(snapshot, terminal_action_present=True)

    for turn_no in range(1, 11):
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(turn_no),
        )

    assert snapshot.assessed_through_turn == 10
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement is None


def test_terminal_command_on_an_exhausted_run_passes_from_the_existing_ledgers() -> None:
    """The command supplies no evidence of its own — the outcome is whatever the ten
    assessed ordinary turns already earned. Here they cleared ch1's readiness and
    disclosed the musical preference, so the same ledgers that would have been forced
    to `FAIL_NO_USER_PROPOSAL` now yield a genuine PASS."""
    runtime, snapshot = _exhausted_snapshot(disclose_musical=True)

    settled = runtime.settle(
        runtime.begin_finalization(snapshot), terminal_action_present=True
    )

    assert settled.settlement is not None
    assert settled.settlement.outcome is ChapterOutcome.PASS
    # Ten turns were assessed, but novelty decay zeroes the delta of a reason code
    # already seen in the recent window, so only 4 of them count as positive — exactly
    # ch1's `min_positive_meaningful`. The PASS is earned at the threshold, not by
    # crediting every turn.
    assert settled.settlement.metrics.positive_meaningful_turns == 4
    assert (
        settled.settlement.metrics.positive_meaningful_turns
        >= _HAN_CH1.contract.gate_table.min_positive_meaningful
    )
    assert settled.status is ChapterStatus.RESOLVING

    completed = runtime.complete_without_dialogue(settled)

    assert completed.status is ChapterStatus.COMPLETED
    assert completed.final_proposal is None
    assert completed.final_character_dialogue is None
    # No terminal dialogue means no honest objective evidence to record.
    assert NEXT_DATE_CONFIRMED_MUSICAL not in completed.objective_ledger.objective_keys
    # ch1's contract events describe a user proposal and the character's reply to it
    # (`USER/PROPOSE:MUSICAL`, ...). Neither happened here, so both ledgers of "what
    # fired" stay empty rather than claiming evidence this path never produced.
    assert completed.objective_ledger.records == ()
    assert completed.completion_events == ()


def test_terminal_command_on_an_exhausted_run_fails_when_the_ledgers_fall_short() -> None:
    """Same command, unmet ch1 prerequisite: the failure is the chapter's own gate
    (`FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED`), not a structural missing-proposal code."""
    runtime, snapshot = _exhausted_snapshot(disclose_musical=False)

    settled = runtime.settle(
        runtime.begin_finalization(snapshot), terminal_action_present=True
    )

    assert settled.settlement is not None
    assert settled.settlement.outcome is ChapterOutcome.FAIL
    assert "FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED" in settled.settlement.reason_codes
    assert "FAIL_NO_USER_PROPOSAL" not in settled.settlement.reason_codes

    completed = runtime.complete_without_dialogue(settled)

    assert completed.status is ChapterStatus.COMPLETED
    assert completed.final_character_dialogue is None
    assert completed.objective_ledger.records == ()
    assert completed.completion_events == ()


def test_terminal_command_settles_and_completes_without_dialogue() -> None:
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "settlement-only-finalize")
    for turn_no in range(1, 5):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 응답 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(turn_no),
        )

    resolving = runtime.begin_finalization(snapshot)
    settled = runtime.settle(resolving, terminal_action_present=True)
    completed = runtime.complete_without_dialogue(settled)

    assert resolving.status is ChapterStatus.RESOLVING
    assert resolving.settlement_cutoff_turn == 4
    assert resolving.final_proposal is None
    assert settled.settlement is not None
    assert settled.settlement.metrics.proposal_present is True
    assert completed.status is ChapterStatus.COMPLETED
    assert completed.final_character_dialogue is None
    assert completed.objective_ledger.records == ()
    assert completed.completion_events == ()


def test_ch2_ready_proposal_settles_pass_and_completes_via_contract_not_ch1_judge() -> None:
    """Binding fix (C2 review, addressed here): `ChapterRuntime.settle()` used to
    always delegate to `FinalSettlementJudge`, a compatibility wrapper hard-bound to
    ch1 at class-definition time — so settling a ch2 (`FIRST_DATE_MUSICAL`) snapshot
    would silently apply ch1's gate table (wrong prerequisite, wrong pass_act, wrong
    phase gate) instead of `snapshot.contract`'s own.
    `complete()` also hardcoded `ObjectiveActivity.MUSICAL` and the MUSICAL-specific
    `NEXT_DATE_CONFIRMED_MUSICAL` ledger key, which ch2's mutual-interest confirmation
    (no activity being proposed) cannot honestly produce.

    This proves both are now contract-driven: settling a ch2 snapshot past the phase
    gate (turn 6 proposal, after `max_proposal_turn=5`) with readiness evidence and an
    AFFECTION_DISCLOSED topic record yields ch2's own pass_codes, ACCEPT act, and
    FLIRTING/SOME_DATE_YAJANG transition (all sourced from `contract`, not ch1's
    literals) — and `complete()` succeeds without needing a MUSICAL objective (since
    ch2's `objective_activity is None`), recording the contract's `completion_events`
    on the completed snapshot."""
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "split-ch2-settle",
        contract=contract,
        assets=assets,
        initial_state=RelationshipState(stage=contract.entry_stage),
    )

    for turn_no in range(1, 6):
        character_dialogue = "너랑 있으면 편안해" if turn_no == 1 else f"캐릭터 대사 {turn_no}"
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=character_dialogue,
        )
        assessment = _positive_assessment(turn_no)
        if turn_no == 1:
            assessment = replace(
                assessment,
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.AFFECTION_DISCLOSED,
                        actor=TopicActor.CHARACTER,
                        evidence="너랑 있으면 편안해",
                    ),
                ),
            )
        snapshot = runtime.submit_assessment(snapshot, turn_no=turn_no, assessment=assessment)

    assert snapshot.assessed_through_turn == 5

    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message=(
            "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨한테 계속 마음이 가요. 우리 이제 더 자주 봐요."
        ),
        evidence="서윤 씨한테 계속 마음이 가요",
    )
    next_chapter_uid = UUID("21111111-1111-4111-8111-333333333333")
    snapshot = runtime.settle(snapshot, next_chapter_uid=next_chapter_uid)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.settlement.reason_codes == contract.gate_table.pass_codes
    assert snapshot.settlement.required_character_act is ObjectiveAct.ACCEPT
    assert snapshot.settlement.target_stage is Stage.FLIRTING
    assert snapshot.settlement.next_chapter_uid == next_chapter_uid

    snapshot = runtime.complete(
        snapshot,
        final_character_dialogue="저도 좋아요. 우리 앞으로도 자주 만나요.",
    )

    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.completion_events == contract.completion_events
    # ch2 has no activity-scoped objective (`objective_activity is None`): the MUSICAL
    # objective ledger must stay untouched by completion, unlike ch1's PASS path.
    assert snapshot.objective_ledger.records == ()


def test_turn_limit_reads_contract_not_legacy_template() -> None:
    """ch1/ch2 both happen to declare 10 turns on `ChapterContract` *and* on the legacy
    `CoreChapterTemplate`, so which one the runtime actually consults was invisible
    (SDD 07 §13 item 4). Pinning a contract whose `turn_limit` differs from the legacy
    template's default (10) makes the single source observable: the contract must win."""
    contract = replace(
        chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"), turn_limit=3
    )
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-contract-turn-limit", contract=contract)

    for turn_no in (1, 2, 3):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 응답 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=TurnAssessment()
        )

    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.settlement_cutoff_turn == 3
    with pytest.raises(ChapterRuntimeViolation):
        runtime.commit_dialogue(
            snapshot, user_message="4턴", character_dialogue="응답 4"
        )


def test_final_proposal_turn_limit_reads_contract_not_legacy_template() -> None:
    """The same single-source rule on `begin_final_proposal`: with a 2-turn contract, a
    proposal arriving as turn 3 exceeds the chapter's budget even though the legacy
    template would still allow it."""
    contract = replace(
        chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"), turn_limit=2
    )
    runtime = ChapterRuntime()
    snapshot = _start(runtime, "split-contract-proposal-limit", contract=contract)
    snapshot = runtime.commit_dialogue(
        snapshot, user_message="사용자 발화 1", character_dialogue="캐릭터 응답 1"
    )

    # Turn 2 is still inside the budget: a proposal there is accepted.
    accepted = runtime.begin_final_proposal(
        snapshot,
        user_message="같이 뮤지컬 보러 갈래요?",
        evidence="같이 뮤지컬 보러 갈래요?",
    )
    assert accepted.final_proposal is not None
    assert accepted.final_proposal.turn_no == 2

    snapshot = runtime.commit_dialogue(
        snapshot, user_message="사용자 발화 2", character_dialogue="캐릭터 응답 2"
    )
    # Committing turn 2 exhausted the budget, so the chapter is already RESOLVING and no
    # turn-3 proposal is possible at all.
    with pytest.raises(ChapterRuntimeViolation):
        runtime.begin_final_proposal(
            snapshot,
            user_message="같이 뮤지컬 보러 갈래요?",
            evidence="같이 뮤지컬 보러 갈래요?",
        )


def test_start_raises_when_explicit_initial_state_stage_mismatches_contract_entry_stage() -> None:
    """C4 fix round carried test (progress.md C4 → C5 handoff): `start()`'s
    contract-driven entry-stage check (`split_runtime.py`, fix commit `d74da37`) only
    runs when a caller explicitly supplies `initial_state` — every prior test exercises
    either the omitted-`initial_state` default path (no validation at all) or a
    matching explicit state (`_ch2_snapshot` never overrides `initial_state`, and the
    replay's own positive proof lives in `tests/test_first_date_replay.py`). This is the
    first direct proof of the raise path itself: an explicit `initial_state` whose stage
    does not match `contract.entry_stage` must reject the run before any snapshot is
    produced."""
    runtime = ChapterRuntime()
    # entry_stage=Stage.ACQUAINTANCE
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    mismatched_state = RelationshipState()  # defaults to Stage.STRANGER

    with pytest.raises(ChapterRuntimeViolation, match="entry stage"):
        runtime.start(
            "split-entry-stage-mismatch",
            contract=contract,
            assets=assets,
            initial_state=mismatched_state,
        )


def test_start_keeps_legacy_ch1_stranger_default_when_initial_state_is_omitted() -> None:
    snapshot = _start(
        ChapterRuntime(),
        "split-ch1-default",
        contract=chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE"),
    )

    assert snapshot.state == RelationshipState()
    assert snapshot.state.stage is Stage.STRANGER


@pytest.mark.parametrize(
    "contract",
    [
        chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"),
        chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "SOME_DATE_YAJANG"),
    ],
)
def test_start_requires_explicit_initial_state_after_first_chapter(
    contract: ChapterContract,
) -> None:
    with pytest.raises(ChapterRuntimeViolation, match="initial_state"):
        ChapterRuntime().start(
            f"split-missing-state-{contract.chapter_key}",
            contract=contract,
            assets=load_chapter_assets(contract.chapter_key),
        )


# ---------------------------------------------------------------------------
# 증거 전용 챕터의 런타임 통합 경로. 위의 계약 단위 판정과 달리, 원장을 손으로
# 만들지 않고 실제 대화 커밋과 평가 제출을 거쳐 쌓인 원장으로 정산한다.
# ---------------------------------------------------------------------------


def _evidence_only_run(turns: int, *, propose_activity: bool):
    """활성 ch1을 실제 런타임으로 주어진 턴 수만큼 진행한 뒤 정산한다.

    propose_activity가 참이면 매 턴 활동 선호 공개 topic event 후보를 함께 올린다.
    이 챕터에는 선행조건도 objective activity도 없으므로, 후보가 원장에 쌓이든
    말든 정산 결과는 달라지면 안 된다.
    """

    runtime = ChapterRuntime()
    contract = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).contract
    snapshot = runtime.start(
        f"evidence-only-{turns}-{propose_activity}",
        contract=contract,
        assets=chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID).assets,
        initial_state=RelationshipState(stage=contract.entry_stage),
    )
    for turn_no in range(1, turns + 1):
        dialogue = (
            "저는 공연 보러 다니는 걸 좋아해요."
            if propose_activity
            else f"캐릭터 대사 {turn_no}"
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=dialogue,
        )
        assessment = _positive_assessment(turn_no, reason_cycle=True)
        if propose_activity:
            assessment = replace(
                assessment,
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.PREFERENCE_DISCLOSED,
                        actor=TopicActor.CHARACTER,
                        evidence="공연 보러 다니는 걸 좋아해요",
                    ),
                ),
            )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )
    snapshot = runtime.begin_final_proposal(
        snapshot,
        user_message="다음에 또 뵙고 싶어요. 시간 괜찮으실 때 연락드려도 될까요?",
        evidence="연락드려도 될까요?",
    )
    return runtime, runtime.settle(snapshot)


def test_evidence_only_chapter_passes_without_any_topic_event() -> None:
    """활동 제안도 topic event도 없이, 공략도 점수만으로 PASS한다.

    topic 원장이 실제로 비어 있음을 함께 고정한다. 선행조건이 None이라 공허하게
    충족되는 것이지, 어딘가에서 topic event가 만들어져 게이트를 연 것이 아니다.
    """

    _, snapshot = _evidence_only_run(PASSING_TURNS, propose_activity=False)

    assert snapshot.topic_ledger.records == ()
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.settlement.metrics.prerequisite_disclosed is True
    assert snapshot.settlement.metrics.positive_meaningful_turns == PASSING_TURNS
    assert snapshot.settlement.metrics.affinity_score >= snapshot.settlement.metrics.affinity_target
    assert snapshot.settlement.reason_codes == (
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    assert snapshot.settlement.target_stage is Stage.ACQUAINTANCE


def test_evidence_only_chapter_fails_one_positive_turn_below_threshold() -> None:
    """같은 경로에서 긍정이 3건이면 readiness에서 막힌다. 임계치가 실제로 살아 있다."""

    _, snapshot = _evidence_only_run(3, propose_activity=False)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.FAIL
    assert snapshot.settlement.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert snapshot.settlement.required_character_act is ObjectiveAct.DEFER
    assert snapshot.settlement.metrics.positive_meaningful_turns == 3
    assert snapshot.settlement.target_stage is None


def test_evidence_only_chapter_activity_disclosure_does_not_change_either_outcome() -> None:
    """활동 선호 공개가 원장에 실제로 쌓여도 PASS와 FAIL은 증거 임계치만 따라간다."""

    _, failing = _evidence_only_run(3, propose_activity=True)
    _, passing = _evidence_only_run(PASSING_TURNS, propose_activity=True)

    # 후보가 실제로 기록되었는지 먼저 확인한다. 기록되지 않았다면 이 테스트는
    # 아무것도 증명하지 못한다.
    assert MUSICAL_PREFERENCE_DISCLOSED in failing.topic_ledger.topic_keys
    assert MUSICAL_PREFERENCE_DISCLOSED in passing.topic_ledger.topic_keys

    assert failing.settlement is not None
    assert failing.settlement.outcome is ChapterOutcome.FAIL
    assert failing.settlement.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert passing.settlement is not None
    assert passing.settlement.outcome is ChapterOutcome.PASS
    assert passing.settlement.reason_codes == (
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    # 활동 후보 유무로 갈리지 않는다는 것이 요점이므로, 후보 없는 같은 턴 수의
    # 판정과 결과가 일치해야 한다.
    _, failing_without = _evidence_only_run(3, propose_activity=False)
    _, passing_without = _evidence_only_run(PASSING_TURNS, propose_activity=False)
    assert failing_without.settlement is not None
    assert passing_without.settlement is not None
    assert failing.settlement.outcome is failing_without.settlement.outcome
    assert failing.settlement.reason_codes == failing_without.settlement.reason_codes
    assert passing.settlement.outcome is passing_without.settlement.outcome
    assert passing.settlement.reason_codes == passing_without.settlement.reason_codes
