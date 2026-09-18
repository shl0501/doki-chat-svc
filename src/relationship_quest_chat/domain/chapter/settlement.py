from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    GateTable,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityLedger,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage
from relationship_quest_chat.domain.topic.models import TopicEventLedger

# 정본은 the chapter contract's settlement_rule_set_version/metric_catalog_version이다.
# 이 두 모듈 상수는 FinalSettlementJudge의 레거시 참조용 사본이며,
# tests/domain/chapter/test_contract.py의 동기화 assert가 두 값의 값 일치를 강제한다.
# 그 assert가 비추는 것은 아카이브 ch1 계약(han-seoyun-quest-v10)이라 이 두 값은 v2·v5에
# 머문다 — 아카이브 계약은 바이트 동일해야 하기 때문이다. 공략도 게이트를 저작한 활성
# 15개 정의는 2026-09-16 발행으로 affinity-settlement-rules-v1/affinity-metrics-v6을 싣고
# 있고, 그 값은 정의 JSON이 정본이라 여기로 흘러오지 않는다.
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
    # 공략도(SDD 09 §5). `gate_table.affinity`가 있는 계약에서만 채워진다. 기본값(모두 부재)
    # 이면 digest 재료에도 들어가지 않아 affinity 없는 계약의 digest가 바뀌지 않는다.
    # 위의 positive_meaningful_turns·distinct_positive_reasons는 공략도가 판정할 때도
    # 진단 지표로 계속 채워진다.
    affinity_score: int | None = None
    affinity_target: int | None = None
    affinity_category_totals: tuple[tuple[str, int], ...] = ()
    affinity_rules_version: str | None = None


