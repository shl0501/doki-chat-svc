from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.split_runtime import (
    BEAT_VARIANT_DEFAULT_PICK,
    BEAT_VARIANT_WITH_SELECTION,
    SplitChapterRuntime,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.settlement import SettlementNotReady
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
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
from relationship_quest_chat.domain.split_contracts import (
    BeatDialogueGuard,
    SplitOutputValidationError,
)
from relationship_quest_chat.domain.topic.models import (
    MUSICAL_PREFERENCE_DISCLOSED,
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventRecord,
)
from tests.content_contracts import chapter_content, chapter_contract

_HAN_CH1 = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")


def _start(runtime: SplitChapterRuntime, run_id: str, **kwargs):
    kwargs.setdefault("contract", _HAN_CH1.contract)
    kwargs.setdefault("assets", _HAN_CH1.assets)
    return runtime.start(run_id, **kwargs)


def _positive_assessment(turn_no: int, *, disclose_musical: bool = False) -> TurnAssessment:
    if turn_no % 2:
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
    runtime = SplitChapterRuntime()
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
    runtime = SplitChapterRuntime()
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    snapshot = runtime.start(
        "split-ch2-beat",
        contract=contract,
        assets=assets,
        initial_state=RelationshipState(stage=contract.entry_stage),
    )
    return runtime, snapshot


def test_dialogue_commit_does_not_wait_for_assessment() -> None:
    runtime = SplitChapterRuntime()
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
    runtime = SplitChapterRuntime()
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
    runtime = SplitChapterRuntime()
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
    with pytest.raises(SplitRuntimeViolation, match="RESOLVING"):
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
    snapshot = runtime.settle(snapshot)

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


def test_turn_limit_without_user_proposal_resolves_to_hold_after_assessment_barrier() -> None:
    runtime = SplitChapterRuntime()
    snapshot = _start(runtime, "split-turn-limit")
    for turn_no in range(1, 16):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"일반 대화 {turn_no}",
            character_dialogue=f"일반 응답 {turn_no}",
        )

    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    assert snapshot.settlement_cutoff_turn == 15
    with pytest.raises(SettlementNotReady):
        runtime.settle(snapshot)

    for turn_no in range(1, 16):
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_positive_assessment(turn_no),
        )
    snapshot = runtime.settle(snapshot)

    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.HOLD
    assert snapshot.settlement.required_character_act is None
    assert snapshot.settlement.reason_codes == ("HOLD_NO_USER_PROPOSAL",)
    assert NEXT_DATE_CONFIRMED_MUSICAL not in snapshot.objective_ledger.objective_keys


def test_show_begins_beat_resolves_with_selection_when_option_selected_is_projected() -> None:
    """(a) A projected `OPTION_SELECTED` within the selection window (turns 1-4) pins
    the SHOW_BEGINS beat to WITH_SELECTION and that exact candidate."""
    runtime, snapshot = _ch2_snapshot()
    for turn_no in range(1, 5):
        if turn_no == 2:
            user_message = "저는 유리 도시가 더 끌려요"
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence="유리 도시가 더 끌려요",
                        candidate_id="glass-city",
                    ),
                ),
            )
        else:
            user_message = f"사용자 발화 {turn_no}"
            assessment = TurnAssessment()
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )

    assert snapshot.assessed_through_turn == 4
    resolved = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = resolved.beat_resolution("SHOW_BEGINS")

    assert resolution is not None
    assert resolution.variant == BEAT_VARIANT_WITH_SELECTION
    assert resolution.todays_activity.candidate_id == "glass-city"

    # Pinned: resolving again is a no-op, even against the already-resolved snapshot.
    assert runtime.resolve_beat(resolved, beat_id="SHOW_BEGINS") == resolved


def test_show_begins_beat_resolves_default_pick_when_nothing_was_selected() -> None:
    """(b) No `OPTION_SELECTED` projected in turns 1-4 pins DEFAULT_PICK and the
    chapter's authored default candidate."""
    runtime, snapshot = _ch2_snapshot()
    for turn_no in range(1, 5):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=TurnAssessment()
        )

    resolved = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = resolved.beat_resolution("SHOW_BEGINS")

    assert resolution is not None
    assert resolution.variant == BEAT_VARIANT_DEFAULT_PICK
    assert resolution.todays_activity.candidate_id == "moonlight-library"
    assert resolution.todays_activity.is_default is True


