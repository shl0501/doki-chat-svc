"""Project canonical assessments using indexed append boundaries and pending turns."""

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.chapter_serde import (
    relationship_records_to_rows,
    topic_records_to_rows,
    turn_assessment_from_payload,
    turn_assessment_to_payload,
)
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.run_execution import load_execution
from relationship_quest_chat.domain.assessment_projection import (
    AssessmentProjectionState,
    project_assessed_turn,
)
from relationship_quest_chat.domain.chapter.snapshot import DialogueTurn
from relationship_quest_chat.domain.relationship.evidence import EvidenceAppendBoundary
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ConflictingAssessment,
    validate_assessment_result_contract,
)


def project_locked(repository, conn, header):
    """Caller holds aggregate and run locks; canonical ledgers remain append-only."""
    execution = load_execution(conn, header.run_id, header.user_id)
    cursor = execution.assessed_through_turn
    content = repository._pinned_content(header, conn)
    pin = content.chapter.prompt_bundle.assessment
    if pin is None:
        raise ChapterRepositoryError("run has no assessment contract")
    aggregate = execution.aggregate
    events = schema.relationship_events
    boundary_rows = (
        conn.execute(
            sa.select(events.c.turn_no, events.c.payload).where(
                events.c.run_id == header.run_id,
                events.c.seq == 0,
                events.c.turn_no.in_((1, cursor)),
            )
        ).all()
        if cursor
        else ()
    )
    boundaries = {row.turn_no: row.payload for row in boundary_rows}
    if cursor and (1 not in boundaries or cursor not in boundaries):
        raise ChapterRepositoryError("projection evidence boundary is missing")
    first, last = boundaries.get(1), boundaries.get(cursor)
    if last and last["ruleSetVersion"] != first["ruleSetVersion"]:
        raise ChapterRepositoryError("projection evidence boundary mixes rule sets")
    if last and int(last["stateVersionAfter"]) != cursor:
        raise ChapterRepositoryError("projection evidence cursor differs from aggregate")
    boundary = EvidenceAppendBoundary(
        header.run_id,
        cursor,
        int(last["stateVersionAfter"]) if last else None,
        first["ruleSetVersion"] if first else None,
    )
    state = AssessmentProjectionState(
        run_id=header.run_id,
        relationship=RelationshipState(
            stage=content.chapter.definition.initial_state.stage,
            familiarity=aggregate.familiarity,
            trust=aggregate.trust,
            comfort=aggregate.comfort,
            attraction=aggregate.attraction,
            flags=aggregate.flags,
            blockers=aggregate.blockers,
            recent_turn_reasons=aggregate.recent_turn_reasons,
            version=cursor,
        ),
        evidence_boundary=boundary,
        topic_cursor=cursor,
        objective_cursor=cursor,
        meaningful_count=aggregate.meaningful_count,
        distinct_positive_reasons=frozenset(aggregate.distinct_positive_reasons),
    )
    raw_rows = (
        conn.execute(
            sa.select(schema.assessment_results)
            .where(
                schema.assessment_results.c.run_id == header.run_id,
                schema.assessment_results.c.turn_no > cursor,
            )
            .order_by(schema.assessment_results.c.turn_no)
        )
        .mappings()
        .all()
    )
    results = tuple(repository._stored_assessment_result(row) for row in raw_rows)
    turns = schema.dialogue_turns
    dialogue = {
        row.turn_no: DialogueTurn(row.turn_no, row.user_message, row.character_dialogue)
        for row in conn.execute(
            sa.select(
                turns.c.turn_no,
                turns.c.user_message,
                turns.c.character_dialogue,
            )
            .where(
                turns.c.run_id == header.run_id, turns.c.route == "NORMAL", turns.c.turn_no > cursor
            )
            .order_by(turns.c.turn_no)
        )
    }
    submissions = schema.turn_assessments
    canonical = {
        row.turn_no: turn_assessment_from_payload(row.payload)
        for row in conn.execute(
            sa.select(submissions.c.turn_no, submissions.c.payload).where(
                submissions.c.run_id == header.run_id,
                submissions.c.turn_no > cursor,
            )
        )
    }
    by_turn = dict(canonical)
    raw_by_turn = {}
    for result in results:
        validate_assessment_result_contract(
            result=result,
            character_uid=header.character_uid,
            chapter_uid=header.chapter_uid,
            content=content,
            assessor_version=pin.prompt_version,
            has_dialogue=result.turn_no in dialogue,
        )
        if result.turn_no in canonical and canonical[result.turn_no] != result.assessment:
            raise ConflictingAssessment(
                f"durable assessment conflicts with canonical turn {result.turn_no}"
            )
        existing = raw_by_turn.get(result.turn_no)
        if existing is not None and existing != result:
            raise ConflictingAssessment(
                f"multiple durable assessment results conflict for turn {result.turn_no}"
            )
        raw_by_turn[result.turn_no] = result
        by_turn[result.turn_no] = result.assessment
    from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation

    try:
        rules = RelationshipRuleSet.for_version(pin.relationship_rule_set_version)
    except RelationshipRuleViolation as exc:
        raise ChapterRepositoryError("run pins an unsupported relationship rule set") from exc
    allowed = frozenset(item.candidate_id for item in content.chapter.assets.activity_candidates)
    plan = {
        name: []
        for name in (
            "dialogue_turns",
            "turn_assessments",
            "relationship_events",
            "topic_events",
            "objective_events",
        )
    }
    while state.assessed_through_turn + 1 in by_turn:
        turn_no = state.assessed_through_turn + 1
        if turn_no not in dialogue:
            raise ChapterRepositoryError("canonical assessment has no committed dialogue turn")
        assessment = by_turn[turn_no]
        delta = project_assessed_turn(
            state,
            turn=dialogue[turn_no],
            assessment=assessment,
            relationship_rules=rules,
            allowed_candidate_ids=allowed,
        )
        state = delta.state
        if turn_no not in canonical:
            plan["turn_assessments"].append(
                {
                    "turn_no": turn_no,
                    "payload": turn_assessment_to_payload(assessment),
                }
            )
        plan["relationship_events"].extend(relationship_records_to_rows((delta.evidence,)))
        plan["topic_events"].extend(topic_records_to_rows(delta.topic_records))
        # Normal assessment projection validates objective inputs but emits no acts.
        if delta.objective_records:
            raise ChapterRepositoryError("normal assessment unexpectedly emitted objective acts")
    relationship = state.relationship
    conn.execute(
        sa.update(schema.chapter_run_aggregate)
        .where(
            schema.chapter_run_aggregate.c.run_id == header.run_id,
        )
        .values(
            familiarity=relationship.familiarity,
            trust=relationship.trust,
            comfort=relationship.comfort,
            attraction=relationship.attraction,
            meaningful_count=state.meaningful_count,
            distinct_positive_reasons=sorted(state.distinct_positive_reasons),
            flags=sorted(relationship.flags),
            blockers=sorted(relationship.blockers),
            recent_turn_reasons=[sorted(item) for item in relationship.recent_turn_reasons],
            assessed_through_turn=state.assessed_through_turn,
            updated_at=sa.func.now(),
        )
    )
    repository._append(conn, header.run_id, plan, assessor_version=pin.prompt_version)
    conn.execute(
        sa.update(schema.chapter_runs)
        .where(
            schema.chapter_runs.c.id == header.run_id,
        )
        .values(assessed_through_turn=state.assessed_through_turn)
    )
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        finish_assessments,
    )

    finish_assessments(conn, header.run_id, state.assessed_through_turn)
    return cursor, state.assessed_through_turn, results
