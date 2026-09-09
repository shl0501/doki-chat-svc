"""Owner-filtered control state from a single PostgreSQL statement snapshot.

The wire state version is a dedicated control version. Cursor projection advances
it without invalidating an in-flight generation CAS snapshot.
"""

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.content_schema import chapter_versions
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.domain.run_control import RunControlState
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun


def read_run_control(conn: sa.Connection, run_id: str, user_id: str) -> RunControlState:
    runs, pins, commands = (
        schema.chapter_runs,
        schema.run_content_snapshots,
        schema.lifecycle_commands,
    )
    row = conn.execute(
        sa.select(
            runs.c.id,
            runs.c.user_id,
            runs.c.character_uid,
            runs.c.chapter_uid,
            sa.func.coalesce(runs.c.control_version, runs.c.state_version).label("state_version"),
            runs.c.status,
            runs.c.current_turn_no,
            runs.c.assessed_through_turn,
            chapter_versions.c.turn_limit,
            commands.c.operation_id,
            commands.c.cutoff_turn,
            pins.c.release_id,
            pins.c.character_version_id,
            pins.c.chapter_version_id,
            pins.c.generation_profile_version_id,
        )
        .select_from(
            runs.join(pins, pins.c.run_id == runs.c.id)
            .join(chapter_versions, chapter_versions.c.id == pins.c.chapter_version_id)
            .outerjoin(commands, commands.c.run_id == runs.c.id)
        )
        .where(runs.c.id == run_id, runs.c.user_id == user_id)
    ).one_or_none()
    if row is None:
        raise UnknownRun(f"unknown run: {run_id}")
    used = max(row.current_turn_no, 0)
    return RunControlState(
        run_id=row.id,
        owner_id=row.user_id,
        character_uid=row.character_uid,
        chapter_uid=row.chapter_uid,
        state_version=row.state_version,
        admission_closed=(
            row.status != ChapterStatus.ACTIVE.value
            or row.operation_id is not None
            or (row.turn_limit is not None and used >= row.turn_limit)
        ),
        status=ChapterStatus(row.status),
        turn_limit=row.turn_limit,
        used_turns=used,
        assessed_through_turn=row.assessed_through_turn,
        cutoff_turn=row.cutoff_turn,
        content_ref=AggregateVersionRef(
            release_id=row.release_id,
            character_version_id=row.character_version_id,
            chapter_version_id=row.chapter_version_id,
            generation_profile_version_id=row.generation_profile_version_id,
        ),
    )
