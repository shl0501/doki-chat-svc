from __future__ import annotations

from collections.abc import Mapping

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.conftest import _REPO_ROOT

pytestmark = pytest.mark.pg

EXPECTED_ADMIN_TABLES = {
    "principals",
    "role_bindings",
    "content_drafts",
    "draft_reviews",
    "environment_promotions",
    "idempotency_records",
    "audit_events",
}


def _constraint_definitions(engine: sa.Engine, table: str) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT conname, pg_get_constraintdef(oid) AS definition "
                "FROM pg_constraint "
                "WHERE conrelid = CAST(:table AS regclass)"
            ),
            {"table": f"admin.{table}"},
        ).mappings()
        return {str(row["conname"]): str(row["definition"]) for row in rows}


def _schema_signature(engine: sa.Engine, schema: str) -> tuple[tuple[str, int], ...]:
    inspector = sa.inspect(engine)
    tables = sorted(inspector.get_table_names(schema=schema))
    with engine.connect() as connection:
        return tuple(
            (
                table,
                int(
                    connection.execute(
                        sa.text(f'SELECT count(*) FROM "{schema}"."{table}"')
                    ).scalar_one()
                ),
            )
            for table in tables
        )


def test_admin_migration_creates_exact_table_set(pg_engine: sa.Engine) -> None:
    inspector = sa.inspect(pg_engine)

    assert inspector.has_schema("admin")
    assert set(inspector.get_table_names(schema="admin")) == EXPECTED_ADMIN_TABLES


def test_admin_migration_enforces_active_role_and_terminal_review_uniqueness(
    pg_engine: sa.Engine,
) -> None:
    inspector = sa.inspect(pg_engine)
    role_indexes = {
        index["name"]: index for index in inspector.get_indexes("role_bindings", schema="admin")
    }
    review_uniques = {
        constraint["name"]: tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints(
            "draft_reviews",
            schema="admin",
        )
    }

    active = role_indexes["uq_admin_role_bindings_active"]
    assert active["unique"] is True
    assert tuple(active["column_names"]) == ("actor_id", "role")
    assert "revoked_at IS NULL" in active["dialect_options"]["postgresql_where"]
    assert review_uniques["uq_admin_draft_reviews_version"] == (
        "draft_id",
        "draft_version",
    )


@pytest.mark.parametrize(
    ("table", "constraint", "required_fragments"),
    (
        ("principals", "ck_admin_principals_status", ("ACTIVE", "INACTIVE")),
        (
            "role_bindings",
            "ck_admin_role_bindings_role",
            ("AUTHOR", "REVIEWER", "PROMOTER", "PRODUCTION_PUBLISHER", "OWNER"),
        ),
        (
            "content_drafts",
            "ck_admin_content_drafts_state",
            ("DRAFT", "VALIDATED", "SUBMITTED", "APPROVED", "REJECTED"),
        ),
        (
            "draft_reviews",
            "ck_admin_draft_reviews_decision",
            ("APPROVED", "REJECTED"),
        ),
        (
            "environment_promotions",
            "ck_admin_environment_promotions_state",
            ("PENDING", "PUBLISHED", "CONFLICT", "FAILED"),
        ),
        (
            "idempotency_records",
            "ck_admin_idempotency_records_state",
            ("IN_PROGRESS", "COMPLETED"),
        ),
    ),
)
def test_admin_migration_installs_fixed_vocabularies(
    pg_engine: sa.Engine,
    table: str,
    constraint: str,
    required_fragments: tuple[str, ...],
) -> None:
    definition = _constraint_definitions(pg_engine, table)[constraint]

    assert all(fragment in definition for fragment in required_fragments)


@pytest.mark.parametrize(
    ("table", "constraint"),
    (
        ("content_drafts", "ck_admin_content_drafts_artifact_sha256"),
        ("content_drafts", "ck_admin_content_drafts_closure_digest"),
        ("draft_reviews", "ck_admin_draft_reviews_artifact_sha256"),
        ("draft_reviews", "ck_admin_draft_reviews_closure_digest"),
        ("environment_promotions", "ck_admin_environment_promotions_artifact_sha256"),
        ("environment_promotions", "ck_admin_environment_promotions_closure_digest"),
        ("idempotency_records", "ck_admin_idempotency_records_request_hash"),
    ),
)
def test_admin_migration_enforces_lowercase_sha256(
    pg_engine: sa.Engine,
    table: str,
    constraint: str,
) -> None:
    assert "[0-9a-f]{64}" in _constraint_definitions(pg_engine, table)[constraint]


