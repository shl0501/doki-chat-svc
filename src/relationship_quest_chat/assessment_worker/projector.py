"""Pure ordered projection of durable assessment results."""

from __future__ import annotations

from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.domain.chapter.snapshot import ChapterSnapshot
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ConflictingAssessment,
    PersistedRun,
    StoredAssessmentResult,
    validate_stored_assessment_result,
)


def project_assessment_results(
    persisted: PersistedRun,
    results: tuple[StoredAssessmentResult, ...],
) -> ChapterSnapshot:
    """Apply only raw results reachable from the current contiguous cursor."""

    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    if assessment_pin is None:
        raise ChapterRepositoryError("run has no assessment contract")
    try:
        relationship_rules = RelationshipRuleSet.for_version(
            assessment_pin.relationship_rule_set_version
        )
    except RelationshipRuleViolation as exc:
        raise ChapterRepositoryError("run pins an unsupported relationship rule set") from exc

    by_turn: dict[int, StoredAssessmentResult] = {}
    canonical_by_turn = {
        item.turn_no: item.assessment
        for item in persisted.snapshot.assessment_submissions
    }
    for result in results:
        validate_stored_assessment_result(persisted, result)
        canonical = canonical_by_turn.get(result.turn_no)
        if canonical is not None and canonical != result.assessment:
            raise ConflictingAssessment(
                f"durable assessment conflicts with canonical turn {result.turn_no}"
            )
        existing = by_turn.get(result.turn_no)
        if existing is not None and existing != result:
            raise ConflictingAssessment(
                f"multiple durable assessment results conflict for turn {result.turn_no}"
            )
        by_turn[result.turn_no] = result

    snapshot = persisted.snapshot
    runtime = ChapterRuntime()
    for turn_no in range(snapshot.assessed_through_turn + 1, len(snapshot.dialogue_turns) + 1):
        result = by_turn.get(turn_no)
        if result is None:
            # A legacy writer may already have put a later assessment in the canonical
            # submission set. Runtime projection reaches it after the preceding raw
            # result is submitted, so it does not need a duplicate raw row.
            if any(item.turn_no == turn_no for item in snapshot.assessment_submissions):
                continue
            break
        try:
            snapshot = runtime.submit_assessment(
                snapshot,
                turn_no=turn_no,
                assessment=result.assessment,
                relationship_rules=relationship_rules,
            )
        except ChapterRuntimeViolation as exc:
            raise ConflictingAssessment(
                f"durable assessment conflicts with canonical turn {turn_no}"
            ) from exc
    return snapshot


__all__ = ["project_assessment_results"]
