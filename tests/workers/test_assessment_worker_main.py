from __future__ import annotations

from types import SimpleNamespace

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.assessment_worker import __main__ as worker_main
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from relationship_quest_chat.config import RuntimeSettings


def _settings(**overrides: str) -> RuntimeSettings:
    env = {
        "RQC_ENV": "local",
        "RQC_DATABASE_URL": "postgresql+psycopg://rqc:rqc@localhost/rqc",
        "GEMINI_API_KEY": "test-key",
        **overrides,
    }
    return RuntimeSettings.from_env(env)


def test_worker_config_maps_all_environment_knobs() -> None:
    settings = _settings(
        RQC_WORKER_POLL_SECONDS="1.25",
        RQC_ASSESSMENT_BATCH_SIZE="7",
        RQC_ASSESSMENT_MAX_IN_FLIGHT="3",
        RQC_WORKER_LEASE_SECONDS="181",
        RQC_WORKER_MAX_ATTEMPTS="5",
        RQC_WORKER_BACKOFF_BASE_SECONDS="3.5",
        RQC_CHIP_RUN_EVENTS_PUBLISH="false",
    )

    assert WorkerConfig.from_settings(settings) == WorkerConfig(
        poll_interval_seconds=1.25,
        batch_size=7,
        max_in_flight=3,
        lease_seconds=181.0,
        max_attempts=5,
        backoff_base_seconds=3.5,
        chip_run_events_publish=False,
    )


def test_check_mode_does_not_construct_repository_or_claim_jobs(monkeypatch) -> None:
    settings = _settings()
    engine = SimpleNamespace(dispose=lambda: None)
    checked: list[object] = []

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda checked_engine: checked.append(checked_engine),
    )
    monkeypatch.setattr(
        worker_main,
        "PostgresChapterRunRepository",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("health check must not construct or claim from the repository")
        ),
    )

    assert worker_main.main(["--check"]) == 0
    assert checked == [engine]


def test_check_mode_returns_misconfigured_for_dependency_failure(monkeypatch, capsys) -> None:
    settings = _settings()
    engine = SimpleNamespace(dispose=lambda: None)

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            sa.exc.OperationalError("SELECT 1", {}, RuntimeError("database unavailable"))
        ),
    )

    assert worker_main.main(["--check"]) == worker_main.EXIT_MISCONFIGURED
    assert "database unavailable" in capsys.readouterr().err


def test_check_mode_normalizes_alembic_command_error_and_disposes(monkeypatch, capsys) -> None:
    settings = _settings()
    disposed: list[bool] = []
    engine = SimpleNamespace(dispose=lambda: disposed.append(True))

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(
        worker_main,
        "_check_worker_dependencies",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(CommandError("alembic invalid")),
    )

    assert worker_main.main(["--check"]) == worker_main.EXIT_MISCONFIGURED
    assert "alembic invalid" in capsys.readouterr().err
    assert disposed == [True]


def test_worker_repository_takes_storage_flags_from_settings(monkeypatch) -> None:
    settings = _settings(RQC_RUN_EVENTS_ENABLED="true", RQC_SESSION_HEADS_ENABLED="false")
    engine = SimpleNamespace(dispose=lambda: None)
    received: list[dict[str, object]] = []

    def capture(_engine, **kwargs):
        received.append(kwargs)
        raise RuntimeError("stop after construction")

    monkeypatch.setattr(worker_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(worker_main, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(worker_main, "PostgresChapterRunRepository", capture)

    assert worker_main.main(["--once"]) == worker_main.EXIT_MISCONFIGURED
    assert received == [
        {
            "run_events_enabled": True,
            "session_heads_enabled": False,
            "execution_state_enabled": settings.execution_state_enabled,
        }
    ]
