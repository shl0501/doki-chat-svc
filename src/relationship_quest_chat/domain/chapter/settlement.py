from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    GateTable,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import TopicEventLedger

# 정본은 first_meeting_contract()의 settlement_rule_set_version/metric_catalog_version이다.
# 이 두 모듈 상수는 FinalSettlementJudge(ch1 호환 래퍼)의 레거시 참조용 사본이며,
# tests/test_chapter_contract.py의 동기화 assert가 두 값의 값 일치를 강제한다.
FINAL_SETTLEMENT_RULE_SET_VERSION = "first-meeting-settlement-rules-v2"
FINAL_SETTLEMENT_METRIC_CATALOG_VERSION = "first-meeting-success-metrics-v5"


class SettlementNotReady(RuntimeError):
    """Raised when proposal-time assessment has not reached the settlement cutoff."""


@dataclass(frozen=True, slots=True)
class FinalSettlementMetrics:
    positive_meaningful_turns: int
    distinct_positive_reasons: tuple[str, ...]
    # "This chapter's topic-ledger prerequisite (`gate_table.prerequisite_kind`, with an
    # optional `prerequisite_activity`) was satisfied" — ch1's
    # CHARACTER/PREFERENCE_DISCLOSED:MUSICAL, ch2's CHARACTER/AFFECTION_DISCLOSED, ch3's
    # CHARACTER/VULNERABILITY_DISCLOSED. Chapter-neutral by name as well as by meaning
    # (SDD 07 §13 item 7).
    prerequisite_disclosed: bool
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


