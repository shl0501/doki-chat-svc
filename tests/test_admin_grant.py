from __future__ import annotations

import json
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from psycopg import sql

from relationship_quest_chat.admin.admin_grant import (
    AdminGrantError,
    AdminGrantReport,
    AdminGrantSettings,
    grant_admin_privileges,
    main,
)
from relationship_quest_chat.admin.canary_reset import (
    admin_privilege_statements,
    privilege_statements,
)

BASE_ENV = {
    "RQC_DATABASE_URL": "postgresql+psycopg://runtime-role:runtime-secret@db:5432/chat",
    "RQC_MIGRATION_DATABASE_URL": (
        "postgresql+psycopg://migration-owner:migration-secret@db:5432/chat"
    ),
    "RQC_CONTENT_DATABASE_URL": ("postgresql+psycopg://content-role:content-secret@db:5432/chat"),
    "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin-role:admin-secret@db:5432/chat",
}


def test_settings_require_same_endpoint_database_and_distinct_decoded_roles() -> None:
    settings = AdminGrantSettings.from_env(BASE_ENV)

    assert settings.database == "chat"
    assert settings.owner_role == "migration-owner"
    assert settings.runtime_role == "runtime-role"
    assert settings.content_role == "content-role"
    assert settings.admin_role == "admin-role"
    assert settings.runtime.url.username == "runtime-role"
    assert settings.migration.url.username == "migration-owner"
    assert settings.content.url.username == "content-role"
    assert settings.admin.url.username == "admin-role"


@pytest.mark.parametrize(
    ("variable", "value"),
    (
        ("RQC_DATABASE_URL", None),
        ("RQC_MIGRATION_DATABASE_URL", None),
        ("RQC_CONTENT_DATABASE_URL", None),
        ("RQC_ADMIN_DATABASE_URL", "   "),
        ("RQC_ADMIN_DATABASE_URL", "not-a-postgres-url"),
        (
            "RQC_DATABASE_URL",
            "postgresql+psycopg://runtime-role:runtime-secret@other:5432/chat",
        ),
        (
            "RQC_CONTENT_DATABASE_URL",
            "postgresql+psycopg://content-role:content-secret@db:5432/other",
        ),
        (
            "RQC_ADMIN_DATABASE_URL",
            "postgresql+psycopg://admin-role:admin-secret@other:5432/chat",
        ),
        (
            "RQC_ADMIN_DATABASE_URL",
            "postgresql+psycopg://admin-role:admin-secret@db:5432/other",
        ),
        (
            "RQC_ADMIN_DATABASE_URL",
            "postgresql+psycopg://migration-owner:other-secret@db:5432/chat",
        ),
    ),
)
def test_settings_fail_closed_without_leaking_database_credentials(
    variable: str,
    value: str | None,
) -> None:
    environment = dict(BASE_ENV)
    if value is None:
        environment.pop(variable)
    else:
        environment[variable] = value

    with pytest.raises(AdminGrantError) as raised:
        AdminGrantSettings.from_env(environment)

    assert "secret" not in str(raised.value)


@pytest.mark.parametrize(
    ("variable", "aliased_role"),
    (
        ("RQC_MIGRATION_DATABASE_URL", "runtime-role"),
        ("RQC_CONTENT_DATABASE_URL", "runtime-role"),
        ("RQC_ADMIN_DATABASE_URL", "runtime-role"),
        ("RQC_CONTENT_DATABASE_URL", "migration-owner"),
        ("RQC_ADMIN_DATABASE_URL", "migration-owner"),
        ("RQC_ADMIN_DATABASE_URL", "content%2Drole"),
    ),
)
def test_settings_reject_every_documented_database_role_alias_before_sql(
    variable: str,
    aliased_role: str,
) -> None:
    environment = dict(BASE_ENV)
    environment[variable] = f"postgresql+psycopg://{aliased_role}:alias-secret@db:5432/chat"

    with pytest.raises(AdminGrantError) as raised:
        AdminGrantSettings.from_env(environment)

    assert "distinct PostgreSQL roles" in str(raised.value)
    assert "secret" not in str(raised.value)


