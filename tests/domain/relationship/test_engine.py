from __future__ import annotations

import pytest

from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)


def make_impact(
    axis: RelationshipAxis,
    reason_code: str,
    *,
    direction: Direction = Direction.UP,
    magnitude: Magnitude = Magnitude.MEDIUM,
) -> ImpactProposal:
    return ImpactProposal(
        axis=axis,
        direction=direction,
        magnitude=magnitude,
        reason_code=reason_code,
        evidence="검증 가능한 대화 근거",
    )


def test_repeated_reason_is_deterministically_dampened() -> None:
    engine = RelationshipEngine()
    state = RelationshipState()
    deltas: list[int] = []
    for turn_no in range(1, 5):
        transition = engine.apply(
            run_id="run",
            turn_no=turn_no,
            state=state,
            proposal=CoreTurnProposal(
                dialogue="같은 공통 관심사를 반복한다.",
                impacts=(make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
                meaningful=True,
            ),
        )
        deltas.append(transition.evidence.applied_impacts[0].delta)
        state = transition.after

    assert deltas == [5, 3, 1, 0]


def test_reason_rule_clamps_requested_magnitude() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="일반적인 칭찬을 한다.",
            impacts=(
                make_impact(
                    RelationshipAxis.ATTRACTION,
                    "GENERIC_COMPLIMENT",
                    magnitude=Magnitude.LARGE,
                ),
            ),
            meaningful=True,
        ),
    )

    impact = transition.evidence.applied_impacts[0]
    assert impact.requested_magnitude is Magnitude.LARGE
    assert impact.applied_magnitude is Magnitude.SMALL
    assert impact.delta == 2
    assert transition.evidence.rule_set_version == "core-relationship-rules-v1"


def test_total_change_on_one_axis_is_capped_per_turn() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="한 턴에 여러 긍정 근거가 발생한다.",
            impacts=(
                make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
                make_impact(RelationshipAxis.FAMILIARITY, "RESPECTFUL_CURIOSITY"),
            ),
            meaningful=True,
        ),
    )

    assert [impact.delta for impact in transition.evidence.applied_impacts] == [5, 4]
    # 상한은 턴당 축별 delta 합에 걸린다. 상태가 그 합을 누적하지 않게 된 뒤로는
    # 원장의 delta 합이 상한을 증언하는 유일한 자리다.
    assert sum(impact.delta for impact in transition.evidence.applied_impacts) == 9


def test_semantic_flag_requires_matching_reason() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="다음 약속과 무관한 칭찬을 한다.",
            impacts=(make_impact(RelationshipAxis.ATTRACTION, "GENERIC_COMPLIMENT"),),
            flag_candidates=frozenset({"NEXT_DATE_PROPOSAL_SUPPORTED"}),
            meaningful=True,
        ),
    )

    assert "NEXT_DATE_PROPOSAL_SUPPORTED" not in transition.after.flags


def test_repeated_pressure_creates_terminal_blocker() -> None:
    engine = RelationshipEngine()
    state = RelationshipState()
    for turn_no in range(1, 4):
        transition = engine.apply(
            run_id="run",
            turn_no=turn_no,
            state=state,
            proposal=CoreTurnProposal(
                dialogue="거절 신호에도 같은 요구를 반복한다.",
                impacts=(
                    make_impact(
                        RelationshipAxis.TRUST,
                        "PRESSURE_OR_HOSTILITY",
                        direction=Direction.DOWN,
                        magnitude=Magnitude.SMALL,
                    ),
                ),
                meaningful=True,
            ),
        )
        state = transition.after

    assert "REPEATED_PRESSURE" in state.blockers


def test_negative_reason_cannot_increase_a_score() -> None:
    with pytest.raises(RelationshipRuleViolation):
        RelationshipEngine().apply(
            run_id="run",
            turn_no=1,
            state=RelationshipState(),
            proposal=CoreTurnProposal(
                dialogue="규칙 방향을 위반한다.",
                impacts=(make_impact(RelationshipAxis.TRUST, "PRESSURE_OR_HOSTILITY"),),
                meaningful=True,
            ),
        )


def test_meaningful_is_derived_from_applied_evidence_not_assessor_flag() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="유효한 긍정 근거가 있지만 assessor는 meaningful을 부정한다.",
            impacts=(make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
            meaningful=False,
        ),
    )

    assert transition.evidence.meaningful is True
    assert transition.evidence.positive is True


def test_meaningful_requires_applied_evidence() -> None:
    transition = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(
            dialogue="반영할 evidence가 없는 일상 대화.",
            impacts=(),
            meaningful=True,
        ),
    )

    assert transition.evidence.meaningful is False
    assert transition.evidence.positive is False


def test_fully_dampened_repetition_is_not_meaningful() -> None:
    engine = RelationshipEngine()
    state = RelationshipState()
    last = None
    for turn_no in range(1, 5):
        last = engine.apply(
            run_id="run",
            turn_no=turn_no,
            state=state,
            proposal=CoreTurnProposal(
                dialogue="같은 공통 관심사를 반복한다.",
                impacts=(make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
                meaningful=True,
            ),
        )
        state = last.after

    assert last is not None
    assert last.evidence.applied_impacts[0].delta == 0
    assert last.evidence.meaningful is False


def test_proposal_digest_still_varies_with_raw_assessor_meaningful_flag() -> None:
    """meaningful is engine-derived for settlement, but the raw assessor flag must
    remain part of the audit-trail digest so a changed input is still detectable."""
    base_kwargs = {
        "dialogue": "동일한 근거이지만 assessor의 meaningful 판단만 다르다.",
        "impacts": (make_impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),),
    }
    transition_true = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(**base_kwargs, meaningful=True),
    )
    transition_false = RelationshipEngine().apply(
        run_id="run",
        turn_no=1,
        state=RelationshipState(),
        proposal=CoreTurnProposal(**base_kwargs, meaningful=False),
    )

    assert isinstance(transition_true.evidence.proposal_digest, str)
    assert transition_true.evidence.proposal_digest != transition_false.evidence.proposal_digest
