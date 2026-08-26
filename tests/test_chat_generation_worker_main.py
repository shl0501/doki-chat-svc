from __future__ import annotations

import logging
from types import SimpleNamespace

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.chat_generation_worker import __main__ as worker_main
from relationship_quest_chat.config import RuntimeSettings


def _settings() -> RuntimeSettings:
    return RuntimeSettings.from_env(
        {
            "RQC_ENV": "development",
            "RQC_DATABASE_URL": "postgresql+psycopg://rqc:rqc@localhost/rqc",
            "RQC_ASSESSMENT_MODE": "enqueue",
            "RQC_GENERATION_MAX_IN_FLIGHT": "1",
            "RQC_DB_POOL_SIZE": "3",
            "GEMINI_API_KEY": "test-key",
        }
    )


def _forbid(monkeypatch, name: str) -> None:
    monkeypatch.setattr(
        worker_main,
        name,
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError(f"generation --check must not construct {name}")
        ),
    )


def test_check_mode_validates_dependencies_and_has_no_runtime_side_effects(monkeypatch) -> None:
    settings = _settings()
    disposed: list[bool] = []
    engine = SimpleNamespace(dispose=lambda: disposed.append(True))
    source = object()
    checked: list[object] = []

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(worker_main, "PostgresContentSource", lambda _engine: source)
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda checked_engine, *, content_source: checked.extend(
            [checked_engine, content_source]
        ),
    )
    for name in (
        "PostgresChapterRunRepository",
        "PostgresDraftEventPublisher",
        "EnvRoleClientFactory",
        "PipelineFactory",
        "PipelineTextGenerator",
        "GenerationWorker",
        "tts_client_for",
        "vod_client_for",
    ):
        _forbid(monkeypatch, name)

    assert worker_main.main(["--check"]) == 0
    assert checked == [engine, source]
    assert disposed == [True]


def test_check_mode_uses_existing_logger_without_configuring_process_logging(
    monkeypatch,
    caplog,
) -> None:
    settings = _settings()
    engine = SimpleNamespace(dispose=lambda: None)
    basic_config_calls: list[dict[str, object]] = []

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(worker_main, "PostgresContentSource", lambda _engine: object())
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        worker_main.logging,
        "basicConfig",
        lambda **kwargs: basic_config_calls.append(kwargs),
    )

    with caplog.at_level(logging.INFO, logger=worker_main.LOGGER.name):
        result = worker_main.main(["--check"])

    assert result == 0
    assert basic_config_calls == []
    assert [
        record.message
        for record in caplog.records
        if record.name == worker_main.LOGGER.name
    ] == ["worker dependency check passed"]


def test_check_mode_returns_misconfigured_and_disposes_on_dependency_failure(
    monkeypatch,
    capsys,
) -> None:
    settings = _settings()
    disposed: list[bool] = []
    engine = SimpleNamespace(dispose=lambda: disposed.append(True))

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(worker_main, "PostgresContentSource", lambda _engine: object())
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            sa.exc.OperationalError("SELECT 1", {}, RuntimeError("database unavailable"))
        ),
    )
    _forbid(monkeypatch, "GenerationWorker")

    assert worker_main.main(["--check"]) == worker_main.EXIT_MISCONFIGURED
    assert "database unavailable" in capsys.readouterr().err
    assert disposed == [True]


def test_check_mode_normalizes_alembic_command_error_and_disposes(monkeypatch, capsys) -> None:
    settings = _settings()
    disposed: list[bool] = []
    engine = SimpleNamespace(dispose=lambda: disposed.append(True))

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(worker_main, "PostgresContentSource", lambda _engine: object())
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(CommandError("alembic invalid")),
    )

    assert worker_main.main(["--check"]) == worker_main.EXIT_MISCONFIGURED
    assert "alembic invalid" in capsys.readouterr().err
    assert disposed == [True]
