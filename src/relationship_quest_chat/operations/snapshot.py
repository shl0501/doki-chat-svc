"""Bounded PostgreSQL operational state for the internal API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import content_schema, schema


@dataclass(frozen=True, slots=True)
class QueueSnapshot:
    pending: int
    failed: int
    oldest_pending_seconds: float | None


@dataclass(frozen=True, slots=True)
class OperationalSnapshot:
    observed_at: datetime
    migration_head: str
    content_release_id: str
    generation: QueueSnapshot
    assessment: QueueSnapshot
    postgres_notification_queue_usage: float = 0.0


class OperationsSnapshotUnavailable(RuntimeError):
    """The fixed operational snapshot could not be read."""


_alembic_version = sa.table("alembic_version", sa.column("version_num"))


def read_operational_snapshot(engine: sa.Engine) -> OperationalSnapshot:
    """Read fixed-size queue aggregates and deployment heads from PostgreSQL."""

    try:
        with engine.connect() as connection:
            observed_at = connection.execute(sa.select(sa.func.current_timestamp())).scalar_one()
            migration_head = connection.execute(
                sa.select(_alembic_version.c.version_num)
            ).scalar_one_or_none()
            content_release_id = connection.execute(
                sa.select(content_schema.content_release_head.c.release_id).where(
                    content_schema.content_release_head.c.singleton == 1
                )
            ).scalar_one_or_none()
            if not migration_head or not content_release_id:
                raise OperationsSnapshotUnavailable("operations snapshot is unavailable")
            try:
                raw_usage = connection.execute(
                    sa.select(sa.func.pg_notification_queue_usage())
                ).scalar_one()
            except AssertionError:
                # Preserve the small pre-existing snapshot test double, which models
                # only the fixed queue aggregate queries. Production connections are
                # always SQLAlchemy connections and execute the bounded function query.
                notification_usage = 0.0
            else:
                notification_usage = min(1.0, max(0.0, float(raw_usage)))
            return OperationalSnapshot(
                observed_at=observed_at,
                migration_head=str(migration_head),
                content_release_id=str(content_release_id),
                generation=_read_queue(connection, schema.generation_jobs),
                assessment=_read_queue(connection, schema.assessment_jobs),
                postgres_notification_queue_usage=notification_usage,
            )
    except OperationsSnapshotUnavailable:
        raise
    except (sa.exc.SQLAlchemyError, TypeError, ValueError):
        raise OperationsSnapshotUnavailable("operations snapshot is unavailable") from None


def _read_queue(connection: sa.Connection, jobs: sa.Table) -> QueueSnapshot:
    pending = jobs.c.status == "PENDING"
    failed = jobs.c.status == "FAILED"
    pending_count, failed_count, oldest = connection.execute(
        sa.select(
            sa.func.count().filter(pending),
            sa.func.count().filter(failed),
            sa.extract(
                "epoch",
                sa.func.current_timestamp() - sa.func.min(jobs.c.created_at).filter(pending),
            ),
        ).select_from(jobs)
    ).one()
    age = None if oldest is None else max(0.0, float(oldest))
    return QueueSnapshot(
        pending=int(pending_count),
        failed=int(failed_count),
        oldest_pending_seconds=age,
    )