def test_show_begins_beat_ignores_option_selected_outside_the_selection_window() -> None:
    """(c) Even a projected `OPTION_SELECTED` recorded at the trigger turn itself (turn
    5, the response currently being resolved) falls outside `selection_window_last_turn
    == 4` and must not flip the beat to WITH_SELECTION — async assessment lag means the
    beat's own trigger turn can never have been assessed yet in practice, and this proves
    the window boundary holds even if it somehow had been."""
    runtime, snapshot = _ch2_snapshot()
    for turn_no in range(1, 5):
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=f"사용자 발화 {turn_no}",
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=TurnAssessment()
        )
    assert len(snapshot.dialogue_turns) == 4
    assert snapshot.assessed_through_turn == 4

    out_of_window_ledger = replace(
        snapshot.topic_ledger,
        processed_turns=5,
        records=(
            *snapshot.topic_ledger.records,
            TopicEventRecord(
                run_id=snapshot.run_id,
                turn_no=5,
                rule_set_version=snapshot.topic_ledger.rule_set_version,
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시 볼래요",
                source_message_digest="turn5-digest",
                candidate_id="glass-city",
            ),
        ),
    )
    snapshot = replace(snapshot, topic_ledger=out_of_window_ledger)

    resolved = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = resolved.beat_resolution("SHOW_BEGINS")

    assert resolution is not None
    assert resolution.variant == BEAT_VARIANT_DEFAULT_PICK
    assert resolution.todays_activity.candidate_id == "moonlight-library"


def test_beat_dialogue_guard_rejects_missing_title_and_default_pick_reasking() -> None:
    """(d) A beat dialogue that never names the pinned activity fails validation, a beat
    dialogue that names the title but never actually says the show/entrance is starting
    also fails (PRD ch2 guard's 3rd check), and a DEFAULT_PICK beat dialogue that re-asks
    the user which activity to pick fails even though it names the title and a start
    expression."""
    activity = ActivityCandidate(
        candidate_id="glass-city",
        title="유리 도시",
        canon="유리로 지은 도시의 붕괴와 재건을 그린 군무 중심 도시 설화.",
        is_default=False,
    )
    guard = BeatDialogueGuard()

    missing_title = pytest.raises(SplitOutputValidationError)
    with missing_title as captured:
        guard.validate(
            "드디어 공연이 시작되네요! 같이 들어가요.",
            variant=BEAT_VARIANT_WITH_SELECTION,
            todays_activity=activity,
        )
    assert captured.value.codes == ("BEAT_DIALOGUE_MISSING_ACTIVITY_TITLE",)

    missing_start_expression = pytest.raises(SplitOutputValidationError)
    with missing_start_expression as captured:
        guard.validate(
            "유리 도시 정말 좋아해요. 다들 만족하실 거예요.",
            variant=BEAT_VARIANT_WITH_SELECTION,
            todays_activity=activity,
        )
    assert captured.value.codes == ("BEAT_DIALOGUE_MISSING_START_EXPRESSION",)

    default_pick_reasks = pytest.raises(SplitOutputValidationError)
    with default_pick_reasks as captured:
        guard.validate(
            "드디어 입장이에요! 유리 도시 볼래요? 저랑 같이 골라봐요.",
            variant=BEAT_VARIANT_DEFAULT_PICK,
            todays_activity=activity,
        )
    assert captured.value.codes == ("BEAT_DIALOGUE_DEFAULT_PICK_REASKS_SELECTION",)

    # Sanity: a compliant WITH_SELECTION dialogue (title + "시작"/"들어가" start
    # expression) passes.
    with_selection = guard.validate(
        "드디어 유리 도시가 시작되네요! 같이 들어가요.",
        variant=BEAT_VARIANT_WITH_SELECTION,
        todays_activity=activity,
    )
    assert with_selection == "드디어 유리 도시가 시작되네요! 같이 들어가요."

    # Sanity: a compliant DEFAULT_PICK dialogue (naming the title, a start expression,
    # and not re-asking) passes.
    default_pick = guard.validate(
        "저는 오늘 유리 도시가 보고 싶었어요. 같이 들어가요.",
        variant=BEAT_VARIANT_DEFAULT_PICK,
        todays_activity=activity,
    )
    assert default_pick == "저는 오늘 유리 도시가 보고 싶었어요. 같이 들어가요."

    # Sanity: a different start-expression phrasing ("입장") also satisfies the guard.
    with_selection_entrance_wording = guard.validate(
        "유리 도시 입장 시간이 됐어요. 얼른 들어가요!",
        variant=BEAT_VARIANT_WITH_SELECTION,
        todays_activity=activity,
    )
    assert with_selection_entrance_wording == "유리 도시 입장 시간이 됐어요. 얼른 들어가요!"


