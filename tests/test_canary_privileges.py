"""Grant composition and ordering for the canary privilege bootstrap stage."""

from __future__ import annotations

import pytest
from psycopg import sql

from relationship_quest_chat.admin.canary_reset import (
    CONTENT_SCHEMA,
    RUNTIME_SCHEMA,
    CanaryResetSettings,
    privilege_statements,
)
from tests.test_canary_reset import BASE_ENV


def _rendered(owner: str = "migrator", runtime: str = "runtime", content: str = "publisher") -> str:
    statements = privilege_statements(owner=owner, runtime_role=runtime, content_role=content)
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


def test_no_statement_grants_create_or_ownership_to_child_roles() -> None:
    rendered = _rendered()
    assert "CREATE" not in rendered
    assert "OWNER TO" not in rendered
    assert "ALL PRIVILEGES" not in rendered
    assert "WITH GRANT OPTION" not in rendered
    assert "SUPERUSER" not in rendered


def test_every_statement_is_composed_sql_not_a_formatted_string() -> None:
    statements = privilege_statements(owner="o", runtime_role="r", content_role="c")
    assert statements
    assert all(isinstance(statement, sql.Composed | sql.SQL) for statement in statements)


def test_role_identifiers_are_quoted_and_cannot_break_out() -> None:
    """A hostile role name must be neutralised by identifier quoting, not concatenation."""

    hostile = 'evil"; DROP DATABASE rqc; --'
    rendered = _rendered(runtime=hostile)
    assert 'DROP DATABASE rqc' not in rendered.replace('"evil""; DROP DATABASE rqc; --"', "")
    assert '"evil""; DROP DATABASE rqc; --"' in rendered


def test_identical_roles_still_produce_valid_self_grants() -> None:
    """A single-role canary must remain supported."""

    rendered = _rendered(owner="rqc", runtime="rqc", content="rqc")
    assert 'GRANT USAGE ON SCHEMA "runtime" TO "rqc"' in rendered
    assert 'GRANT USAGE ON SCHEMA "content" TO "rqc"' in rendered


def test_schema_names_match_the_deployed_schemas() -> None:
    assert (RUNTIME_SCHEMA, CONTENT_SCHEMA) == ("runtime", "content")


def test_statements_are_derived_from_validated_endpoint_usernames() -> None:
    """Roles come from the parsed DSNs, so no credential is ever interpolated."""

    settings = CanaryResetSettings.from_env(BASE_ENV, confirm_database="chat_canary")
    statements = privilege_statements(
        owner=settings.owner,
        runtime_role=settings.target.url.username or "",
        content_role=settings.content.url.username or "",
    )
    rendered = "\n".join(statement.as_string(None) for statement in statements)
    assert "secret" not in rendered
    assert '"migrator"' in rendered and '"runtime"' in rendered and '"publisher"' in rendered


def test_privilege_statements_reject_a_blank_role() -> None:
    with pytest.raises(ValueError):
        privilege_statements(owner="migrator", runtime_role="", content_role="publisher")
