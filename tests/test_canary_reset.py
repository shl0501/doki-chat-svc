from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from scripts.db_ops.canary_reset import (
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
    "RQC_MIGRATION_DATABASE_URL": "postgresql+psycopg://migrator:secret@db:5432/chat_canary",
    "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://publisher:secret@db:5432/chat_canary",
    "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://control:secret@db:5432/chat_canary",
    "RQC_CANARY_DATABASE_OWNER": "migrator",
}


def test_expected_migration_revision_tracks_the_current_alembic_head() -> None:
    """A stale constant must fail here, not after a destructive canary reset."""

    head = ScriptDirectory.from_config(Config(str(_REPO_ROOT / "alembic.ini"))).get_current_head()

    assert head == "0014_lifecycle_commands"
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
    [
        "RQC_CANARY_ADMIN_DATABASE_URL",
        "RQC_DATABASE_URL",
        "RQC_MIGRATION_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_ADMIN_DATABASE_URL",
        "RQC_CANARY_DATABASE_OWNER",
    ],
)
def test_settings_reject_missing_configuration_without_leaking_values(missing: str) -> None:
    env = dict(BASE_ENV)
    env.pop(missing)
    with pytest.raises(CanaryResetError) as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    "variable",
    ["RQC_MIGRATION_DATABASE_URL", "RQC_CONTENT_DATABASE_URL", "RQC_ADMIN_DATABASE_URL"],
)
def test_settings_reject_bootstrap_endpoints_on_another_server(variable: str) -> None:
    """A bootstrap DSN pointing elsewhere would migrate a database the reset never made."""

    env = dict(
        BASE_ENV, **{variable: "postgresql+psycopg://migrator:secret@other:5432/chat_canary"}
    )
    with pytest.raises(CanaryResetError, match="same PostgreSQL server") as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    "variable",
    ["RQC_MIGRATION_DATABASE_URL", "RQC_CONTENT_DATABASE_URL", "RQC_ADMIN_DATABASE_URL"],
)
def test_settings_reject_bootstrap_endpoints_naming_another_database(variable: str) -> None:
    env = dict(BASE_ENV, **{variable: "postgresql+psycopg://migrator:secret@db:5432/chat_other"})
    with pytest.raises(CanaryResetError, match="same database") as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


def test_settings_require_the_migration_username_to_be_the_recreated_owner() -> None:
    """The migration role must own the recreated database or post-drop DDL fails."""

    env = dict(BASE_ENV, RQC_CANARY_DATABASE_OWNER="someone_else")
    with pytest.raises(CanaryResetError, match="RQC_CANARY_DATABASE_OWNER") as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


def test_settings_reject_a_migration_endpoint_without_a_username() -> None:
    """A missing role is reported as such, before the owner-parity comparison."""

    env = dict(BASE_ENV, RQC_MIGRATION_DATABASE_URL="postgresql+psycopg://db:5432/chat_canary")
    with pytest.raises(
        CanaryResetError, match="RQC_MIGRATION_DATABASE_URL must include a PostgreSQL role"
    ):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_still_report_owner_parity_when_the_username_is_present() -> None:
    env = dict(
        BASE_ENV, RQC_MIGRATION_DATABASE_URL="postgresql+psycopg://other:secret@db:5432/chat_canary"
    )
    with pytest.raises(CanaryResetError, match="RQC_MIGRATION_DATABASE_URL username"):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        ("RQC_DATABASE_URL", "RQC_DATABASE_URL"),
        ("RQC_CONTENT_DATABASE_URL", "RQC_CONTENT_DATABASE_URL"),
        ("RQC_MIGRATION_DATABASE_URL", "RQC_MIGRATION_DATABASE_URL"),
        ("RQC_ADMIN_DATABASE_URL", "RQC_ADMIN_DATABASE_URL"),
    ],
)
def test_settings_require_a_username_on_every_child_endpoint(variable: str, expected: str) -> None:
    """Grants are composed from these usernames, so a missing one must fail early."""

    env = dict(BASE_ENV, **{variable: "postgresql+psycopg://:secret@db:5432/chat_canary"})
    with pytest.raises(CanaryResetError, match=expected) as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    "variable",
    [
        "RQC_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_MIGRATION_DATABASE_URL",
        "RQC_ADMIN_DATABASE_URL",
    ],
)
def test_settings_reject_a_missing_username_before_opening_any_connection(
    variable: str, monkeypatch
) -> None:
    import scripts.db_ops.canary_reset as module

    monkeypatch.setattr(
        module,
        "connect_admin",
        lambda endpoint: pytest.fail("username validation must not connect"),
    )
    env = dict(BASE_ENV, **{variable: "postgresql+psycopg://db:5432/chat_canary"})
    with pytest.raises(CanaryResetError):
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")


