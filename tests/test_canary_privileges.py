"""Grant composition and ordering for the canary privilege bootstrap stage."""

from __future__ import annotations

from typing import Any

import pytest
from psycopg import sql

from relationship_quest_chat.adapters.storage.postgres.admin_schema import (
    ADMIN_SCHEMA,
    admin_metadata,
)
from relationship_quest_chat.admin.canary_reset import (
    CONTENT_SCHEMA,
    GRANTED_SCHEMAS,
    RUNTIME_SCHEMA,
    CanaryResetSettings,
    _grant_privileges,
    privilege_statements,
)
from tests.test_canary_reset import BASE_ENV


def _rendered(
    database: str = "chat",
    owner: str = "migrator",
    runtime: str = "runtime",
    content: str = "publisher",
    admin: str = "control",
) -> str:
    statements = privilege_statements(
        database=database,
        owner=owner,
        runtime_role=runtime,
        content_role=content,
        admin_role=admin,
    )
    return "\n".join(statement.as_string(None) for statement in statements)


def test_content_role_receives_usage_dml_and_sequence_privileges() -> None:
    rendered = _rendered()
    assert 'GRANT USAGE ON SCHEMA "content" TO "publisher"' in rendered
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "content" TO "publisher"'
        in rendered
    )
    assert 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA "content" TO "publisher"' in rendered


def test_content_role_receives_default_privileges_for_future_owner_objects() -> None:
    rendered = _rendered()
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "content" '
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "publisher"' in rendered
    )
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "content" '
        'GRANT USAGE, SELECT ON SEQUENCES TO "publisher"' in rendered
    )


def test_runtime_role_receives_dml_on_runtime_and_read_only_on_content() -> None:
    rendered = _rendered()
    assert 'GRANT USAGE ON SCHEMA "runtime" TO "runtime"' in rendered
    assert 'GRANT USAGE ON SCHEMA "content" TO "runtime"' in rendered
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "runtime" TO "runtime"'
        in rendered
    )
    assert 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA "runtime" TO "runtime"' in rendered
    assert 'GRANT SELECT ON ALL TABLES IN SCHEMA "content" TO "runtime"' in rendered
    # The runtime role must never gain write access to published content.
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "content" TO "runtime"'
        not in rendered
    )


def test_runtime_role_can_read_the_alembic_version_its_invariants_query() -> None:
    rendered = _rendered()
    assert 'GRANT USAGE ON SCHEMA "public" TO "runtime"' in rendered
    assert 'GRANT SELECT ON "public"."alembic_version" TO "runtime"' in rendered


def test_admin_role_can_read_only_the_public_alembic_fence() -> None:
    rendered = _rendered()

    assert 'GRANT USAGE ON SCHEMA "public" TO "control"' in rendered
    assert 'GRANT SELECT ON "public"."alembic_version" TO "control"' in rendered
    assert 'GRANT SELECT ON ALL TABLES IN SCHEMA "public" TO "control"' not in rendered
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "public" '
        'GRANT SELECT ON TABLES TO "control"' not in rendered
    )


def test_runtime_role_receives_default_privileges_for_future_owner_objects() -> None:
    rendered = _rendered()
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "runtime" '
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "runtime"' in rendered
    )
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "runtime" '
        'GRANT USAGE, SELECT ON SEQUENCES TO "runtime"' in rendered
    )
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "content" '
        'GRANT SELECT ON TABLES TO "runtime"' in rendered
    )


def test_admin_role_receives_usage_dml_and_sequence_privileges() -> None:
    rendered = _rendered()
    assert 'GRANT USAGE ON SCHEMA "admin" TO "control"' in rendered
    assert (
        'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA "admin" TO "control"'
        in rendered
    )
    assert 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA "admin" TO "control"' in rendered


def test_admin_role_receives_default_privileges_for_future_owner_objects() -> None:
    rendered = _rendered()
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "admin" '
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "control"' in rendered
    )
    assert (
        'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "admin" '
        'GRANT USAGE, SELECT ON SEQUENCES TO "control"' in rendered
    )


def test_public_privileges_are_revoked_for_existing_and_future_objects() -> None:
    rendered = _rendered()

    for schema in ("admin", "content", "runtime"):
        assert f'REVOKE ALL PRIVILEGES ON SCHEMA "{schema}" FROM PUBLIC' in rendered
        assert f'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA "{schema}" FROM PUBLIC' in rendered
        assert (
            f'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA "{schema}" FROM PUBLIC' in rendered
        )
        assert (
            f'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "{schema}" '
            "REVOKE ALL PRIVILEGES ON TABLES FROM PUBLIC" in rendered
        )
        assert (
            f'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "{schema}" '
            "REVOKE ALL PRIVILEGES ON SEQUENCES FROM PUBLIC" in rendered
        )


