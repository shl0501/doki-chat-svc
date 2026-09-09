"""Scalar selection and transaction-owned CAS primitives for the C3 rollout.

The selection deliberately spans pinned releases, like the legacy owner planner.
The requested release determines the caller's chapter requirements, not ownership
of historical calls. Activation and backfill are separate from these primitives.
"""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.content_schema import chapter_versions
from relationship_quest_chat.domain.session_selection import SessionRunMetadata, SessionSelection
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError


def select_session(
    conn: sa.Connection, owner: str, character_uid: UUID, chapter_uid: UUID, release_id: str
) -> SessionSelection:
    runs, pins, settlements, heads = (
        schema.chapter_runs,
        schema.run_content_snapshots,
        schema.settlements,
        schema.session_heads,
    )
    version = (
        sa.select(heads.c.version)
        .where(heads.c.user_id == owner, heads.c.character_uid == character_uid)
        .scalar_subquery()
    )
    rows = conn.execute(
        sa.select(
            runs.c.id,
            runs.c.chapter_uid,
            runs.c.content_release_id,
            runs.c.carryover_from_run_id,
            runs.c.status,
            runs.c.state_version,
            runs.c.current_turn_no,
            chapter_versions.c.turn_limit,
            settlements.c.outcome,
            version.label("head_version"),
        )
        .select_from(
            runs.join(pins, pins.c.run_id == runs.c.id)
            .join(chapter_versions, chapter_versions.c.id == pins.c.chapter_version_id)
            .outerjoin(settlements, settlements.c.run_id == runs.c.id)
        )
        .where(runs.c.user_id == owner, runs.c.character_uid == character_uid)
        .order_by(runs.c.started_at, runs.c.id)
    ).all()
    metadata = tuple(
        SessionRunMetadata(
            run_id=row.id,
            chapter_uid=row.chapter_uid,
            release_id=row.content_release_id,
            predecessor_id=row.carryover_from_run_id,
            status=row.status,
            is_free_chat=row.turn_limit is None,
            has_archive=(
                row.outcome == "PASS" and row.status == "COMPLETED"
                if row.turn_limit is not None
                else row.status == "COMPLETED" and row.current_turn_no > 0
            ),
            passed=row.outcome == "PASS",
            state_version=row.state_version,
            used_turns=row.current_turn_no,
        )
        for row in rows
    )
    active = tuple(run.run_id for run in metadata if run.status in ("ACTIVE", "RESOLVING"))
    if len(active) > 1:
        raise ChapterRepositoryError("multiple active runs require session head reconciliation")
    latest_pass = {}
    for run in metadata:
        if run.passed:
            latest_pass[run.chapter_uid] = run.run_id
    archived = tuple(run.run_id for run in metadata if run.has_archive)
    return SessionSelection(
        active[0] if active else None,
        archived[-1] if archived else None,
        tuple(latest_pass.values()),
        rows[0].head_version if rows else None,
        metadata,
    )


def compare_and_swap(
    conn: sa.Connection,
    owner: str,
    character_uid: UUID,
    *,
    expected_version: int | None,
    active_run_id: str | None,
    lineage_tail_id: str | None,
) -> int | None:
    """Return the new version, or None for a stale writer, in caller transaction."""
    table = schema.session_heads
    values = dict(active_run_id=active_run_id, lineage_tail_id=lineage_tail_id)
    if expected_version is None:
        statement = (
            insert(table)
            .values(user_id=owner, character_uid=character_uid, version=1, **values)
            .on_conflict_do_nothing()
        )
    else:
        statement = (
            sa.update(table)
            .where(
                table.c.user_id == owner,
                table.c.character_uid == character_uid,
                table.c.version == expected_version,
            )
            .values(version=expected_version + 1, **values)
        )
    return conn.execute(statement.returning(table.c.version)).scalar_one_or_none()


def backfill_page(
    conn: sa.Connection,
    *,
    after: tuple[str, UUID] | None = None,
    limit: int = 100,
) -> tuple[tuple[str, UUID], ...]:
    """Initialize one keyset page, returning owner keys as a restart cursor.

    Caller commits the page before persisting its last key. Replaying a committed
    page does not replace existing heads or advance their CAS versions. This is
    an initialization primitive, not permission to activate the metadata planner:
    legacy writers do not maintain heads until the C3 atomic-writer rollout.
    """
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    if not 1 <= limit <= 1000:
        raise ValueError("session head backfill page size must be between 1 and 1000")
    runs = schema.chapter_runs
    statement = sa.select(runs.c.user_id, runs.c.character_uid).distinct()
    if after is not None:
        statement = statement.where(sa.tuple_(runs.c.user_id, runs.c.character_uid) > after)
    owners = conn.execute(
        statement.order_by(runs.c.user_id, runs.c.character_uid).limit(limit)
    ).all()
    for owner, character_uid in owners:
        PostgresChapterRunRepository._lock_session_owner(conn, owner, character_uid)
        latest = conn.execute(
            sa.select(runs.c.chapter_uid, runs.c.content_release_id)
            .where(runs.c.user_id == owner, runs.c.character_uid == character_uid)
            .order_by(runs.c.started_at.desc(), runs.c.id.desc())
            .limit(1)
        ).one_or_none()
        if latest is None:
            continue
        selection = select_session(
            conn, owner, character_uid, latest.chapter_uid, latest.content_release_id
        )
        if selection.version is None:
            compare_and_swap(
                conn,
                owner,
                character_uid,
                expected_version=None,
                active_run_id=selection.active_run_id,
                lineage_tail_id=selection.lineage_tail_id,
            )
    return tuple((owner, character_uid) for owner, character_uid in owners)
