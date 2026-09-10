from __future__ import annotations

from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveConfirmationPath,
    ObjectiveEventCandidate,
    ObjectiveEventLedger,
)


def candidate(act: ObjectiveAct, actor: ObjectiveActor) -> ObjectiveEventCandidate:
    return ObjectiveEventCandidate(
        activity=ObjectiveActivity.MUSICAL,
        act=act,
        actor=actor,
        evidence=f"{actor.value} explicitly expressed {act.value}",
    )


def apply_turn(
    ledger: ObjectiveEventLedger,
    *candidates: ObjectiveEventCandidate,
) -> ObjectiveEventLedger:
    turn_no = ledger.processed_turns + 1
    return ObjectiveEventEngine().apply(
        run_id=ledger.run_id,
        turn_no=turn_no,
        ledger=ledger,
        candidates=tuple(candidates),
        user_message=f"user message {turn_no}",
        character_dialogue=f"character dialogue {turn_no}",
    )


def test_character_proposal_confirms_next_date_without_a_second_user_acceptance() -> None:
    ledger = apply_turn(
        ObjectiveEventLedger(run_id="character-proposes"),
        candidate(ObjectiveAct.PROPOSE, ObjectiveActor.CHARACTER),
    )

    assert NEXT_DATE_CONFIRMED_MUSICAL in ledger.objective_keys
    assert ledger.confirmation_path is ObjectiveConfirmationPath.CHARACTER_PROPOSE
    assert ledger.confirming_character_act is ObjectiveAct.PROPOSE
    assert ledger.confirmation_turn == 1


def test_user_proposal_requires_character_acceptance() -> None:
    ledger = apply_turn(
        ObjectiveEventLedger(run_id="user-proposes"),
        candidate(ObjectiveAct.PROPOSE, ObjectiveActor.USER),
    )
    assert NEXT_DATE_CONFIRMED_MUSICAL not in ledger.objective_keys

    ledger = apply_turn(
        ledger,
        candidate(ObjectiveAct.ACCEPT_WITH_CONDITION, ObjectiveActor.CHARACTER),
    )
    assert NEXT_DATE_CONFIRMED_MUSICAL in ledger.objective_keys
    assert (
        ledger.confirmation_path
        is ObjectiveConfirmationPath.USER_PROPOSE_CHARACTER_ACCEPT
    )
    assert ledger.confirming_character_act is ObjectiveAct.ACCEPT_WITH_CONDITION
    assert ledger.confirmation_turn == 2


def test_defer_after_confirmation_revokes_the_objective() -> None:
    ledger = apply_turn(
        ObjectiveEventLedger(run_id="defer"),
        candidate(ObjectiveAct.PROPOSE, ObjectiveActor.CHARACTER),
    )
    ledger = apply_turn(
        ledger,
        candidate(ObjectiveAct.DEFER, ObjectiveActor.CHARACTER),
    )

    assert NEXT_DATE_CONFIRMED_MUSICAL not in ledger.objective_keys
    assert ledger.confirmation_path is None
    assert ledger.confirming_character_act is None
    assert ledger.confirmation_turn is None


def test_same_turn_user_proposal_and_character_acceptance_confirms() -> None:
    ledger = apply_turn(
        ObjectiveEventLedger(run_id="same-turn"),
        candidate(ObjectiveAct.PROPOSE, ObjectiveActor.USER),
        candidate(ObjectiveAct.ACCEPT, ObjectiveActor.CHARACTER),
    )

    assert NEXT_DATE_CONFIRMED_MUSICAL in ledger.objective_keys
