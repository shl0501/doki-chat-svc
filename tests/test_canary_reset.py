from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.admin.canary_reset import (
    EXPECTED_MIGRATION_REVISION,
    CanaryResetError,
    CanaryResetSettings,
    _verify_invariants,
    reset_canary,
)
from tests.conftest import _REPO_ROOT

BASE_ENV = {
    "RQC_DEPLOY_ENV": "canary",
    "RQC_CANARY_ADMIN_DATABASE_URL": "postgresql://admin:secret@db:5432/postgres",
    "RQC_DATABASE_URL": "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
    "RQC_CANARY_DATABASE_OWNER": "runtime",
}


def test_expected_migration_revision_tracks_the_current_alembic_head() -> None:
    """A stale constant must fail here, not after a destructive canary reset."""

    head = ScriptDirectory.from_config(Config(str(_REPO_ROOT / "alembic.ini"))).get_current_head()

    assert EXPECTED_MIGRATION_REVISION == head


@pytest.mark.parametrize("value", [None, "", "local", "production", "CANARY"])
def test_settings_reject_every_non_exact_canary_environment(value: str | None) -> None:
    env = dict(BASE_ENV)
    if value is None:
        env.pop("RQC_DEPLOY_ENV")
    else:
        env["RQC_DEPLOY_ENV"] = value
    with pytest.raises(CanaryResetError, match="exact RQC_DEPLOY_ENV=canary"):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_require_exact_confirmation_name() -> None:
    with pytest.raises(CanaryResetError, match="confirmation database name"):
        CanaryResetSettings.from_env(BASE_ENV, confirm_database="other")


@pytest.mark.parametrize("database", ["postgres", "template0", "template1"])
def test_settings_reject_system_database(database: str) -> None:
    env = dict(BASE_ENV, RQC_DATABASE_URL=f"postgresql://u:p@db:5432/{database}")
    with pytest.raises(CanaryResetError, match="system database"):
        CanaryResetSettings.from_env(env, confirm_database=database)


@pytest.mark.parametrize(
    "missing",
    ["RQC_CANARY_ADMIN_DATABASE_URL", "RQC_DATABASE_URL", "RQC_CANARY_DATABASE_OWNER"],
)
def test_settings_reject_missing_configuration_without_leaking_values(missing: str) -> None:
    env = dict(BASE_ENV)
    env.pop(missing)
    with pytest.raises(CanaryResetError) as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


def test_settings_reject_blank_owner() -> None:
    env = dict(BASE_ENV, RQC_CANARY_DATABASE_OWNER="   ")
    with pytest.raises(CanaryResetError, match="RQC_CANARY_DATABASE_OWNER"):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_reject_admin_and_target_on_different_servers() -> None:
    env = dict(
        BASE_ENV,
        RQC_CANARY_ADMIN_DATABASE_URL="postgresql://admin:secret@other:5432/postgres",
    )
    with pytest.raises(CanaryResetError, match="same PostgreSQL server") as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


def test_settings_reject_admin_connection_to_the_target_database() -> None:
    env = dict(
        BASE_ENV,
        RQC_CANARY_ADMIN_DATABASE_URL="postgresql://admin:secret@db:5432/chat_canary",
    )
    with pytest.raises(CanaryResetError, match="maintenance database"):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_validate_same_server_before_any_connection(monkeypatch) -> None:
    import relationship_quest_chat.admin.canary_reset as module

    calls: list[str] = []
    real_require_same_server = module.require_same_server

    def spy(admin: Any, target: Any) -> None:
        calls.append("require_same_server")
        real_require_same_server(admin, target)

    monkeypatch.setattr(module, "require_same_server", spy)
    monkeypatch.setattr(
        module,
        "connect_admin",
        lambda endpoint: pytest.fail("settings validation must not connect"),
    )
    CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")

    assert calls == ["require_same_server"]


@pytest.fixture()
def settings() -> CanaryResetSettings:
    return CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")


class _FakeDependencies:
    """Records the ordered destructive and bootstrap operations reset_canary performs."""

    def __init__(self) -> None:
        self.operations: list[str] = []
        self.commands: list[tuple[Sequence[str], Mapping[str, str]]] = []
        self.sessions_count = 0
        self.fail_at: str | None = None
        self.closed = False

    def _record(self, operation: str) -> None:
        self.operations.append(operation)
        if self.fail_at == operation:
            raise RuntimeError(f"{operation} failed for postgresql://runtime:secret@db/chat_canary")

    @contextlib.contextmanager
    def connect(self, endpoint: Any) -> Iterator[object]:
        self._record("connect")
        try:
            yield object()
        finally:
            self.closed = True

    def sessions(self, connection: object, database: str) -> int:
        self._record("sessions")
        return self.sessions_count

    def drop(self, connection: object, database: str) -> None:
        self._record("drop")

    def create(self, connection: object, database: str, owner: str) -> None:
        self._record("create")

    def run_command(self, command: Sequence[str], env: Mapping[str, str]) -> None:
        stage = {
            ("alembic", "upgrade", "head"): "migrate",
            ("relationship-quest-content", "publish"): "publish",
            ("relationship-quest-content", "verify"): "verify",
        }[tuple(command)]
        self.commands.append((tuple(command), dict(env)))
        self._record(stage)

    def verify_invariants(self, target_url: str) -> None:
        self._record("invariants")

    def kwargs(self) -> dict[str, Any]:
        return {
            "connect": self.connect,
            "sessions": self.sessions,
            "drop": self.drop,
            "create": self.create,
            "run_command": self.run_command,
            "verify_invariants": self.verify_invariants,
        }