class ChapterSettlementJudge:
    """Deterministically settles a chapter terminal proposal via a gate table.

    `decide` interprets `contract.gate_table` as the six-step gate sequence
    documented alongside `ChapterContract`: terminal blockers, proposal
    presence, an optional phase gate, a topic-ledger prerequisite, evidence
    readiness thresholds, and finally a pass. Chapter-specific behavior is
    entirely data-driven through the contract; this class contains no
    chapter identity.
    """

    def decide(
        self,
        *,
        contract: ChapterContract,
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

        gate = contract.gate_table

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
        blockers = tuple(sorted(state_before_proposal.blockers & gate.terminal_blockers))
        disclosed = self._prerequisite_satisfied(gate, topic_ledger)
        metrics = FinalSettlementMetrics(
            positive_meaningful_turns=len(positive_records),
            distinct_positive_reasons=positive_reasons,
            prerequisite_disclosed=disclosed,
            terminal_blockers=blockers,
            proposal_present=proposal_present,
            assessed_through_turn=assessed_through_turn,
            settlement_cutoff_turn=settlement_cutoff_turn,
            evidence_ledger_digest=evidence_ledger.digest,
            topic_ledger_digest=topic_ledger.digest,
        )

        # 1. terminal blockers take priority over everything else.
        if blockers:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE if proposal_present else None
            reason_codes = (gate.fail_blocker_code,)
        # 2. no terminal proposal yet — nothing else to settle.
        elif not proposal_present:
            outcome = ChapterOutcome.HOLD
            character_act = None
            reason_codes = (gate.hold_no_proposal_code,)
        # 3. optional phase gate: proposal arrived before the earliest
        #    allowed turn for this chapter's terminal action.
        elif gate.phase_gate is not None and (
            settlement_cutoff_turn + 1 <= gate.phase_gate.max_proposal_turn
        ):
            outcome = ChapterOutcome.HOLD
            character_act = ObjectiveAct.DEFER
            reason_codes = (gate.phase_gate.hold_reason_code,)
        # 4. topic-ledger prerequisite (e.g. a disclosure) must be present.
        elif not disclosed:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE
            reason_codes = (gate.fail_prerequisite_code,)
        # 5. relationship-evidence readiness thresholds.
        elif (
            len(positive_records) < gate.min_positive_meaningful
            or len(positive_reasons) < gate.min_distinct_reasons
            or (
                gate.required_reason_code is not None
                and gate.required_reason_code not in positive_reasons
            )
        ):
            outcome = ChapterOutcome.HOLD
            character_act = ObjectiveAct.DEFER
            reason_codes = (gate.hold_readiness_code,)
        # 6. every gate cleared.
        else:
            outcome = ChapterOutcome.PASS
            character_act = gate.pass_act
            reason_codes = gate.pass_codes

        if outcome is ChapterOutcome.PASS:
            completion_action = ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
            target_stage = contract.target_stage
            next_chapter_id = contract.next_chapter_id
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
            rule_set_version=contract.settlement_rule_set_version,
            metric_catalog_version=contract.metric_catalog_version,
        )
        return FinalSettlementDecision(
            outcome=outcome,
            required_character_act=character_act,
            reason_codes=reason_codes,
            metrics=metrics,
            completion_action=completion_action,
            target_stage=target_stage,
            next_chapter_id=next_chapter_id,
            rule_set_version=contract.settlement_rule_set_version,
            metric_catalog_version=contract.metric_catalog_version,
            digest=digest,
        )

    @staticmethod
    def _prerequisite_satisfied(gate: GateTable, topic_ledger: TopicEventLedger) -> bool:
        if gate.prerequisite_kind is None:
            return True
        if gate.prerequisite_activity is None:
            # Kind-only match: some prerequisites (e.g. ch2's AFFECTION_DISCLOSED)
            # are not scoped to a single activity, so any record of the required
            # kind satisfies the gate.
            return any(
                record.kind is gate.prerequisite_kind for record in topic_ledger.records
            )
        return any(
            record.kind is gate.prerequisite_kind
            and record.activity is gate.prerequisite_activity
            for record in topic_ledger.records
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
        rule_set_version: str,
        metric_catalog_version: str,
    ) -> str:
        payload = {
            "character_act": (
                character_act.value if character_act is not None else None
            ),
            "completion_action": completion_action.value,
            "metric_catalog_version": metric_catalog_version,
            "metrics": {
                "assessed_through_turn": metrics.assessed_through_turn,
                "distinct_positive_reasons": list(metrics.distinct_positive_reasons),
                "evidence_ledger_digest": metrics.evidence_ledger_digest,
                # Digest key deliberately keeps the legacy name: this payload is hashed
                # into `FinalSettlementDecision.digest`, which is compared across live
                # runs and artifacts. Renaming the key would silently invalidate every
                # historical digest. It moves with the P3 persistence schema version,
                # together with the `musicalPreferenceDisclosed` artifact key.
                "musical_preference_disclosed": metrics.prerequisite_disclosed,
                "positive_meaningful_turns": metrics.positive_meaningful_turns,
                "proposal_present": metrics.proposal_present,
                "settlement_cutoff_turn": metrics.settlement_cutoff_turn,
                "terminal_blockers": list(metrics.terminal_blockers),
                "topic_ledger_digest": metrics.topic_ledger_digest,
            },
            "next_chapter_id": next_chapter_id,
            "outcome": outcome.value,
            "reason_codes": list(reason_codes),
            "rule_set_version": rule_set_version,
            "target_stage": target_stage.value if target_stage is not None else None,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()


class FinalSettlementJudge:
    """Deterministically settles a user-initiated musical proposal.

    Compatibility wrapper: binds the first-meeting chapter contract and
    delegates to `ChapterSettlementJudge`. Kept so existing callers/tests
    that construct `FinalSettlementJudge()` with no arguments, read its
    `terminal_blockers`/`minimum_*` class attributes, or call `decide(...)`
    with the legacy `template=` keyword keep working unchanged.
    """

    _contract: ChapterContract = first_meeting_contract()
    terminal_blockers = _contract.gate_table.terminal_blockers
    minimum_positive_meaningful_turns = _contract.gate_table.min_positive_meaningful
    minimum_distinct_positive_reasons = _contract.gate_table.min_distinct_reasons

    def __init__(self) -> None:
        self._interpreter = ChapterSettlementJudge()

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
        del template  # ch1 contract already carries chapter identity/targets
        return self._interpreter.decide(
            contract=self._contract,
            state_before_proposal=state_before_proposal,
            evidence_ledger=evidence_ledger,
            topic_ledger=topic_ledger,
            assessed_through_turn=assessed_through_turn,
            settlement_cutoff_turn=settlement_cutoff_turn,
            proposal_present=proposal_present,
        )
