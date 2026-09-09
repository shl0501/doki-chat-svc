"""Bounded PostgreSQL operational state for the internal API."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import content_schema, schema
from relationship_quest_chat.domain.chapter.models import ChapterStatus


@dataclass(frozen=True, slots=True)
class QueueSnapshot:
    pending: int
    failed: int
    oldest_pending_seconds: float | None


@dataclass(frozen=True, slots=True)
class LifecycleSnapshot:
    waiting: int = 0
    unacked: int = 0
    failed: int = 0
    oldest_waiting_seconds: float | None = None
    oldest_unacked_seconds: float | None = None
    oldest_failed_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class OperationalSnapshot:
    observed_at: datetime
    migration_head: str
    content_release_id: str
    generation: QueueSnapshot
    assessment: QueueSnapshot
    lifecycle: LifecycleSnapshot = LifecycleSnapshot()
    generation_worker: int = 0
    generation_inline: int = 0
    generation_retryable_failed: int = 0
    assessment_backlog_depth: int = 0
    assessment_reserved_credits: int = 0
    assessment_unprojected_credits: int = 0
    assessment_oldest_credit_seconds: float | None = None
    assessment_admission_mode: str = "shadow"
    assessment_shadow_rejections: int = 0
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
            raw_usage = connection.execute(
                sa.select(sa.func.pg_notification_queue_usage())
            ).scalar_one()
            try:
                notification_usage = float(raw_usage)
            except (OverflowError, TypeError, ValueError):
                raise ValueError("invalid notification queue usage") from None
            if not math.isfinite(notification_usage):
                raise ValueError("invalid notification queue usage")
            notification_usage = min(1.0, max(0.0, notification_usage))
            return OperationalSnapshot(
                observed_at=observed_at,
                migration_head=str(migration_head),
                content_release_id=str(content_release_id),
                generation=_read_queue(connection, schema.generation_jobs),
                assessment=_read_queue(connection, schema.assessment_jobs),
                lifecycle=_read_lifecycle(connection),
                assessment_backlog_depth=_read_assessment_backlog(connection),
                **_read_admission(connection),
                **_read_generation_modes(connection),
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


def _age_or_none(value) -> float | None:
    return None if value is None else max(0.0, float(value))


def _read_lifecycle(connection: sa.Connection) -> LifecycleSnapshot:
    commands = schema.lifecycle_commands
    waiting = commands.c.state.in_(["PENDING", "WAITING_ASSESSMENT"])
    unacked = sa.and_(commands.c.state == "SUCCEEDED", commands.c.acked_at.is_(None))
    failed = commands.c.state == "FAILED"
    row = connection.execute(
        sa.select(
            sa.func.count().filter(waiting),
            sa.func.count().filter(unacked),
            sa.func.count().filter(failed),
            sa.extract(
                "epoch",
                sa.func.current_timestamp() - sa.func.min(commands.c.created_at).filter(waiting),
            ),
            sa.extract(
                "epoch",
                sa.func.current_timestamp() - sa.func.min(commands.c.completed_at).filter(unacked),
            ),
            sa.extract(
                "epoch",
                sa.func.current_timestamp() - sa.func.min(commands.c.updated_at).filter(failed),
            ),
        ).select_from(commands)
    ).one()
    return LifecycleSnapshot(
        waiting=int(row[0]),
        unacked=int(row[1]),
        failed=int(row[2]),
        oldest_waiting_seconds=_age_or_none(row[3]),
        oldest_unacked_seconds=_age_or_none(row[4]),
        oldest_failed_seconds=_age_or_none(row[5]),
    )


def _read_generation_modes(connection: sa.Connection) -> dict[str, int]:
    jobs = schema.generation_jobs
    worker, inline, retryable = connection.execute(
        sa.select(
            sa.func.count().filter(jobs.c.execution_mode == "worker"),
            sa.func.count().filter(jobs.c.execution_mode == "inline"),
            sa.func.count().filter(
                sa.and_(jobs.c.status == "FAILED", jobs.c.last_error_retryable.is_(True))
            ),
        ).select_from(jobs)
    ).one()
    return {
        "generation_worker": int(worker),
        "generation_inline": int(inline),
        "generation_retryable_failed": int(retryable),
    }


def _read_assessment_backlog(connection: sa.Connection) -> int:
    jobs = schema.assessment_jobs
    runs = schema.chapter_runs
    return int(
        connection.execute(
            sa.select(sa.func.count())
            .select_from(jobs.join(runs, runs.c.id == jobs.c.run_id))
            .where(
                jobs.c.turn_no > runs.c.assessed_through_turn,
                runs.c.status != ChapterStatus.ABANDONED.value,
            )
        ).scalar_one()
    )


def _read_admission(connection):
    credits = schema.assessment_admission_credits
    policy = schema.assessment_admission_policy
    reserved, unprojected, oldest, mode, rejected = connection.execute(
        sa.select(
            sa.func.count().filter(credits.c.state == "RESERVED"),
            sa.func.count().filter(credits.c.state == "ASSESSMENT"),
            sa.extract("epoch", sa.func.current_timestamp() - sa.func.min(credits.c.created_at)),
            sa.func.coalesce(
                sa.select(policy.c.mode).where(policy.c.id == 1).scalar_subquery(), "shadow"
            ),
            sa.func.coalesce(
                sa.select(policy.c.shadow_rejected).where(policy.c.id == 1).scalar_subquery(), 0
            ),
        ).where(credits.c.state != "RELEASED")
    ).one()
    return {
        "assessment_reserved_credits": int(reserved),
        "assessment_unprojected_credits": int(unprojected),
        "assessment_oldest_credit_seconds": max(0.0, float(oldest)) if oldest is not None else None,
        "assessment_admission_mode": str(mode),
        "assessment_shadow_rejections": int(rejected),
    }
