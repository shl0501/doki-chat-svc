from __future__ import annotations

import json
import logging
import sqlite3
from unittest.mock import Mock

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.engine import (
    ObservedQueuePool,
    build_postgres_engine,
    check_database,
)
from relationship_quest_chat.config import RuntimeSettings, SettingsError


def _settings(monkeypatch: pytest.MonkeyPatch) -> RuntimeSettings:
    monkeypatch.setenv("RQC_ENV", "local")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:rqc@localhost/rqc")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "7")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "3")
    monkeypatch.setenv("RQC_DB_POOL_TIMEOUT_SECONDS", "11")
    monkeypatch.setenv("RQC_DB_POOL_RECYCLE_SECONDS", "222")
    monkeypatch.setenv("RQC_DB_CONNECT_TIMEOUT_SECONDS", "9")
    monkeypatch.setenv("RQC_DB_STATEMENT_TIMEOUT_MS", "4567")
    return RuntimeSettings.from_env()


def test_build_runtime_engine_uses_bounded_pool_and_postgres_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)
    create_engine = Mock(return_value=Mock(spec=sa.Engine))
    monkeypatch.setattr(sa, "create_engine", create_engine)

    build_postgres_engine(settings, role="runtime")

    (url,) = create_engine.call_args.args
    assert url == settings.database_url
    assert create_engine.call_args.kwargs == {
        "future": True,
        "hide_parameters": True,
        "pool_pre_ping": True,
        "poolclass": ObservedQueuePool,
        "pool_size": 7,
        "max_overflow": 3,
        "pool_timeout": 11.0,
        "pool_recycle": 222,
        "connect_args": {
            "connect_timeout": 9,
            "application_name": "relationship-quest-chat-runtime",
            "options": "-c statement_timeout=4567",
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        },
    }


@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_migration_role_does_not_use_runtime_url_when_deployed(
    monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    monkeypatch.setenv("RQC_ENV", environment)
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://runtime:secret@db/chat")

    with pytest.raises(SettingsError, match="RQC_MIGRATION_DATABASE_URL"):
        build_postgres_engine(RuntimeSettings.from_env(), role="migration")


def test_check_database_runs_a_non_mutating_probe() -> None:
    connection = Mock()
    begin = Mock()
    begin.__enter__ = Mock(return_value=connection)
    begin.__exit__ = Mock(return_value=None)
    engine = Mock(spec=sa.Engine)
    engine.connect.return_value = begin

    check_database(engine)

    (statement,) = connection.execute.call_args.args
    assert str(statement) == "SELECT 1"


def test_pool_checkout_timeout_emits_wait_separate_from_query_latency(caplog):
    from relationship_quest_chat.adapters.storage.postgres.engine import ObservedQueuePool

    pool = ObservedQueuePool(
        lambda: sqlite3.connect(":memory:"), pool_size=1, max_overflow=0, timeout=0.02
    )
    with caplog.at_level(logging.INFO):
        connection = pool.connect()
        try:
            with pytest.raises(sa.exc.TimeoutError):
                pool.connect()
        finally:
            connection.close()
            pool.dispose()
    events = [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relationship_quest_chat.adapters.storage.postgres.engine"
    ]
    failed = [event for event in events if event["outcome"] == "FAIL"]
    assert len(failed) == 1
    assert failed[0]["event"] == "db.pool_checkout"
    assert failed[0]["queueWaitMs"] >= 10
