from __future__ import annotations

import hashlib
import json
from uuid import UUID

from relationship_quest_chat.domain.chapter.errors import ChapterRuleViolation
from relationship_quest_chat.domain.chapter.models import (
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V1,
    CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
    ChapterCompletionAction,
    ChapterOutcome,
    CoreChapterTemplate,
    JudgeDecision,
    JudgeMetrics,
    JudgeRuleSet,
)
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_ACCEPTED_MUSICAL,
    NEXT_DATE_PROPOSED_MUSICAL,
    ObjectiveEventLedger,
)
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipAxis, RelationshipState


class ChapterJudge:
    """Deterministically decides the chapter outcome from state and accumulated evidence."""

    def __init__(self, rules: JudgeRuleSet | None = None) -> None:
        self._rules = rules or JudgeRuleSet.bootstrap()

    def decide(
        self,
        *,
        template: CoreChapterTemplate,
        final_state: RelationshipState,
        ledger: EvidenceLedger,
        objective_ledger: ObjectiveEventLedger | None = None,
    ) -> JudgeDecision:
        self._validate_input(
            template,
            final_state,
            ledger,
            objective_ledger,
            require_turn_limit=True,
        )
        metrics = self._aggregate(final_state, ledger, objective_ledger)
        blocker_failure = bool(metrics.terminal_blockers)
        scores_gate_pass, diversity_pass, objective_pass = self._pass_gates(
            final_state,
            metrics,
        )

        if blocker_failure:
            outcome = ChapterOutcome.FAIL
            reason_codes = ("FAIL_TERMINAL_BLOCKER",)
        elif scores_gate_pass and diversity_pass and objective_pass:
            outcome = ChapterOutcome.PASS
            objective_reason = (
                "PASS_OBJECTIVE_SUPPORTED"
                if self._rules.chapter_outcome_evaluator_version
                == CHAPTER_OUTCOME_EVALUATOR_VERSION_V1
                else "PASS_OBJECTIVE_CONFIRMED"
            )
            reason_codes = (
                (
                    "PASS_MIN_STATS_MET"
                    if self._rules.chapter_outcome_evaluator_version
                    == CHAPTER_OUTCOME_EVALUATOR_VERSION_V1
                    else "PASS_RELATIONSHIP_READINESS_MET"
                ),
                "PASS_EVIDENCE_DIVERSITY_MET",
                objective_reason,
            )
        elif self._qualifies_as_near_miss(final_state, metrics):
            outcome = ChapterOutcome.FAIL
            reason_codes = tuple(
                code
                for passed, code in (
                    (scores_gate_pass, "FAIL_MIN_STATS_UNMET"),
                    (diversity_pass, "FAIL_EVIDENCE_DIVERSITY_UNMET"),
                    (objective_pass, "FAIL_OBJECTIVE_CONFIRMATION_UNMET"),
                )
                if not passed
            )
        else:
            outcome = ChapterOutcome.FAIL
            fail_reasons: list[str] = []
            if metrics.positive_meaningful_turns < (
                self._rules.readiness_minimum_positive_meaningful_turns
            ):
                fail_reasons.append("FAIL_LOW_POSITIVE_ENGAGEMENT")
            if len(metrics.distinct_positive_reasons) < (
                self._rules.readiness_minimum_distinct_positive_reasons
            ):
                fail_reasons.append("FAIL_LOW_EVIDENCE_DIVERSITY")
            if not objective_pass:
                fail_reasons.append("FAIL_OBJECTIVE_NOT_CONFIRMED")
            reason_codes = tuple(fail_reasons or ("FAIL_LOW_POSITIVE_ENGAGEMENT",))

        return self._decision(
            template=template,
            outcome=outcome,
            reason_codes=reason_codes,
            metrics=metrics,
        )

    def try_early_pass(
        self,
        *,
        template: CoreChapterTemplate,
        final_state: RelationshipState,
        ledger: EvidenceLedger,
        objective_ledger: ObjectiveEventLedger,
    ) -> JudgeDecision | None:
        """Return PASS as soon as the v3 gates are met; otherwise keep the run active."""

        if (
            self._rules.chapter_outcome_evaluator_version
            != CHAPTER_OUTCOME_EVALUATOR_VERSION_V3
        ):
            return None
        self._validate_input(
            template,
            final_state,
            ledger,
            objective_ledger,
            require_turn_limit=False,
        )
        metrics = self._aggregate(final_state, ledger, objective_ledger)
        scores_gate_pass, diversity_pass, objective_pass = self._pass_gates(
            final_state,
            metrics,
        )
        if metrics.terminal_blockers or not (
            scores_gate_pass and diversity_pass and objective_pass
        ):
            return None
        return self._decision(
            template=template,
            outcome=ChapterOutcome.PASS,
            reason_codes=(
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
                "PASS_OBJECTIVE_CONFIRMED",
                "PASS_EARLY_CLEAR",
            ),
            metrics=metrics,
        )

    def _pass_gates(
        self,
        final_state: RelationshipState,
        metrics: JudgeMetrics,
    ) -> tuple[bool, bool, bool]:
        scores_pass = all(
            final_state.score(axis) >= minimum for axis, minimum in self._rules.minimum_scores
        )
        scores_gate_pass = (
            scores_pass
            if self._rules.chapter_outcome_evaluator_version
            == CHAPTER_OUTCOME_EVALUATOR_VERSION_V1
            else True
        )
        diversity_pass = (
            metrics.positive_meaningful_turns >= self._rules.minimum_meaningful_turns
            and len(metrics.distinct_positive_reasons)
            >= self._rules.minimum_distinct_positive_reasons
        )
        objective_pass = (
            self._rules.required_flags.issubset(final_state.flags)
            and self._rules.required_objective_keys.issubset(metrics.objective_keys)
        )
        return scores_gate_pass, diversity_pass, objective_pass

    def _decision(
        self,
        *,
        template: CoreChapterTemplate,
        outcome: ChapterOutcome,
        reason_codes: tuple[str, ...],
        metrics: JudgeMetrics,
    ) -> JudgeDecision:
        unlocked = template.objective_key if outcome is ChapterOutcome.PASS else None
        if outcome is ChapterOutcome.PASS:
            completion_action = ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER
            target_stage = template.pass_target_stage
            next_chapter_uid = template.next_chapter_uid
        else:
            # Every failed attempt is retryable and advances nothing.
            completion_action = ChapterCompletionAction.RETRY_CHAPTER
            target_stage = None
            next_chapter_uid = None
        digest = self._decision_digest(
            outcome=outcome,
            reason_codes=reason_codes,
            metrics=metrics,
            objective_key=template.objective_key,
            unlocked_objective_key=unlocked,
            completion_action=completion_action,
            target_stage=target_stage.value if target_stage is not None else None,
            next_chapter_uid=next_chapter_uid,
        )
        return JudgeDecision(
            outcome=outcome,
            reason_codes=reason_codes,
            metrics=metrics,
            objective_key=template.objective_key,
            unlocked_objective_key=unlocked,
            completion_action=completion_action,
            target_stage=target_stage,
            next_chapter_uid=next_chapter_uid,
            digest=digest,
        )

    def _validate_input(
        self,
        template: CoreChapterTemplate,
        final_state: RelationshipState,
        ledger: EvidenceLedger,
        objective_ledger: ObjectiveEventLedger | None,
        *,
        require_turn_limit: bool,
    ) -> None:
        if template.turn_limit != self._rules.turn_limit:
            raise ChapterRuleViolation("template and judge turn limits differ")
        record_count = len(ledger.records)
        if record_count < 1 or record_count > self._rules.turn_limit:
            raise ChapterRuleViolation("judge requires between 1 and turn-limit records")
        if require_turn_limit and record_count != self._rules.turn_limit:
            raise ChapterRuleViolation(
                f"judge requires exactly {self._rules.turn_limit} successful turns"
            )
        if final_state.version != ledger.records[-1].state_version_after:
            raise ChapterRuleViolation("final state version does not match evidence ledger")
        if self._rules.required_objective_keys:
            if objective_ledger is None:
                raise ChapterRuleViolation("target judge requires an objective event ledger")
            if objective_ledger.run_id != ledger.run_id:
                raise ChapterRuleViolation("objective and relationship ledgers differ")
            if objective_ledger.processed_turns != record_count:
                raise ChapterRuleViolation(
                    "objective and relationship ledgers must cover the same turns"
                )
        for expected_turn, record in enumerate(ledger.records, start=1):
            if record.turn_no != expected_turn:
                raise ChapterRuleViolation("evidence turns must be contiguous")
            if record.run_id != ledger.run_id:
                raise ChapterRuleViolation("evidence contains a foreign run_id")

    def _aggregate(
        self,
        final_state: RelationshipState,
        ledger: EvidenceLedger,
        objective_ledger: ObjectiveEventLedger | None,
    ) -> JudgeMetrics:
        positive_records = tuple(record for record in ledger.records if record.positive)
        positive_reasons = sorted(
            {reason for record in positive_records for reason in record.reason_codes}
        )
        terminal_blockers = sorted(final_state.blockers & self._rules.terminal_blockers)
        return JudgeMetrics(
            scores=tuple((axis, final_state.score(axis)) for axis in RelationshipAxis),
            positive_meaningful_turns=len(positive_records),
            distinct_positive_reasons=tuple(positive_reasons),
            flags=tuple(sorted(final_state.flags)),
            objective_keys=(
                tuple(sorted(objective_ledger.objective_keys))
                if objective_ledger is not None
                else ()
            ),
            objective_ledger_digest=(
                objective_ledger.digest if objective_ledger is not None else None
            ),
            terminal_blockers=tuple(terminal_blockers),
        )

    def _qualifies_as_near_miss(
        self, final_state: RelationshipState, metrics: JudgeMetrics
    ) -> bool:
        """Whether a failed run cleared the readiness floors.

        Both branches fail the chapter; this only selects the diagnostic
        `FAIL_*_UNMET` reason codes over the blunt low-engagement ones.
        """
        if metrics.positive_meaningful_turns < (
            self._rules.readiness_minimum_positive_meaningful_turns
        ):
            return False
        if (
            len(metrics.distinct_positive_reasons)
            < self._rules.readiness_minimum_distinct_positive_reasons
        ):
            return False
        if (
            self._rules.chapter_outcome_evaluator_version
            != CHAPTER_OUTCOME_EVALUATOR_VERSION_V1
        ):
            return True
        return any(
            (
                "SHARED_INTEREST_DISCOVERED" in final_state.flags,
                "NEXT_DATE_PROPOSAL_SUPPORTED" in final_state.flags,
                NEXT_DATE_PROPOSED_MUSICAL in metrics.objective_keys,
                NEXT_DATE_ACCEPTED_MUSICAL in metrics.objective_keys,
                final_state.attraction >= self._rules.readiness_attraction_floor,
                final_state.comfort >= self._rules.readiness_comfort_floor,
            )
        )

    def _decision_digest(
        self,
        *,
        outcome: ChapterOutcome,
        reason_codes: tuple[str, ...],
        metrics: JudgeMetrics,
        objective_key: str,
        unlocked_objective_key: str | None,
        completion_action: ChapterCompletionAction,
        target_stage: str | None,
        next_chapter_uid: UUID | None,
    ) -> str:
        payload = {
            "outcome": outcome.value,
            "reason_codes": list(reason_codes),
            "metrics": {
                "scores": [(axis.value, score) for axis, score in metrics.scores],
                "positive_meaningful_turns": metrics.positive_meaningful_turns,
                "distinct_positive_reasons": list(metrics.distinct_positive_reasons),
                "flags": list(metrics.flags),
                "objective_keys": list(metrics.objective_keys),
                "objective_ledger_digest": metrics.objective_ledger_digest,
                "terminal_blockers": list(metrics.terminal_blockers),
            },
            "judge_rule_set_version": self._rules.version,
            "metric_catalog_version": self._rules.metric_catalog_version,
            "objective_key": objective_key,
            "unlocked_objective_key": unlocked_objective_key,
            "completion_action": completion_action.value,
            "target_stage": target_stage,
            "next_chapter_uid": (
                str(next_chapter_uid) if next_chapter_uid is not None else None
            ),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