def test_admin_grants_are_exactly_the_safe_canary_subset() -> None:
    statements = admin_privilege_statements(
        owner="migration-owner",
        admin_role='admin"role',
    )
    rendered = "\n".join(statement.as_string(None) for statement in statements)

    assert len(statements) == 5
    assert all(isinstance(statement, sql.Composed | sql.SQL) for statement in statements)
    assert 'GRANT USAGE ON SCHEMA "admin" TO "admin""role"' in rendered
    assert "SELECT, INSERT, UPDATE, DELETE" in rendered
    assert "ALL TABLES" in rendered
    assert "ALL SEQUENCES" in rendered
    assert "ALTER DEFAULT PRIVILEGES" in rendered
    assert "CREATE" not in rendered
    assert "OWNER TO" not in rendered
    assert "WITH GRANT OPTION" not in rendered


class _FakeTransaction:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def __enter__(self) -> _FakeTransaction:
        self._connection.events.append(("begin", ""))
        return self

    def __exit__(self, exc_type: object, _exc: object, _traceback: object) -> bool:
        self._connection.events.append(("rollback" if exc_type else "commit", ""))
        return False


class _FakeCursor:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, statement: object, _parameters: object = None) -> None:
        rendered = (
            statement.as_string(None) if isinstance(statement, sql.Composable) else str(statement)
        )
        self._connection.last_statement = rendered
        self._connection.events.append(("execute", rendered))
        if self._connection.fail_on and self._connection.fail_on in rendered:
            raise RuntimeError(
                "grant failed for postgresql://migration-owner:migration-secret@db/chat"
            )

    def fetchone(self) -> tuple[str, str] | tuple[bool] | None:
        if "pg_shdepend" in self._connection.last_statement:
            return (self._connection.ownership_safe,)
        return self._connection.identity

    def fetchall(self) -> list[tuple[str, bool, bool, bool, bool, bool, bool]]:
        return list(self._connection.role_safety)


class _FakeConnection:
    def __init__(
        self,
        *,
        identity: tuple[str, str] | None = ("migration-owner", "migration-owner"),
        fail_on: str | None = None,
        role_safety: list[tuple[str, bool, bool, bool, bool, bool, bool]] | None = None,
        ownership_safe: bool = True,
    ) -> None:
        self.identity = identity
        self.fail_on = fail_on
        self.role_safety = role_safety or [
            ("runtime-role", False, False, False, False, False, False),
            ("content-role", False, False, False, False, False, False),
            ("admin-role", False, False, False, False, False, False),
        ]
        self.ownership_safe = ownership_safe
        self.last_statement = ""
        self.events: list[tuple[str, str]] = []

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction(self)

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)


def _connector(
    connection: _FakeConnection,
    endpoints: list[object],
):
    @contextmanager
    def connect(endpoint: object) -> Iterator[_FakeConnection]:
        endpoints.append(endpoint)
        yield connection

    return connect


def test_grant_is_transactional_audited_and_idempotent() -> None:
    settings = AdminGrantSettings.from_env(BASE_ENV)
    connection = _FakeConnection()
    endpoints: list[object] = []
    connector = _connector(connection, endpoints)

    first = grant_admin_privileges(settings, connect_target=connector)
    second = grant_admin_privileges(settings, connect_target=connector)

    assert (
        first
        == second
        == AdminGrantReport(
            event="admin_privileges_granted",
            database="chat",
            owner_role="migration-owner",
            admin_role="admin-role",
            statement_count=len(
                privilege_statements(
                    database="chat",
                    owner="migration-owner",
                    runtime_role="runtime-role",
                    content_role="content-role",
                    admin_role="admin-role",
                )
            ),
        )
    )
    assert [endpoint.url.username for endpoint in endpoints] == [
        "migration-owner",
        "migration-owner",
    ]
    kinds = [kind for kind, _value in connection.events]
    assert kinds.count("begin") == 2
    assert kinds.count("commit") == 2
    assert kinds.count("rollback") == 0
    assert kinds.count("execute") == 2 * (first.statement_count + 3)
    rendered = "\n".join(value for kind, value in connection.events if kind == "execute")
    assert 'GRANT SELECT ON ALL TABLES IN SCHEMA "content" TO "runtime-role"' in rendered
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "content" '
        'TO "content-role"' in rendered
    )
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "admin" '
        'TO "admin-role"' in rendered
    )
    assert 'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA "runtime" FROM "admin-role"' in rendered


