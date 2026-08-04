from __future__ import annotations

from relationship_quest_chat.domain.chapter.models import (
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
    JudgeRuleSet,
    ObjectiveOfferDirective,
)
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveEventLedger,
)
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState


class ObjectiveOfferPacingPolicy:
    """Opens a fair late-chapter opportunity after relationship readiness is earned."""

    def __init__(self, rules: JudgeRuleSet | None = None) -> None:
        self._rules = rules or JudgeRuleSet.bootstrap()

    def directive(
        self,
        *,
        turn_no: int,
        state: RelationshipState,
        ledger: EvidenceLedger,
        objective_ledger: ObjectiveEventLedger,
    ) -> ObjectiveOfferDirective:
        if turn_no < 1 or turn_no > self._rules.turn_limit:
            return ObjectiveOfferDirective.NONE
        if NEXT_DATE_CONFIRMED_MUSICAL in objective_ledger.objective_keys:
            return ObjectiveOfferDirective.NONE
        if state.blockers & self._rules.terminal_blockers:
            return ObjectiveOfferDirective.NONE
        positive_records = tuple(record for record in ledger.records if record.positive)
        positive_reasons = {
            reason for record in positive_records for reason in record.reason_codes
        }
        if len(positive_records) < self._rules.minimum_meaningful_turns:
            return ObjectiveOfferDirective.NONE
        if len(positive_reasons) < self._rules.minimum_distinct_positive_reasons:
            return ObjectiveOfferDirective.NONE
        if turn_no == self._rules.turn_limit:
            return ObjectiveOfferDirective.OFFER_REQUIRED
        if (
            self._rules.chapter_outcome_evaluator_version
            == CHAPTER_OUTCOME_EVALUATOR_VERSION_V3
        ):
            if turn_no >= 12:
                return ObjectiveOfferDirective.OFFER_ENCOURAGED
            return ObjectiveOfferDirective.OFFER_ALLOWED
        if turn_no < 12:
            return ObjectiveOfferDirective.NONE
        return ObjectiveOfferDirective.OFFER_ALLOWED
