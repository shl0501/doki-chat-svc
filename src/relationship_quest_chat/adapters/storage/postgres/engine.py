"""Shared PostgreSQL engine construction for every chat-svc process role."""

from __future__ import annotations

import logging
import time

import sqlalchemy as sa
from sqlalchemy.pool import QueuePool

from relationship_quest_chat.config import DatabaseRole, RuntimeSettings, SettingsError
from relationship_quest_chat.operations.events import emit_operational_event

_LOGGER = logging.getLogger(__name__)


class ObservedQueuePool(QueuePool):
    """Time acquiring a checkout, including connect/pre-ping, excluding query execution."""

    def connect(self):
        started = time.monotonic()
        outcome = "FAIL"
        try:
            connection = super().connect()
            outcome = "PASS"
            return connection
        finally:
            emit_operational_event(_LOGGER, "db.pool_checkout", outcome=outcome,
                queueWaitMs=min(86_400_000, int((time.monotonic() - started) * 1000)))


def build_postgres_engine(settings: RuntimeSettings, *, role: DatabaseRole) -> sa.Engine:
    """Build (but do not connect) a bounded PostgreSQL engine for ``role``.

    The factory deliberately does not run a query.  Lifespan/CLI code owns the first
    connectivity check so ``--help`` and module imports remain side-effect free.
    """

    if role == "runtime":
        url = settings.database_url
        if url is None:
            raise SettingsError("RQC_DATABASE_URL is required for runtime PostgreSQL access")
    else:
        settings.validate_job(role)
        url = settings.database_url_for(role)
        assert url is not None  # validated immediately above
    return sa.create_engine(
        url,
        future=True,
        hide_parameters=True,
        pool_pre_ping=True,
        poolclass=ObservedQueuePool,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=settings.db_pool_recycle_seconds,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "application_name": f"relationship-quest-chat-{role}",
            "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
        },
    )


def check_database(engine: sa.Engine) -> None:
    """Perform the smallest non-mutating database availability probe."""

    with engine.connect() as connection:
        connection.execute(sa.text("SELECT 1"))