@pytest.mark.parametrize("unsafe_role", ("runtime-role", "content-role", "admin-role"))
@pytest.mark.parametrize("unsafe_column", range(1, 7))
def test_grant_rejects_dangerous_role_attributes_and_memberships_before_acl_changes(
    unsafe_role: str,
    unsafe_column: int,
) -> None:
    role_safety: list[tuple[str, bool, bool, bool, bool, bool, bool]] = []
    for role in ("runtime-role", "content-role", "admin-role"):
        safety_row = [role, False, False, False, False, False, False]
        if role == unsafe_role:
            safety_row[unsafe_column] = True
        role_safety.append(tuple(safety_row))
    connection = _FakeConnection(
        role_safety=role_safety,
    )

    with pytest.raises(AdminGrantError) as raised:
        grant_admin_privileges(
            AdminGrantSettings.from_env(BASE_ENV),
            connect_target=_connector(connection, []),
        )

    rendered = "\n".join(value for kind, value in connection.events if kind == "execute")
    assert str(raised.value) == "Admin privilege grant failed; Admin API must remain stopped"
    assert "REVOKE " not in rendered
    assert "GRANT " not in rendered


def test_grant_rejects_application_ownership_before_acl_changes() -> None:
    connection = _FakeConnection(ownership_safe=False)

    with pytest.raises(AdminGrantError) as raised:
        grant_admin_privileges(
            AdminGrantSettings.from_env(BASE_ENV),
            connect_target=_connector(connection, []),
        )

    rendered = "\n".join(value for kind, value in connection.events if kind == "execute")
    assert str(raised.value) == "Admin privilege grant failed; Admin API must remain stopped"
    assert "REVOKE " not in rendered
    assert "GRANT " not in rendered


@pytest.mark.parametrize(
    "connection",
    [
        _FakeConnection(identity=None),
        _FakeConnection(identity=("not-owner", "migration-owner")),
        _FakeConnection(identity=("migration-owner", "not-owner")),
        _FakeConnection(fail_on="ALL TABLES"),
    ],
)
def test_grant_failure_rolls_back_and_exposes_only_a_bounded_error(
    connection: _FakeConnection,
) -> None:
    settings = AdminGrantSettings.from_env(BASE_ENV)

    with pytest.raises(AdminGrantError) as raised:
        grant_admin_privileges(settings, connect_target=_connector(connection, []))

    kinds = [kind for kind, _value in connection.events]
    assert kinds[-1] == "rollback"
    assert "commit" not in kinds
    assert str(raised.value) == "Admin privilege grant failed; Admin API must remain stopped"
    assert "secret" not in str(raised.value)


def test_cli_reports_bounded_structured_audit_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.os.environ",
        dict(BASE_ENV),
    )
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.grant_admin_privileges",
        lambda _settings: AdminGrantReport(
            event="admin_privileges_granted",
            database="chat",
            owner_role="migration-owner",
            admin_role="admin-role",
            statement_count=len(
                privilege_statements(
                    database="chat",
                    owner="migration-owner",
                    runtime_role="runtime-role",
                    content_role="content-role",
                    admin_role="admin-role",
                )
            ),
        ),
    )

    assert main([]) == 0

    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report == {
        "adminRole": "admin-role",
        "database": "chat",
        "event": "admin_privileges_granted",
        "ownerRole": "migration-owner",
        "statementCount": len(
            privilege_statements(
                database="chat",
                owner="migration-owner",
                runtime_role="runtime-role",
                content_role="content-role",
                admin_role="admin-role",
            )
        ),
    }
    assert captured.err == ""
    assert "secret" not in captured.out


