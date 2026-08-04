from __future__ import annotations

import pytest

from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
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
)
from relationship_quest_chat.domain.topic.models import (
    MUSICAL_PREFERENCE_DISCLOSED,
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)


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
    snapshot = runtime.start("split-ready")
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


def test_dialogue_commit_does_not_wait_for_assessment() -> None:
    runtime = SplitChapterRuntime()
    snapshot = runtime.start("split-pending")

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
    snapshot = runtime.start("split-out-of-order")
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
    snapshot = runtime.start("split-barrier")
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
    snapshot = runtime.start("split-turn-limit")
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
