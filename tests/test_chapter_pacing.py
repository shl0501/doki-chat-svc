from __future__ import annotations

from relationship_quest_chat.domain.chapter.models import (
    JudgeRuleSet,
    ObjectiveOfferDirective,
)
from relationship_quest_chat.domain.chapter.pacing import ObjectiveOfferPacingPolicy
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import ObjectiveEventLedger
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
)


def _ready_state(turns: int) -> tuple[RelationshipState, EvidenceLedger, ObjectiveEventLedger]:
    state = RelationshipState()
    evidence = EvidenceLedger(run_id="pacing")
    objectives = ObjectiveEventLedger(run_id="pacing")
    relationship_engine = RelationshipEngine()
    objective_engine = ObjectiveEventEngine()
    for turn_no in range(1, turns + 1):
        reason = "RESPECTFUL_CURIOSITY" if turn_no % 2 else "THOUGHTFUL_SELF_DISCLOSURE"
        proposal = (
            CoreTurnProposal(
                dialogue=f"대화 {turn_no}입니다.",
                impacts=(
                    ImpactProposal(
                        axis=RelationshipAxis.FAMILIARITY,
                        direction=Direction.UP,
                        magnitude=Magnitude.SMALL,
                        reason_code=reason,
                        evidence=f"positive evidence {turn_no}",
                    ),
                ),
                meaningful=True,
            )
            if turn_no <= 4
            else CoreTurnProposal(dialogue=f"대화 {turn_no}입니다.")
        )
        transition = relationship_engine.apply(
            run_id="pacing",
            turn_no=turn_no,
            state=state,
            proposal=proposal,
        )
        state = transition.after
        evidence = evidence.append(transition.evidence)
        objectives = objective_engine.apply(
            run_id="pacing",
            turn_no=turn_no,
            ledger=objectives,
            candidates=(),
            user_message=f"사용자 {turn_no}",
            character_dialogue=proposal.dialogue,
        )
    return state, evidence, objectives


def test_v3_ready_chapter_allows_offer_immediately_after_readiness() -> None:
    state, evidence, objectives = _ready_state(4)

    directive = ObjectiveOfferPacingPolicy().directive(
        turn_no=5,
        state=state,
        ledger=evidence,
        objective_ledger=objectives,
    )

    assert directive is ObjectiveOfferDirective.OFFER_ALLOWED


def test_v3_ready_chapter_encourages_offer_from_turn_7() -> None:
    """권장 창은 예산의 마지막 네 턴이다 — 10턴 예산에서는 7턴부터."""

    state, evidence, objectives = _ready_state(6)

    directive = ObjectiveOfferPacingPolicy().directive(
        turn_no=7,
        state=state,
        ledger=evidence,
        objective_ledger=objectives,
    )

    assert directive is ObjectiveOfferDirective.OFFER_ENCOURAGED


def test_v2_keeps_offer_window_closed_before_the_late_window() -> None:
    state, evidence, objectives = _ready_state(4)

    directive = ObjectiveOfferPacingPolicy(JudgeRuleSet.objective_v2()).directive(
        turn_no=5,
        state=state,
        ledger=evidence,
        objective_ledger=objectives,
    )

    assert directive is ObjectiveOfferDirective.NONE


def test_ready_chapter_requires_offer_on_the_final_turn() -> None:
    state, evidence, objectives = _ready_state(9)

    directive = ObjectiveOfferPacingPolicy().directive(
        turn_no=10,
        state=state,
        ledger=evidence,
        objective_ledger=objectives,
    )

    assert directive is ObjectiveOfferDirective.OFFER_REQUIRED
