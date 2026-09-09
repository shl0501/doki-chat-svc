"""Read current execution aggregates and cursor in one database snapshot."""

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.content_schema import chapter_versions
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.domain.run_execution import RunAggregateState, RunExecutionState
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError, UnknownRun


def load_execution(conn: sa.Connection, run_id: str, user_id: str) -> RunExecutionState:
    runs, pins, aggregate, commands = (
        schema.chapter_runs,
        schema.run_content_snapshots,
        schema.chapter_run_aggregate,
        schema.lifecycle_commands,
    )
    row = conn.execute(
        sa.select(
            runs.c.id,
            runs.c.user_id,
            runs.c.character_uid,
            runs.c.chapter_uid,
            runs.c.state_version,
            sa.func.coalesce(runs.c.control_version, runs.c.state_version).label("control_version"),
            runs.c.status,
            runs.c.meeting_context,
            runs.c.background,
            runs.c.user_display_name,
            runs.c.opening_dialogue,
            runs.c.carryover_from_run_id,
            runs.c.current_turn_no,
            runs.c.assessed_through_turn,
            chapter_versions.c.turn_limit,
            commands.c.operation_id,
            commands.c.cutoff_turn,
            pins.c.release_id,
            pins.c.character_version_id,
            pins.c.chapter_version_id,
            pins.c.generation_profile_version_id,
            aggregate.c.familiarity,
            aggregate.c.trust,
            aggregate.c.comfort,
            aggregate.c.attraction,
            aggregate.c.meaningful_count,
            aggregate.c.distinct_positive_reasons,
            aggregate.c.flags,
            aggregate.c.blockers,
            aggregate.c.recent_turn_reasons,
            aggregate.c.assessed_through_turn.label("aggregate_cursor"),
        )
        .select_from(
            runs.join(pins, pins.c.run_id == runs.c.id)
            .join(chapter_versions, chapter_versions.c.id == pins.c.chapter_version_id)
            .join(aggregate, aggregate.c.run_id == runs.c.id)
            .outerjoin(commands, commands.c.run_id == runs.c.id)
        )
        .where(runs.c.id == run_id, runs.c.user_id == user_id)
    ).one_or_none()
    if row is None:
        raise UnknownRun(f"unknown run: {run_id}")
    if row.aggregate_cursor != row.assessed_through_turn:
        raise ChapterRepositoryError("execution aggregate cursor differs from run cursor")
    return RunExecutionState(
        run_id=row.id,
        owner_id=row.user_id,
        character_uid=row.character_uid,
        chapter_uid=row.chapter_uid,
        state_version=row.state_version,
        control_version=row.control_version,
        status=ChapterStatus(row.status),
        used_turns=row.current_turn_no,
        assessed_through_turn=row.assessed_through_turn,
        turn_limit=row.turn_limit,
        admission_closed=row.status != "ACTIVE"
        or row.operation_id is not None
        or (row.turn_limit is not None and row.current_turn_no >= row.turn_limit),
        cutoff_turn=row.cutoff_turn,
        content_ref=AggregateVersionRef(
            row.release_id,
            row.character_version_id,
            row.chapter_version_id,
            row.generation_profile_version_id,
        ),
        meeting_context=row.meeting_context,
        background=row.background,
        user_display_name=row.user_display_name,
        opening_dialogue=row.opening_dialogue,
        carryover_from_run_id=row.carryover_from_run_id,
        aggregate=RunAggregateState(
            row.familiarity,
            row.trust,
            row.comfort,
            row.attraction,
            row.meaningful_count,
            tuple(row.distinct_positive_reasons),
            frozenset(row.flags),
            frozenset(row.blockers),
            tuple(frozenset(reasons) for reasons in row.recent_turn_reasons),
            row.aggregate_cursor,
        ),
    )
