"""Projection of committed turns from an explicit canonical append boundary.

This state is not a ledger and cannot supply a digest or settlement evidence. The
append-only canonical record source remains responsible for those operations.
"""

from dataclasses import dataclass, replace

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.snapshot import DialogueTurn
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    OBJECTIVE_EVENT_RULE_SET_VERSION,
    ObjectiveEventRecord,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceAppendBoundary
from relationship_quest_chat.domain.relationship.models import RelationshipState, TurnEvidenceRecord
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.engine import TopicEventEngine
from relationship_quest_chat.domain.topic.models import (
    TOPIC_EVENT_RULE_SET_VERSION,
    TopicEventRecord,
)


@dataclass(frozen=True, slots=True)
class AssessmentProjectionState:
    run_id: str
    relationship: RelationshipState
    evidence_boundary: EvidenceAppendBoundary
    topic_cursor: int
    objective_cursor: int
    meaningful_count: int
    distinct_positive_reasons: frozenset[str]
    topic_rule_set_version: str = TOPIC_EVENT_RULE_SET_VERSION
    objective_rule_set_version: str = OBJECTIVE_EVENT_RULE_SET_VERSION

    @property
    def assessed_through_turn(self) -> int:
        return self.evidence_boundary.record_count


@dataclass(frozen=True, slots=True)
class AssessmentTurnDelta:
    state: AssessmentProjectionState
    evidence: TurnEvidenceRecord
    topic_records: tuple[TopicEventRecord, ...]
    objective_records: tuple[ObjectiveEventRecord, ...]


def project_assessed_turn(
    state: AssessmentProjectionState,
    *,
    turn: DialogueTurn,
    assessment: TurnAssessment,
    relationship_rules: RelationshipRuleSet,
    allowed_candidate_ids: frozenset[str],
) -> AssessmentTurnDelta:
    transition = RelationshipEngine(relationship_rules).apply(
        run_id=state.run_id,
        turn_no=turn.turn_no,
        state=state.relationship,
        proposal=assessment.relationship_proposal(dialogue=turn.character_dialogue),
    )
    evidence = replace(transition.evidence, affinity_points=assessment.affinity_points)
    boundary = state.evidence_boundary.append(evidence)
    topic_records = TopicEventEngine().project_records(
        run_id=state.run_id,
        turn_no=turn.turn_no,
        ledger_run_id=state.run_id,
        processed_turns=state.topic_cursor,
        rule_set_version=state.topic_rule_set_version,
        candidates=assessment.topic_event_candidates,
        character_dialogue=turn.character_dialogue,
        user_message=turn.user_message,
        allowed_candidate_ids=allowed_candidate_ids,
    )
    objective_records = ObjectiveEventEngine().project_records(
        run_id=state.run_id,
        turn_no=turn.turn_no,
        ledger_run_id=state.run_id,
        processed_turns=state.objective_cursor,
        rule_set_version=state.objective_rule_set_version,
        candidates=(),
        user_message=turn.user_message,
        character_dialogue=turn.character_dialogue,
    )
    return AssessmentTurnDelta(
        state=replace(
            state,
            relationship=transition.after,
            evidence_boundary=boundary,
            topic_cursor=turn.turn_no,
            objective_cursor=turn.turn_no,
            meaningful_count=state.meaningful_count + int(evidence.meaningful),
            distinct_positive_reasons=state.distinct_positive_reasons.union(
                evidence.reason_codes if evidence.positive else ()
            ),
        ),
        evidence=evidence,
        topic_records=topic_records,
        objective_records=objective_records,
    )
