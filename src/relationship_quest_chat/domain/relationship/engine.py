from __future__ import annotations

import hashlib
import json

from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import (
    AppliedImpact,
    CoreTurnProposal,
    Direction,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    RelationshipTransition,
    TurnEvidenceRecord,
)
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

_MAGNITUDE_RANK = {
    Magnitude.NO_CHANGE: 0,
    Magnitude.SMALL: 1,
    Magnitude.MEDIUM: 2,
    Magnitude.LARGE: 3,
}


class RelationshipEngine:
    """Pure, deterministic relationship-state transition function."""

    def __init__(self, rules: RelationshipRuleSet | None = None) -> None:
        self._rules = rules or RelationshipRuleSet.bootstrap()

    def apply(
        self,
        *,
        run_id: str,
        turn_no: int,
        state: RelationshipState,
        proposal: CoreTurnProposal,
    ) -> RelationshipTransition:
        if not run_id.strip():
            raise RelationshipRuleViolation("run_id must not be empty")
        if turn_no <= 0:
            raise RelationshipRuleViolation("turn_no must be positive")

        applied = tuple(self._apply_impact(state, impact) for impact in proposal.impacts)
        applied = self._enforce_axis_caps(applied)
        scores = {axis: state.score(axis) for axis in RelationshipAxis}
        for impact in applied:
            scores[impact.axis] = max(0, min(100, scores[impact.axis] + impact.delta))

        turn_reasons = frozenset(impact.reason_code for impact in applied)
        flags_added = self._accepted_flags(proposal, applied) - state.flags
        blockers_added = self._accepted_blockers(state, proposal, turn_reasons) - state.blockers
        has_evidence = any(impact.delta != 0 for impact in applied) or bool(
            flags_added or blockers_added
        )
        meaningful = proposal.meaningful and has_evidence
        positive = meaningful and sum(impact.delta for impact in applied) > 0 and not blockers_added
        recent = (*state.recent_turn_reasons, turn_reasons)[-self._rules.recent_turn_window :]
        after = state.with_scores(
            scores,
            flags=state.flags | flags_added,
            blockers=state.blockers | blockers_added,
            recent_turn_reasons=recent,
            version=state.version + 1,
        )
        evidence = TurnEvidenceRecord(
            run_id=run_id,
            turn_no=turn_no,
            rule_set_version=self._rules.version,
            proposal_digest=self._proposal_digest(proposal),
            applied_impacts=applied,
            reason_codes=turn_reasons,
            flags_added=flags_added,
            blockers_added=blockers_added,
            meaningful=meaningful,
            positive=positive,
            state_version_before=state.version,
            state_version_after=after.version,
        )
        return RelationshipTransition(before=state, after=after, evidence=evidence)

    def _apply_impact(self, state: RelationshipState, proposal: object) -> AppliedImpact:
        from relationship_quest_chat.domain.relationship.models import ImpactProposal

        if not isinstance(proposal, ImpactProposal):
            raise RelationshipRuleViolation("impacts must contain ImpactProposal values")
        rule = self._rules.reason(proposal.reason_code)
        if proposal.axis not in rule.allowed_axes:
            raise RelationshipRuleViolation(
                f"reason {proposal.reason_code} is not allowed for {proposal.axis.value}"
            )
        if proposal.direction is Direction.UP and rule.polarity is not ReasonPolarity.POSITIVE:
            raise RelationshipRuleViolation("negative reason cannot increase a relationship axis")
        if proposal.direction is Direction.DOWN and rule.polarity is not ReasonPolarity.NEGATIVE:
            raise RelationshipRuleViolation("positive reason cannot decrease a relationship axis")
        if (
            proposal.direction is Direction.NO_CHANGE
            and proposal.magnitude is not Magnitude.NO_CHANGE
        ):
            raise RelationshipRuleViolation("NO_CHANGE direction requires NO_CHANGE magnitude")
        if (
            proposal.direction is not Direction.NO_CHANGE
            and proposal.magnitude is Magnitude.NO_CHANGE
        ):
            raise RelationshipRuleViolation("changing direction requires a non-zero magnitude")

        applied_magnitude = min(
            proposal.magnitude,
            rule.max_magnitude,
            key=_MAGNITUDE_RANK.__getitem__,
        )
        previous_occurrences = sum(
            proposal.reason_code in reasons for reasons in state.recent_turn_reasons
        )
        novelty = self._rules.novelty_basis_points(previous_occurrences)
        weighted_delta = (
            self._rules.magnitude_delta(applied_magnitude) * rule.weight_basis_points // 10_000
        )
        unsigned_delta = weighted_delta * novelty // 10_000
        direction_sign = -1 if proposal.direction is Direction.DOWN else 1
        delta = unsigned_delta * direction_sign
        return AppliedImpact(
            axis=proposal.axis,
            direction=proposal.direction,
            requested_magnitude=proposal.magnitude,
            applied_magnitude=applied_magnitude,
            reason_code=proposal.reason_code,
            evidence=proposal.evidence,
            novelty_basis_points=novelty,
            delta=delta,
        )

    def _enforce_axis_caps(self, impacts: tuple[AppliedImpact, ...]) -> tuple[AppliedImpact, ...]:
        consumed = {axis: 0 for axis in RelationshipAxis}
        capped: list[AppliedImpact] = []
        for impact in impacts:
            remaining = max(0, self._rules.per_axis_turn_cap - abs(consumed[impact.axis]))
            delta = max(-remaining, min(remaining, impact.delta))
            consumed[impact.axis] += delta
            if delta == impact.delta:
                capped.append(impact)
            else:
                capped.append(
                    AppliedImpact(
                        axis=impact.axis,
                        direction=impact.direction,
                        requested_magnitude=impact.requested_magnitude,
                        applied_magnitude=impact.applied_magnitude,
                        reason_code=impact.reason_code,
                        evidence=impact.evidence,
                        novelty_basis_points=impact.novelty_basis_points,
                        delta=delta,
                    )
                )
        return tuple(capped)

    @staticmethod
    def _accepted_flags(
        proposal: CoreTurnProposal, impacts: tuple[AppliedImpact, ...]
    ) -> frozenset[str]:
        positive_reasons = {
            impact.reason_code for impact in impacts if impact.direction is Direction.UP
        }
        accepted: set[str] = set()
        if (
            "SHARED_INTEREST_DISCOVERED" in proposal.flag_candidates
            and "SHARED_INTEREST" in positive_reasons
        ):
            accepted.add("SHARED_INTEREST_DISCOVERED")
        if (
            "NEXT_DATE_PROPOSAL_SUPPORTED" in proposal.flag_candidates
            and "THOUGHTFUL_PROPOSAL" in positive_reasons
        ):
            accepted.add("NEXT_DATE_PROPOSAL_SUPPORTED")
        return frozenset(accepted)

    @staticmethod
    def _accepted_blockers(
        state: RelationshipState,
        proposal: CoreTurnProposal,
        turn_reasons: frozenset[str],
    ) -> frozenset[str]:
        accepted: set[str] = set()
        negative_present = "PRESSURE_OR_HOSTILITY" in turn_reasons
        if negative_present and "BOUNDARY_VIOLATION" in proposal.blocker_candidates:
            accepted.add("BOUNDARY_VIOLATION")
        if negative_present and "HOSTILITY_UNRESOLVED" in proposal.blocker_candidates:
            accepted.add("HOSTILITY_UNRESOLVED")
        recent = (*state.recent_turn_reasons[-4:], turn_reasons)
        pressure_count = sum("PRESSURE_OR_HOSTILITY" in reasons for reasons in recent)
        if pressure_count >= 3:
            accepted.add("REPEATED_PRESSURE")
        return frozenset(accepted)

    @staticmethod
    def _proposal_digest(proposal: CoreTurnProposal) -> str:
        payload = {
            "dialogue": proposal.dialogue,
            "impacts": [
                {
                    "axis": impact.axis.value,
                    "direction": impact.direction.value,
                    "evidence": impact.evidence,
                    "magnitude": impact.magnitude.value,
                    "reason_code": impact.reason_code,
                }
                for impact in proposal.impacts
            ],
            "flag_candidates": sorted(proposal.flag_candidates),
            "blocker_candidates": sorted(proposal.blocker_candidates),
            "objective_event_candidates": [
                {
                    "activity": candidate.activity.value,
                    "act": candidate.act.value,
                    "actor": candidate.actor.value,
                    "evidence": candidate.evidence,
                }
                for candidate in proposal.objective_event_candidates
            ],
            "meaningful": proposal.meaningful,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
