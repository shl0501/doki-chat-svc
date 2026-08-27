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

# 마지막 네 턴이 챕터의 마무리 창이다: 앞 세 턴은 제안을 권하고(ENCOURAGED),
# 마지막 턴은 요구한다(REQUIRED). 15턴 예산 시절 리터럴 `12`가 이 창의 시작이었다
# (15 - 3). 예산이 코드 소유 `CHAPTER_TURN_LIMIT`으로 옮겨간 뒤에도 창의 모양을
# 유지하려면 리터럴이 아니라 예산에서 파생시켜야 한다 — 10턴 예산에서 `12`는
# 도달 불가능한 턴이라 권장 구간이 통째로 죽는다.
_LATE_WINDOW_TURNS_FROM_END = 3


class ObjectiveOfferPacingPolicy:
    """Opens a fair late-chapter opportunity after relationship readiness is earned."""

    def __init__(self, rules: JudgeRuleSet | None = None) -> None:
        self._rules = rules or JudgeRuleSet.bootstrap()

    @property
    def _late_window_start(self) -> int:
        return self._rules.turn_limit - _LATE_WINDOW_TURNS_FROM_END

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
            if turn_no >= self._late_window_start:
                return ObjectiveOfferDirective.OFFER_ENCOURAGED
            return ObjectiveOfferDirective.OFFER_ALLOWED
        if turn_no < self._late_window_start:
            return ObjectiveOfferDirective.NONE
        return ObjectiveOfferDirective.OFFER_ALLOWED