def test_settings_expose_validated_migration_content_and_admin_endpoints() -> None:
    settings = CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")

    assert settings.migration.url.username == "migrator"
    assert settings.content.url.username == "publisher"
    assert settings.control_plane.url.username == "control"
    assert settings.migration.database == settings.target.database
    assert settings.content.database == settings.target.database
    assert settings.control_plane.database == settings.target.database


@pytest.mark.parametrize("shared_role", ["runtime", "migrator", "publisher"])
def test_settings_require_a_dedicated_admin_application_role(shared_role: str) -> None:
    env = dict(
        BASE_ENV,
        RQC_ADMIN_DATABASE_URL=(f"postgresql+psycopg://{shared_role}:secret@db:5432/chat_canary"),
    )

    with pytest.raises(CanaryResetError, match="dedicated PostgreSQL role") as excinfo:
        CanaryResetSettings.from_env(env, confirm_database="chat_canary")

    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("variable", "shared_role"),
    (
        ("RQC_DATABASE_URL", "publisher"),
        ("RQC_DATABASE_URL", "migrator"),
        ("RQC_CONTENT_DATABASE_URL", "runtime"),
        ("RQC_CONTENT_DATABASE_URL", "migrator"),
    ),
)
def test_settings_require_all_four_database_roles_to_be_distinct(
    variable: str,
    shared_role: str,
) -> None:
    env = dict(
        BASE_ENV,
        **{variable: (f"postgresql+psycopg://{shared_role}:secret@db:5432/chat_canary")},
    )

    with pytest.raises(CanaryResetError, match="distinct PostgreSQL roles") as excinfo:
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
    import scripts.db_ops.canary_reset as module

    calls: list[tuple[str, str | None, str, int, str]] = []
    real_require_same_server = module.require_same_server

    def spy(admin: Any, target: Any) -> None:
        calls.append(
            (admin.database, target.url.username, target.host, target.port, target.database)
        )
        real_require_same_server(admin, target)

    monkeypatch.setattr(module, "require_same_server", spy)
    monkeypatch.setattr(
        module,
        "connect_admin",
        lambda endpoint: pytest.fail("settings validation must not connect"),
    )
    CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")

    # Runtime, migration, content, and Admin are each checked against the
    # maintenance endpoint. Keying on the role proves four distinct endpoints
    # were validated, not one endpoint validated four times.
    assert calls == [
        ("postgres", "runtime", "db", 5432, "chat_canary"),
        ("postgres", "migrator", "db", 5432, "chat_canary"),
        ("postgres", "publisher", "db", 5432, "chat_canary"),
        ("postgres", "control", "db", 5432, "chat_canary"),
    ]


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
        self.invariant_urls: list[str] = []
        self.privilege_calls: list[tuple[str, str, str, str, str]] = []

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
        from scripts.db_ops.canary_reset import PUBLISH_COMMAND, VERIFY_COMMAND

        stage = {
            ("alembic", "upgrade", "head"): "migrate",
            PUBLISH_COMMAND: "publish",
            VERIFY_COMMAND: "verify",
        }[tuple(command)]
        self.commands.append((tuple(command), dict(env)))
        self._record(stage)

    def verify_invariants(self, target_url: str) -> None:
        self.invariant_urls.append(target_url)
        self._record("invariants")

    def grant_privileges(self, settings: Any, *, connect_target: Any = None) -> None:
        self.privilege_calls.append(
            (
                settings.migration.url.render_as_string(hide_password=False),
                settings.owner,
                settings.target.url.username or "",
                settings.content.url.username or "",
                settings.control_plane.url.username or "",
            )
        )
        self._record("privileges")

    def kwargs(self) -> dict[str, Any]:
        return {
            "connect": self.connect,
            "sessions": self.sessions,
            "drop": self.drop,
            "create": self.create,
            "run_command": self.run_command,
            "verify_invariants": self.verify_invariants,
            "grant_privileges": self.grant_privileges,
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
        "privileges",
        "publish",
        "verify",
        "invariants",
    ]
    for _command, env in fake_dependencies.commands:
        assert env["RQC_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_MIGRATION_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_CONTENT_DATABASE_URL"].endswith("/chat_canary")
        assert env["RQC_ADMIN_DATABASE_URL"].endswith("/chat_canary")


def test_reset_gives_each_child_role_its_own_credential(settings, fake_dependencies) -> None:
    """Bootstrapping must preserve every validated application credential."""

    reset_canary(settings, **fake_dependencies.kwargs())

    assert fake_dependencies.commands
    for _command, env in fake_dependencies.commands:
        assert "//runtime:" in env["RQC_DATABASE_URL"]
        assert "//migrator:" in env["RQC_MIGRATION_DATABASE_URL"]
        assert "//publisher:" in env["RQC_CONTENT_DATABASE_URL"]
        assert "//control:" in env["RQC_ADMIN_DATABASE_URL"]