def test_database_privileges_and_legacy_application_grants_are_reset_before_granting() -> None:
    rendered = _rendered()

    assert 'REVOKE ALL PRIVILEGES ON DATABASE "chat" FROM PUBLIC' in rendered
    for role in ("runtime", "publisher", "control"):
        assert f'REVOKE ALL PRIVILEGES ON DATABASE "chat" FROM "{role}"' in rendered
        assert f'GRANT CONNECT ON DATABASE "chat" TO "{role}"' in rendered
        for schema in ("admin", "content", "runtime", "public"):
            assert f'REVOKE ALL PRIVILEGES ON SCHEMA "{schema}" FROM "{role}"' in rendered
            assert (
                f'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA "{schema}" '
                f'FROM "{role}"' in rendered
            )
            assert (
                f'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA "{schema}" '
                f'FROM "{role}"' in rendered
            )
            assert (
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "{schema}" '
                f'REVOKE ALL PRIVILEGES ON TABLES FROM "{role}"' in rendered
            )
            assert (
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "migrator" IN SCHEMA "{schema}" '
                f'REVOKE ALL PRIVILEGES ON SEQUENCES FROM "{role}"' in rendered
            )


def test_no_statement_grants_create_or_ownership_to_child_roles() -> None:
    rendered = _rendered()
    assert "CREATE" not in rendered
    assert "OWNER TO" not in rendered
    assert "GRANT ALL PRIVILEGES" not in rendered
    assert "WITH GRANT OPTION" not in rendered
    assert "SUPERUSER" not in rendered


def test_every_statement_is_composed_sql_not_a_formatted_string() -> None:
    statements = privilege_statements(
        database="d", owner="o", runtime_role="r", content_role="c", admin_role="a"
    )
    assert statements
    assert all(isinstance(statement, sql.Composed | sql.SQL) for statement in statements)


def test_role_identifiers_are_quoted_and_cannot_break_out() -> None:
    """A hostile role name must be neutralised by identifier quoting, not concatenation."""

    hostile = 'evil"; DROP DATABASE rqc; --'
    rendered = _rendered(runtime=hostile)
    assert "DROP DATABASE rqc" not in rendered.replace('"evil""; DROP DATABASE rqc; --"', "")
    assert '"evil""; DROP DATABASE rqc; --"' in rendered


def test_identical_roles_still_produce_valid_self_grants() -> None:
    """A single-role canary must remain supported."""

    rendered = _rendered(owner="rqc", runtime="rqc", content="rqc", admin="rqc")
    assert 'GRANT USAGE ON SCHEMA "runtime" TO "rqc"' in rendered
    assert 'GRANT USAGE ON SCHEMA "content" TO "rqc"' in rendered


def test_schema_names_match_the_declared_sqlalchemy_metadata() -> None:
    """The grant stage must name the schemas the application actually maps."""

    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        content_metadata,
    )
    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    assert {table.schema for table in metadata.sorted_tables} == {RUNTIME_SCHEMA}
    assert {table.schema for table in content_metadata.sorted_tables} == {CONTENT_SCHEMA}
    assert {table.schema for table in admin_metadata.sorted_tables} == {ADMIN_SCHEMA}


def test_every_application_schema_has_grant_coverage() -> None:
    """A new application schema must not ship without grants; this fails loudly if it does."""

    from relationship_quest_chat.adapters.storage.postgres.content_schema import (
        content_metadata,
    )
    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    declared = {
        table.schema
        for table in (
            *metadata.sorted_tables,
            *content_metadata.sorted_tables,
            *admin_metadata.sorted_tables,
        )
        if table.schema is not None
    }
    uncovered = declared - set(GRANTED_SCHEMAS)
    assert uncovered == set(), f"schemas without grant coverage: {sorted(uncovered)}"

    rendered = _rendered()
    for schema in declared:
        assert f'SCHEMA "{schema}"' in rendered


def test_statements_are_derived_from_validated_endpoint_usernames() -> None:
    """Roles come from the parsed DSNs, so no credential is ever interpolated."""

    settings = CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")
    statements = privilege_statements(
        database=settings.target.database,
        owner=settings.owner,
        runtime_role=settings.target.url.username or "",
        content_role=settings.content.url.username or "",
        admin_role=settings.control_plane.url.username or "",
    )
    rendered = "\n".join(statement.as_string(None) for statement in statements)
    assert "secret" not in rendered
    assert all(role in rendered for role in ('"migrator"', '"runtime"', '"publisher"', '"control"'))