@pytest.fixture()
def fake_dependencies() -> _FakeDependencies:
    return _FakeDependencies()


def test_reset_refuses_active_target_connections(settings, fake_dependencies) -> None:
    fake_dependencies.sessions_count = 1
    with pytest.raises(CanaryResetError, match="active client session"):
        reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations == ["connect", "sessions"]


def test_reset_runs_destructive_and_bootstrap_steps_in_order(settings, fake_dependencies) -> None:
    reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations == [
        "connect",
        "sessions",
        "drop",
        "create",
        "migrate",
        "publish",
        "verify",
        "invariants",
    ]
    for _command, env in fake_dependencies.commands:
        assert env["RQC_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_MIGRATION_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_CONTENT_DATABASE_URL"].endswith("/chat_canary")


def test_reset_closes_the_admin_connection_before_running_commands(
    settings, fake_dependencies
) -> None:
    reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.closed is True


@pytest.mark.parametrize("failed_operation", ["migrate", "publish", "verify", "invariants"])
def test_reset_stops_after_the_first_failed_stage(
    settings, fake_dependencies, failed_operation: str
) -> None:
    fake_dependencies.fail_at = failed_operation
    with pytest.raises(CanaryResetError, match="traffic must remain stopped"):
        reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations[-1] == failed_operation


def test_reset_failure_message_never_leaks_credentials(settings, fake_dependencies) -> None:
    fake_dependencies.fail_at = "migrate"
    with pytest.raises(CanaryResetError) as excinfo:
        reset_canary(settings, **fake_dependencies.kwargs())
    assert "secret" not in str(excinfo.value)


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value


class _FakeConnection:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None

    def execute(self, _statement: Any) -> _FakeResult:
        return _FakeResult(self._values.pop(0))


class _FakeEngine:
    def __init__(self, values: list[Any]) -> None:
        self._values = values
        self.disposed = False

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self._values)

    def dispose(self) -> None:
        self.disposed = True


HEALTHY_INVARIANTS: list[Any] = ["0013_binary_chapter_outcome", 0, 3]


def _engine_factory(engine: _FakeEngine):
    def create_engine(url: str) -> _FakeEngine:
        return engine

    return create_engine


def test_verify_invariants_accepts_a_freshly_bootstrapped_database() -> None:
    engine = _FakeEngine(list(HEALTHY_INVARIANTS))
    _verify_invariants(
        "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
        create_engine=_engine_factory(engine),
    )
    assert engine.disposed is True


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["0012_prompt_frame_kind", 0, 3], "alembic_version"),
        (["0013_binary_chapter_outcome", 2, 3], "runtime.settlements"),
        (["0013_binary_chapter_outcome", 0, 0], "content.content_pointers"),
    ],
)
def test_verify_invariants_reports_only_the_failed_invariant_name(
    values: list[Any], expected: str
) -> None:
    engine = _FakeEngine(values)
    with pytest.raises(CanaryResetError, match=expected) as excinfo:
        _verify_invariants(
            "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
            create_engine=_engine_factory(engine),
        )
    assert "secret" not in str(excinfo.value)
    assert engine.disposed is True


def _load_cli():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "chat_canary_reset.py"
    spec = importlib.util.spec_from_file_location("chat_canary_reset", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_returns_zero_and_reports_only_the_database_name(monkeypatch, capsys) -> None:
    cli = _load_cli()
    monkeypatch.setattr(cli.os, "environ", dict(BASE_ENV))
    performed: list[CanaryResetSettings] = []
    monkeypatch.setattr(cli, "reset_canary", performed.append)

    exit_code = cli.main(["--confirm-destructive-reset", "chat_canary"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert [settings.target.database for settings in performed] == ["chat_canary"]
    assert "chat_canary" in captured.out
    assert "secret" not in captured.out + captured.err


def test_cli_returns_one_and_never_prints_credentials_on_failure(monkeypatch, capsys) -> None:
    cli = _load_cli()
    monkeypatch.setattr(cli.os, "environ", dict(BASE_ENV))

    def fail(_settings: CanaryResetSettings) -> None:
        raise CanaryResetError("canary database reset failed; traffic must remain stopped")

    monkeypatch.setattr(cli, "reset_canary", fail)

    exit_code = cli.main(["--confirm-destructive-reset", "chat_canary"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "traffic must remain stopped" in captured.err
    assert captured.out == ""
    assert "secret" not in captured.out + captured.err


def test_cli_refuses_a_mismatched_confirmation_before_resetting(monkeypatch, capsys) -> None:
    cli = _load_cli()
    monkeypatch.setattr(cli.os, "environ", dict(BASE_ENV))
    monkeypatch.setattr(cli, "reset_canary", lambda _settings: pytest.fail("reset must not run"))

    exit_code = cli.main(["--confirm-destructive-reset", "chat_prod"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "confirmation database name" in captured.err
    assert "secret" not in captured.out + captured.err


def test_cli_requires_the_confirmation_flag() -> None:
    cli = _load_cli()
    with pytest.raises(SystemExit):
        cli.main([])