@pytest.mark.parametrize(
    ("table", "constraint", "required_fragments"),
    (
        ("role_bindings", "ck_admin_role_bindings_id_length", ("char_length(id)", "128")),
        ("content_drafts", "ck_admin_content_drafts_id_length", ("char_length(id)", "128")),
        ("draft_reviews", "ck_admin_draft_reviews_id_length", ("char_length(id)", "128")),
        (
            "environment_promotions",
            "ck_admin_environment_promotions_id_length",
            ("char_length(id)", "128"),
        ),
        (
            "environment_promotions",
            "ck_admin_environment_promotions_release_ids",
            ("release-", "[0-9a-f]{32}"),
        ),
        (
            "environment_promotions",
            "ck_admin_environment_promotions_error_code",
            ("[A-Z][A-Z0-9_]{0,63}",),
        ),
        (
            "idempotency_records",
            "ck_admin_idempotency_records_id_length",
            ("char_length(id)", "128"),
        ),
        (
            "idempotency_records",
            "ck_admin_idempotency_records_resource_length",
            ("resource_type", "resource_id", "128"),
        ),
        ("audit_events", "ck_admin_audit_events_id_length", ("char_length(id)", "128")),
        (
            "audit_events",
            "ck_admin_audit_events_correlation_length",
            ("request_id", "idempotency_key", "200"),
        ),
    ),
)
def test_admin_migration_bounds_persisted_identifiers_and_codes(
    pg_engine: sa.Engine,
    table: str,
    constraint: str,
    required_fragments: tuple[str, ...],
) -> None:
    definition = _constraint_definitions(pg_engine, table)[constraint]

    assert all(fragment in definition for fragment in required_fragments)


def test_admin_migration_uses_restricted_principal_foreign_keys(
    pg_engine: sa.Engine,
) -> None:
    inspector = sa.inspect(pg_engine)
    expected: Mapping[str, set[str]] = {
        "role_bindings": {"actor_id", "granted_by", "revoked_by"},
        "content_drafts": {"created_by", "submitted_by"},
        "draft_reviews": {"actor_id"},
        "environment_promotions": {"actor_id"},
        "idempotency_records": {"actor_id"},
        "audit_events": {"actor_id"},
    }

    for table, columns in expected.items():
        foreign_keys = inspector.get_foreign_keys(table, schema="admin")
        principal_keys = {
            tuple(key["constrained_columns"])[0]
            for key in foreign_keys
            if key["referred_schema"] == "admin" and key["referred_table"] == "principals"
        }
        assert columns <= principal_keys
        assert all(
            key["options"].get("ondelete") == "RESTRICT"
            for key in foreign_keys
            if tuple(key["constrained_columns"])[0] in columns
        )


def test_admin_downgrade_removes_only_admin_and_reupgrade_is_isolated(
    pg_engine: sa.Engine,
) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    content_before = _schema_signature(pg_engine, "content")
    runtime_at_admin_head: tuple[tuple[str, int], ...] = ()
    admin_exists_after_downgrade = True
    content_after_downgrade: tuple[tuple[str, int], ...] = ()
    runtime_after_downgrade: tuple[tuple[str, int], ...] = ()

    try:
        command.downgrade(config, "0015_admin_control_plane")
        runtime_at_admin_head = _schema_signature(pg_engine, "runtime")
        command.downgrade(config, "0014_assessment_lease_fencing")
        admin_exists_after_downgrade = sa.inspect(pg_engine).has_schema("admin")
        content_after_downgrade = _schema_signature(pg_engine, "content")
        runtime_after_downgrade = _schema_signature(pg_engine, "runtime")
    finally:
        command.upgrade(config, "head")

    assert admin_exists_after_downgrade is False
    assert content_after_downgrade == content_before
    assert runtime_after_downgrade == runtime_at_admin_head
    assert set(sa.inspect(pg_engine).get_table_names(schema="admin")) == EXPECTED_ADMIN_TABLES