@dataclass(frozen=True, slots=True)
class FinalSettlementDecision:
    outcome: ChapterOutcome
    required_character_act: ObjectiveAct | None
    reason_codes: tuple[str, ...]
    metrics: FinalSettlementMetrics
    completion_action: ChapterCompletionAction
    target_stage: Stage | None
    next_chapter_uid: UUID | None
    rule_set_version: str
    metric_catalog_version: str
    digest: str

    def __post_init__(self) -> None:
        if self.next_chapter_uid is not None and not isinstance(
            self.next_chapter_uid, UUID
        ):
            raise TypeError("next_chapter_uid must be a UUID or None")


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
        next_chapter_uid: UUID | None = None,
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
        affinity = (
            AffinityLedger.from_evidence(
                evidence_ledger,
                gate=gate.affinity,
                rules=AffinityRules.for_version(gate.affinity.rules_version),
            )
            if gate.affinity is not None
            else None
        )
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
            affinity_score=affinity.score if affinity is not None else None,
            affinity_target=gate.affinity.target if gate.affinity is not None else None,
            affinity_category_totals=(
                tuple(
                    (category.value, affinity.category_totals[category])
                    for category in AffinityCategory
                )
                if affinity is not None
                else ()
            ),
            affinity_rules_version=affinity.rules_version if affinity is not None else None,
        )

        # 1. terminal blockers take priority over everything else.
        if blockers:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE if proposal_present else None
            reason_codes = (gate.fail_blocker_code,)
        # 2. no terminal proposal yet — nothing else to settle.
        elif not proposal_present:
            outcome = ChapterOutcome.FAIL
            character_act = None
            reason_codes = (gate.no_proposal_failure_code,)
        # 3. optional phase gate: proposal arrived before the earliest
        #    allowed turn for this chapter's terminal action.
        elif gate.phase_gate is not None and (
            settlement_cutoff_turn + 1 <= gate.phase_gate.max_proposal_turn
        ):
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DEFER
            reason_codes = (gate.phase_gate.failure_reason_code,)
        # 4. topic-ledger prerequisite (e.g. a disclosure) must be present.
        elif not disclosed:
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DECLINE
            reason_codes = (gate.fail_prerequisite_code,)
        # 5. relationship-evidence readiness.
        elif not self._readiness_met(
            gate=gate,
            affinity=affinity,
            positive_count=len(positive_records),
            positive_reasons=positive_reasons,
        ):
            outcome = ChapterOutcome.FAIL
            character_act = ObjectiveAct.DEFER
            reason_codes = (gate.readiness_failure_code,)
        # 6. every gate cleared.
        else:
            outcome = ChapterOutcome.PASS
            character_act = gate.pass_act
            reason_codes = gate.pass_codes

        if outcome is ChapterOutcome.PASS:
            completion_action = ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
            target_stage = contract.target_stage
        else:
            # Every failed attempt is retryable and advances nothing; the
            # character act and reason codes carry the narrative difference.
            completion_action = ChapterCompletionAction.RETRY_CHAPTER
            target_stage = None
            next_chapter_uid = None

        digest = self._digest(
            outcome=outcome,
            character_act=character_act,
            reason_codes=reason_codes,
            metrics=metrics,
            completion_action=completion_action,
            target_stage=target_stage,
            next_chapter_uid=next_chapter_uid,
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
            next_chapter_uid=next_chapter_uid,
            rule_set_version=contract.settlement_rule_set_version,
            metric_catalog_version=contract.metric_catalog_version,
            digest=digest,
        )

    @staticmethod
    def _readiness_met(
        *,
        gate: GateTable,
        affinity: AffinityLedger | None,
        positive_count: int,
        positive_reasons: tuple[str, ...],
    ) -> bool:
        """5단계 readiness (SDD 09 §5).

        챕터가 공략도 목표를 저작했으면 점수 하나가 판정한다 — 점수가 흡수하는 것은
        `min_positive_meaningful`과 `min_distinct_reasons` 둘뿐이고, 그 둘은 진단으로만
        남는다. `required_reason_code`는 흡수 대상이 아니다: 점수에는 특정 코드를 요구할
        자리가 없어서, 공략도와 같이 저작하는 것 자체를 챕터 정의 파서가 거절한다
        (`definitions._affinity_gate`). 그래서 이 분기에 닿는 게이트의 필수 코드는 항상
        None이다. 공략도를 저작하지 않았으면 기존 임계값·필수 코드 판정 그대로다.
        """
        if gate.affinity is not None and affinity is not None:
            return affinity.score >= gate.affinity.target
        return (
            positive_count >= gate.min_positive_meaningful
            and len(positive_reasons) >= gate.min_distinct_reasons
            and (gate.required_reason_code is None or gate.required_reason_code in positive_reasons)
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
        next_chapter_uid: UUID | None,
        rule_set_version: str,
        metric_catalog_version: str,
    ) -> str:
        metrics_payload: dict[str, object] = {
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
        }
        # 공략도 필드는 기본값이 아닐 때만 재료가 된다. affinity를 저작하지 않은 계약
        # (아카이브 포함)의 digest는 이 추가 이전과 바이트 동일해야 하기 때문이다(SDD 09 §5).
        if metrics.affinity_score is not None:
            metrics_payload["affinity_score"] = metrics.affinity_score
        if metrics.affinity_target is not None:
            metrics_payload["affinity_target"] = metrics.affinity_target
        if metrics.affinity_category_totals:
            metrics_payload["affinity_category_totals"] = [
                [category, total] for category, total in metrics.affinity_category_totals
            ]
        if metrics.affinity_rules_version is not None:
            metrics_payload["affinity_rules_version"] = metrics.affinity_rules_version
        payload = {
            "character_act": (
                character_act.value if character_act is not None else None
            ),
            "completion_action": completion_action.value,
            "metric_catalog_version": metric_catalog_version,
            "metrics": metrics_payload,
            "next_chapter_uid": (
                str(next_chapter_uid) if next_chapter_uid is not None else None
            ),
            "outcome": outcome.value,
            "reason_codes": list(reason_codes),
            "rule_set_version": rule_set_version,
            "target_stage": target_stage.value if target_stage is not None else None,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()


class FinalSettlementJudge:
    """Deterministically settles a user-initiated proposal.

    Compatibility wrapper around `ChapterSettlementJudge`. Callers supply the
    chapter contract; the wrapper does not bind a first-meeting builder.
    """

    def __init__(self, contract: ChapterContract) -> None:
        self._contract = contract
        self._interpreter = ChapterSettlementJudge()
        self.terminal_blockers = contract.gate_table.terminal_blockers
        self.minimum_positive_meaningful_turns = contract.gate_table.min_positive_meaningful
        self.minimum_distinct_positive_reasons = contract.gate_table.min_distinct_reasons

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
        next_chapter_uid: UUID | None = None,
    ) -> FinalSettlementDecision:
        del template  # the injected contract already carries chapter identity/targets
        return self._interpreter.decide(
            contract=self._contract,
            state_before_proposal=state_before_proposal,
            evidence_ledger=evidence_ledger,
            topic_ledger=topic_ledger,
            assessed_through_turn=assessed_through_turn,
            settlement_cutoff_turn=settlement_cutoff_turn,
            proposal_present=proposal_present,
            next_chapter_uid=next_chapter_uid,
        )
