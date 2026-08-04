from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import (
    MUSICAL_PREFERENCE_DISCLOSED,
    TopicEventLedger,
)

FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v2"
FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v5"


class SettlementNotReady(RuntimeError):
    """Raised when proposal-time assessment has not reached the settlement cutoff."""


@dataclass(frozen=True, slots=True)
class FinalSettlementMetrics:
    positive_meaningful_turns: int
    distinct_positive_reasons: tuple[str, ...]
    musical_preference_disclosed: bool
    terminal_blockers: tuple[str, ...]
    proposal_present: bool
    assessed_through_turn: int
    settlement_cutoff_turn: int
    evidence_ledger_digest: str
    topic_ledger_digest: str


@dataclass(frozen=True, slots=True)
class FinalSettlementDecision:
    outcome: ChapterOutcome
    required_character_act: ObjectiveAct | None
    reason_codes: tuple[str, ...]
    metrics: FinalSettlementMetrics
    completion_action: ChapterCompletionAction
    target_stage: Stage | None
    next_chapter_id: str | None
    rule_set_version: str
    metric_catalog_version: str
    digest: str


class FinalSettlementJudge:
    """Deterministically settles a user-initiated musical proposal."""

    terminal_blockers = frozenset(
        {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
    )
    minimum_positive_meaningful_turns = 4
    minimum_distinct_positive_reasons = 2

    def decide(
        self,
        *,
        template: CoreChapterTemplate,
        state_before_proposal: RelationshipState,
        evidence_ledger: EvidenceLedger,
        topic_ledger: TopicEventLedger,
        assessed_through_turn: int,
        settlement_cutoff_turn: int,
        proposal_present: bool = True,
    ) -> FinalSettlementDecision:
        if assessed_through_turn < settlement_cutoff_turn:
            raise SettlementNotReady(
                "assessment has not reached the final proposal cutoff"
            )
        if assessed_through_turn != settlement_cutoff_turn:
            raise ValueError("settlement must use the exact proposal cutoff snapshot")
        if len(evidence_ledger.records) != settlement_cutoff_turn:
            raise ValueError("evidence ledger does not match the settlement cutoff")
        if topic_ledger.processed_turns != settlement_cutoff_turn:
            raise ValueError("topic ledger does not match the settlement cutoff")
        if state_before_proposal.version != settlement_cutoff_turn:
            raise ValueError("relationship state does not match the settlement cutoff")

        positive_records = tuple(
            record for record in evidence_ledger.records if record.positive
        )
        positive_reasons = tuple(
            sorted(
                {
                    reason
                    for record in positive_records
                    for reason in record.reason_codes
                }
            )
        )
        blockers = tuple(sorted(state_before_proposal.blockers & self.terminal_blockers))
        disclosed = MUSICAL_PREFERENCE_DISCLOSED in topic_ledger.topic_keys
        metrics = FinalSettlementMetrics(
            positive_meaningful_turns=len(positive_records),
            distinct_positive_reasons=positive_reasons,
            musical_preference_disclosed=disclosed,
            terminal_blockers=blockers,
            proposal_present=proposal_present,
            assessed_through_turn=assessed_through_turn,
            settlement_cutoff_turn=settlement_cutoff_turn,
            evidence_ledger_digest=evidence_ledger.digest,
            topic_ledger_digest=topic_ledger.digest,
        )

        if blockers:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE if proposal_present else None
            reason_codes = ("FAIL_TERMINAL_BLOCKER",)
        elif not proposal_present:
            outcome = ChapterOutcome.HOLD
            character_act = None
            reason_codes = ("HOLD_NO_USER_PROPOSAL",)
        elif not disclosed:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE
            reason_codes = ("FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",)
        elif (
            len(positive_records) < self.minimum_positive_meaningful_turns
            or len(positive_reasons) < self.minimum_distinct_positive_reasons
        ):
            outcome = ChapterOutcome.HOLD
            character_act = ObjectiveAct.DEFER
            reason_codes = ("HOLD_RELATIONSHIP_READINESS_UNMET",)
        else:
            outcome = ChapterOutcome.PASS
            character_act = ObjectiveAct.ACCEPT_WITH_CONDITION
            reason_codes = (
                "PASS_USER_PROPOSAL",
                "PASS_MUSICAL_PREFERENCE_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            )

        if outcome is ChapterOutcome.PASS:
            completion_action = ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
            target_stage = template.pass_target_stage
            next_chapter_id = template.next_chapter_id
        elif outcome is ChapterOutcome.HOLD:
            completion_action = ChapterCompletionAction.RETRY_CHAPTER
            target_stage = None
            next_chapter_id = None
        else:
            completion_action = ChapterCompletionAction.END_RUN
            target_stage = None
            next_chapter_id = None
        digest = self._digest(
            outcome=outcome,
            character_act=character_act,
            reason_codes=reason_codes,
            metrics=metrics,
            completion_action=completion_action,
            target_stage=target_stage,
            next_chapter_id=next_chapter_id,
        )
        return FinalSettlementDecision(
            outcome=outcome,
            required_character_act=character_act,
            reason_codes=reason_codes,
            metrics=metrics,
            completion_action=completion_action,
            target_stage=target_stage,
            next_chapter_id=next_chapter_id,
            rule_set_version=FINAL_SETTLEMENT_RULE_SET_VERSION,
            metric_catalog_version=FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
            digest=digest,
        )

    @staticmethod
    def _digest(
        *,
        outcome: ChapterOutcome,
        character_act: ObjectiveAct | None,
        reason_codes: tuple[str, ...],
        metrics: FinalSettlementMetrics,
        completion_action: ChapterCompletionAction,
        target_stage: Stage | None,
        next_chapter_id: str | None,
    ) -> str:
        payload = {
            "character_act": (
                character_act.value if character_act is not None else None
            ),
            "completion_action": completion_action.value,
            "metric_catalog_version": FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
            "metrics": {
                "assessed_through_turn": metrics.assessed_through_turn,
                "distinct_positive_reasons": list(metrics.distinct_positive_reasons),
                "evidence_ledger_digest": metrics.evidence_ledger_digest,
                "musical_preference_disclosed": metrics.musical_preference_disclosed,
                "positive_meaningful_turns": metrics.positive_meaningful_turns,
                "proposal_present": metrics.proposal_present,
                "settlement_cutoff_turn": metrics.settlement_cutoff_turn,
                "terminal_blockers": list(metrics.terminal_blockers),
                "topic_ledger_digest": metrics.topic_ledger_digest,
            },
            "next_chapter_id": next_chapter_id,
            "outcome": outcome.value,
            "reason_codes": list(reason_codes),
            "rule_set_version": FINAL_SETTLEMENT_RULE_SET_VERSION,
            "target_stage": target_stage.value if target_stage is not None else None,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