def test_cli_misconfiguration_has_no_connection_side_effect(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.os.environ",
        {"RQC_MIGRATION_DATABASE_URL": BASE_ENV["RQC_MIGRATION_DATABASE_URL"]},
    )
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.grant_admin_privileges",
        lambda _settings: pytest.fail("grant must not run"),
    )

    assert main([]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "configuration is invalid" in captured.err
    assert "secret" not in captured.err


def test_cli_role_alias_issues_no_grant_or_connection_side_effect(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    environment = dict(BASE_ENV)
    environment["RQC_ADMIN_DATABASE_URL"] = (
        "postgresql+psycopg://content-role:alias-secret@db:5432/chat"
    )
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.os.environ",
        environment,
    )
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.grant_admin_privileges",
        lambda _settings: pytest.fail("role validation must precede grant SQL"),
    )

    assert main([]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "distinct PostgreSQL roles" in captured.err
    assert "secret" not in captured.err


def test_cli_help_reads_no_environment(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "relationship_quest_chat.admin.admin_grant.AdminGrantSettings.from_env",
        lambda _environment: pytest.fail("help must remain side-effect free"),
    )

    with pytest.raises(SystemExit) as raised:
        main(["--help"])

    assert raised.value.code == 0
    assert "Admin PostgreSQL privileges" in capsys.readouterr().out


def test_console_script_targets_admin_grant_main() -> None:
    project = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    )

    assert project["project"]["scripts"]["relationship-quest-admin-grant"] == (
        "relationship_quest_chat.admin.admin_grant:main"
    )


def test_settings_assemble_roles_from_chat_db_pieces_when_no_whole_dsns_are_set() -> None:
    env = {
        "CHAT_DB_HOST": "db",
        "CHAT_DB_PORT": "5432",
        "CHAT_DB_NAME": "chat",
        "CHAT_DB_RUNTIME_USER": "runtime-role",
        "CHAT_DB_RUNTIME_PASSWORD": "runtime-secret",
        "CHAT_DB_MIGRATION_USER": "migration-owner",
        "CHAT_DB_MIGRATION_PASSWORD": "migration-secret",
        "CHAT_DB_CONTENT_USER": "content-role",
        "CHAT_DB_CONTENT_PASSWORD": "content-secret",
        "CHAT_DB_ADMIN_USER": "admin-role",
        "CHAT_DB_ADMIN_PASSWORD": "admin-secret",
    }

    settings = AdminGrantSettings.from_env(env)

    assert settings.database == "chat"
    assert settings.runtime_role == "runtime-role"
    assert settings.owner_role == "migration-owner"
    assert settings.content_role == "content-role"
    assert settings.admin_role == "admin-role"
    assert settings.admin.host == "db"
    assert settings.admin.port == 5432


def test_settings_reject_incomplete_chat_db_pieces_without_leaking_values() -> None:
    env = {
        "CHAT_DB_HOST": "db",
        "CHAT_DB_PORT": "5432",
        "CHAT_DB_NAME": "chat",
        "CHAT_DB_RUNTIME_USER": "runtime-role",
        # runtime password missing; every other role is complete
        "CHAT_DB_MIGRATION_USER": "migration-owner",
        "CHAT_DB_MIGRATION_PASSWORD": "migration-secret",
        "CHAT_DB_CONTENT_USER": "content-role",
        "CHAT_DB_CONTENT_PASSWORD": "content-secret",
        "CHAT_DB_ADMIN_USER": "admin-role",
        "CHAT_DB_ADMIN_PASSWORD": "admin-secret",
    }

    with pytest.raises(AdminGrantError) as excinfo:
        AdminGrantSettings.from_env(env)
    assert "secret" not in str(excinfo.value)