def test_privilege_statements_reject_a_blank_role() -> None:
    with pytest.raises(ValueError):
        privilege_statements(
            database="chat",
            owner="migrator",
            runtime_role="",
            content_role="publisher",
            admin_role="control",
        )
    with pytest.raises(ValueError):
        privilege_statements(
            database="chat",
            owner="migrator",
            runtime_role="runtime",
            content_role="publisher",
            admin_role="",
        )


class _FakeCursor:
    def __init__(self, owner: _FakeTargetConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, statement: Any) -> None:
        self._owner.events.append(("execute", statement.as_string(None)))
        if self._owner.fail_on is not None and self._owner.fail_on in statement.as_string(None):
            raise RuntimeError("grant failed for postgresql://migrator:secret@db/chat_canary")


class _FakeTransaction:
    def __init__(self, owner: _FakeTargetConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _FakeTransaction:
        self._owner.events.append(("begin", ""))
        return self

    def __exit__(self, exc_type, _exc, _tb) -> bool:
        self._owner.events.append(("rollback" if exc_type else "commit", ""))
        return False


class _FakeTargetConnection:
    """psycopg-shaped connection recording transaction boundaries and statements."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.events: list[tuple[str, str]] = []
        self.fail_on = fail_on
        self.endpoints: list[Any] = []

    def transaction(self) -> _FakeTransaction:
        return _FakeTransaction(self)

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def __enter__(self) -> _FakeTargetConnection:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


def _connector(connection: _FakeTargetConnection):
    def connect(endpoint: Any) -> _FakeTargetConnection:
        connection.endpoints.append(endpoint)
        return connection

    return connect


@pytest.fixture()
def settings() -> CanaryResetSettings:
    return CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")


def test_grants_run_inside_a_single_transaction(settings) -> None:
    """connect_admin is autocommit, so the grant stage must open an explicit transaction."""

    connection = _FakeTargetConnection()
    _grant_privileges(settings, connect_target=_connector(connection))

    kinds = [kind for kind, _ in connection.events]
    assert kinds[0] == "begin"
    assert kinds[-1] == "commit"
    assert kinds.count("begin") == 1
    assert kinds.count("commit") == 1
    assert kinds.count("execute") == len(
        privilege_statements(
            database="chat",
            owner="migrator",
            runtime_role="runtime",
            content_role="publisher",
            admin_role="control",
        )
    )


def test_a_failed_grant_rolls_the_whole_stage_back(settings) -> None:
    """A partial grant set is worse than none; it looks bootstrapped but is not."""

    connection = _FakeTargetConnection(fail_on='ON ALL TABLES IN SCHEMA "runtime"')
    with pytest.raises(RuntimeError) as excinfo:
        _grant_privileges(settings, connect_target=_connector(connection))

    kinds = [kind for kind, _ in connection.events]
    assert kinds[-1] == "rollback"
    assert "commit" not in kinds
    assert "secret" in str(excinfo.value)  # raw driver error, wrapped by reset_canary


def test_grants_connect_through_the_migration_owner_endpoint(settings) -> None:
    connection = _FakeTargetConnection()
    _grant_privileges(settings, connect_target=_connector(connection))

    assert [endpoint.url.username for endpoint in connection.endpoints] == ["migrator"]


def test_drop_generated_role_refuses_names_outside_the_generated_set() -> None:
    """Cleanup must never be able to drop an operator's real role."""

    from tests.test_canary_reset_integration import ROLE_PREFIX, drop_generated_role

    class _Boom:
        def execute(self, *_args: object) -> object:
            raise AssertionError("must not reach the database")

    for hostile in ("rqc", "postgres", "admin", ""):
        with pytest.raises(AssertionError, match="outside the generated set"):
            drop_generated_role(_Boom(), hostile)
    assert ROLE_PREFIX == "rqc_role_"


def test_drop_generated_role_is_a_no_op_for_a_role_that_was_never_created() -> None:
    """A partially created role set must not abort cleanup for the rest."""

    from tests.test_canary_reset_integration import drop_generated_role

    class _Result:
        def fetchone(self) -> None:
            return None

    class _Absent:
        def __init__(self) -> None:
            self.statements: list[object] = []

        def execute(self, statement: object, *_params: object) -> _Result:
            self.statements.append(statement)
            return _Result()

    connection = _Absent()
    drop_generated_role(connection, "rqc_role_mig_deadbeef")

    # Only the existence probe ran; no DROP was issued.
    assert len(connection.statements) == 1