def test_reset_checks_invariants_through_the_runtime_endpoint(settings, fake_dependencies) -> None:
    """Invariants describe what the application role can actually see."""

    reset_canary(settings, **fake_dependencies.kwargs())

    assert len(fake_dependencies.invariant_urls) == 1
    assert "//runtime:" in fake_dependencies.invariant_urls[0]
    assert fake_dependencies.invariant_urls[0].endswith("/chat_canary")


def test_reset_closes_the_admin_connection_before_running_commands(
    settings, fake_dependencies
) -> None:
    reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.closed is True


@pytest.mark.parametrize(
    "failed_operation", ["migrate", "privileges", "publish", "verify", "invariants"]
)
def test_reset_stops_after_the_first_failed_stage(
    settings, fake_dependencies, failed_operation: str
) -> None:
    fake_dependencies.fail_at = failed_operation
    with pytest.raises(CanaryResetError, match="traffic must remain stopped"):
        reset_canary(settings, **fake_dependencies.kwargs())
    assert fake_dependencies.operations[-1] == failed_operation


def test_privileges_are_granted_after_migration_and_before_publish(
    settings, fake_dependencies
) -> None:
    """Publish and the runtime invariants both need grants that only exist post-migrate."""

    reset_canary(settings, **fake_dependencies.kwargs())

    operations = fake_dependencies.operations
    assert operations.index("migrate") < operations.index("privileges")
    assert operations.index("privileges") < operations.index("publish")


def test_privileges_are_granted_through_the_migration_owner_endpoint(
    settings, fake_dependencies
) -> None:
    """Only the owner of the freshly created objects can grant access to them."""

    reset_canary(settings, **fake_dependencies.kwargs())

    assert len(fake_dependencies.privilege_calls) == 1
    dsn, owner, runtime_role, content_role, admin_role = fake_dependencies.privilege_calls[0]
    assert "//migrator:" in dsn
    assert (owner, runtime_role, content_role, admin_role) == (
        "migrator",
        "runtime",
        "publisher",
        "control",
    )


def test_privilege_failure_message_never_leaks_credentials(settings, fake_dependencies) -> None:
    fake_dependencies.fail_at = "privileges"
    with pytest.raises(CanaryResetError) as excinfo:
        reset_canary(settings, **fake_dependencies.kwargs())
    assert "secret" not in str(excinfo.value)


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


HEALTHY_INVARIANTS: list[Any] = [EXPECTED_MIGRATION_REVISION, 0, 3, 7]


def _engine_factory(engine: _FakeEngine):
    def create_engine(url: str) -> _FakeEngine:
        return engine

    return create_engine


def test_verify_invariants_accepts_a_freshly_bootstrapped_database() -> None:
    engine = _FakeEngine([EXPECTED_MIGRATION_REVISION, 0, 3, 7])
    _verify_invariants(
        "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
        create_engine=_engine_factory(engine),
    )
    assert engine.disposed is True


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["legacy-revision", 0, 3, 7], "alembic_version"),
        (["0012_assessment_recovery", 0, 3, 7], "alembic_version"),
        ([EXPECTED_MIGRATION_REVISION, 2, 3, 7], "runtime.run_content_snapshots"),
        ([EXPECTED_MIGRATION_REVISION, 0, 0, 7], "no characters"),
        ([EXPECTED_MIGRATION_REVISION, 0, 3, 0], "no chapters"),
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


def test_settings_assemble_role_endpoints_from_chat_db_pieces() -> None:
    env = {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_ADMIN_DATABASE_URL": "postgresql://admin:secret@db:5432/postgres",
        "RQC_CANARY_DATABASE_OWNER": "migrator",
        "CHAT_DB_HOST": "db",
        "CHAT_DB_PORT": "5432",
        "CHAT_DB_NAME": "chat_canary",
        "CHAT_DB_RUNTIME_USER": "runtime",
        "CHAT_DB_RUNTIME_PASSWORD": "secret",
        "CHAT_DB_MIGRATION_USER": "migrator",
        "CHAT_DB_MIGRATION_PASSWORD": "secret",
        "CHAT_DB_CONTENT_USER": "publisher",
        "CHAT_DB_CONTENT_PASSWORD": "secret",
        "CHAT_DB_ADMIN_USER": "control",
        "CHAT_DB_ADMIN_PASSWORD": "secret",
    }

    settings = CanaryResetSettings.from_env(env, confirm_database="chat_canary")

    assert settings.target.database == "chat_canary"
    assert settings.target.url.username == "runtime"
    assert settings.migration.url.username == "migrator"
    assert settings.content.url.username == "publisher"
    assert settings.control_plane.url.username == "control"
    assert settings.owner == "migrator"