def test_ch2_ready_proposal_settles_pass_and_completes_via_contract_not_ch1_judge() -> None:
    """Binding fix (C2 review, addressed here): `SplitChapterRuntime.settle()` used to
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
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    runtime = SplitChapterRuntime()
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
    snapshot = runtime.settle(snapshot)

    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.PASS
    assert snapshot.settlement.reason_codes == contract.gate_table.pass_codes
    assert snapshot.settlement.required_character_act is ObjectiveAct.ACCEPT
    assert snapshot.settlement.target_stage is Stage.FLIRTING
    assert snapshot.settlement.next_chapter_id == "SOME_DATE_YAJANG"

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
    """ch1/ch2 both happen to declare 15 turns on `ChapterContract` *and* on the legacy
    `CoreChapterTemplate`, so which one the runtime actually consults was invisible
    (SDD 07 §13 item 4). Pinning a contract whose `turn_limit` differs from the legacy
    template's default (15) makes the single source observable: the contract must win."""
    contract = replace(chapter_contract("han-seoyun", "FIRST_MEETING_CAFE"), turn_limit=3)
    runtime = SplitChapterRuntime()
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
    with pytest.raises(SplitRuntimeViolation):
        runtime.commit_dialogue(
            snapshot, user_message="4턴", character_dialogue="응답 4"
        )


def test_final_proposal_turn_limit_reads_contract_not_legacy_template() -> None:
    """The same single-source rule on `begin_final_proposal`: with a 2-turn contract, a
    proposal arriving as turn 3 exceeds the chapter's budget even though the legacy
    template would still allow it."""
    contract = replace(chapter_contract("han-seoyun", "FIRST_MEETING_CAFE"), turn_limit=2)
    runtime = SplitChapterRuntime()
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
    with pytest.raises(SplitRuntimeViolation):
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
    runtime = SplitChapterRuntime()
    # entry_stage=Stage.ACQUAINTANCE
    contract = chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL")
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    mismatched_state = RelationshipState()  # defaults to Stage.STRANGER

    with pytest.raises(SplitRuntimeViolation, match="entry stage"):
        runtime.start(
            "split-entry-stage-mismatch",
            contract=contract,
            assets=assets,
            initial_state=mismatched_state,
        )


def test_start_keeps_legacy_ch1_stranger_default_when_initial_state_is_omitted() -> None:
    snapshot = _start(
        SplitChapterRuntime(),
        "split-ch1-default",
        contract=chapter_contract("han-seoyun", "FIRST_MEETING_CAFE"),
    )

    assert snapshot.state == RelationshipState()
    assert snapshot.state.stage is Stage.STRANGER


@pytest.mark.parametrize(
    "contract",
    [
        chapter_contract("han-seoyun", "FIRST_DATE_MUSICAL"),
        chapter_contract("han-seoyun", "SOME_DATE_YAJANG"),
    ],
)
def test_start_requires_explicit_initial_state_after_first_chapter(
    contract: ChapterContract,
) -> None:
    with pytest.raises(SplitRuntimeViolation, match="initial_state"):
        SplitChapterRuntime().start(
            f"split-missing-state-{contract.chapter_id}",
            contract=contract,
            assets=load_chapter_assets(contract.chapter_id),
        )
