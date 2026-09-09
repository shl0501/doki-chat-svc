from __future__ import annotations

from collections.abc import Mapping

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.admin_schema import (
    authoring_projects,
    environment_promotions,
)
from tests.conftest import _REPO_ROOT

pytestmark = pytest.mark.pg

EXPECTED_ADMIN_TABLES = {
    "authoring_documents",
    "authoring_projects",
    "authoring_revision_documents",
    "authoring_revisions",
    "principals",
    "role_bindings",
    "content_drafts",
    "draft_evidence",
    "draft_reviews",
    "environment_promotions",
    "idempotency_records",
    "audit_events",
}


def test_authoring_follows_remote_runtime_head() -> None:
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    assert scripts.get_heads() == ["0014_lifecycle_commands"]
    assert scripts.get_revision("0014_lifecycle_commands").down_revision == (
        "0013_session_aliases"
    )
    assert scripts.get_revision("0010_generation_terminal_index").down_revision == (
        "0009_assessment_projection"
    )
    assert scripts.get_revision("0009_assessment_projection").down_revision == (
        "0008_run_voice_id"
    )
    assert scripts.get_revision("0008_run_voice_id").down_revision == (
        "0007_authoring_workspace"
    )
    assert scripts.get_revision("0007_authoring_workspace").down_revision == (
        "0006_drop_quest_playthroughs"
    )
    assert all(len(item.revision) <= 32 for item in scripts.walk_revisions())


def test_authoring_metadata_declares_durable_promotion_recovery_identity() -> None:
    assert {
        "authoring_revision_id",
        "planned_manifest_hash",
    } <= set(environment_promotions.c.keys())
    revision_fk = next(
        key
        for key in environment_promotions.foreign_keys
        if key.parent.name == "authoring_revision_id"
    )
    assert revision_fk.target_fullname == "admin.authoring_revisions.id"
    assert revision_fk.ondelete == "RESTRICT"
    constraints = {constraint.name for constraint in environment_promotions.constraints}
    assert "ck_admin_environment_promotions_planned_manifest_hash" in constraints
    assert "ck_admin_environment_promotions_recovery_identity" in constraints


def test_authoring_metadata_declares_durable_project_modifier_identity() -> None:
    assert "updated_by" in authoring_projects.c
    modifier_fk = next(
        key for key in authoring_projects.foreign_keys if key.parent.name == "updated_by"
    )
    assert modifier_fk.target_fullname == "admin.principals.actor_id"
    assert modifier_fk.ondelete == "RESTRICT"


def _columns(engine: sa.Engine, table: str) -> dict[str, dict[str, object]]:
    return {
        str(column["name"]): column
        for column in sa.inspect(engine).get_columns(table, schema="admin")
    }


def _constraints(engine: sa.Engine, table: str) -> set[str]:
    inspector = sa.inspect(engine)
    return {
        str(constraint["name"])
        for constraint in (
            inspector.get_check_constraints(table, schema="admin")
            + inspector.get_unique_constraints(table, schema="admin")
        )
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


def test_authoring_workspace_tables_exist(pg_engine: sa.Engine) -> None:
    names = set(sa.inspect(pg_engine).get_table_names(schema="admin"))

    assert {
        "authoring_projects",
        "authoring_documents",
        "authoring_revisions",
        "authoring_revision_documents",
        "draft_evidence",
    } <= names


def test_authoring_project_modifier_is_required_and_references_principals(
    pg_engine: sa.Engine,
) -> None:
    columns = _columns(pg_engine, "authoring_projects")
    assert columns["updated_by"]["nullable"] is False
    foreign_keys = {
        tuple(key["constrained_columns"]): key
        for key in sa.inspect(pg_engine).get_foreign_keys("authoring_projects", schema="admin")
    }
    modifier = foreign_keys[("updated_by",)]
    assert modifier["referred_table"] == "principals"
    assert modifier["options"].get("ondelete") == "RESTRICT"


def test_revision_documents_are_immutable_by_contract(pg_engine: sa.Engine) -> None:
    constraints = _constraints(pg_engine, "authoring_revision_documents")

    assert "uq_admin_revision_documents_key" in constraints
    assert "ck_admin_revision_documents_sha256" in constraints


def test_evidence_deletion_is_auditable(pg_engine: sa.Engine) -> None:
    columns = _columns(pg_engine, "draft_evidence")

    assert {"deleted_at", "deleted_by", "content_sha256"} <= columns.keys()
    assert columns["deleted_at"]["nullable"] is True
    assert columns["deleted_by"]["nullable"] is True


def test_authoring_extensions_pin_revision_evidence_and_platform_sync(
    pg_engine: sa.Engine,
) -> None:
    drafts = _columns(pg_engine, "content_drafts")
    reviews = _columns(pg_engine, "draft_reviews")
    promotions = _columns(pg_engine, "environment_promotions")

    assert {"authoring_revision_id", "evidence_digest"} <= drafts.keys()
    assert "evidence_digest" in reviews
    assert {
        "authoring_revision_id",
        "planned_manifest_hash",
        "platform_sync_state",
        "platform_sync_error_code",
        "platform_synced_at",
    } <= promotions.keys()

    draft_foreign_keys = {
        tuple(key["constrained_columns"]): key
        for key in sa.inspect(pg_engine).get_foreign_keys("content_drafts", schema="admin")
    }
    revision_key = draft_foreign_keys[("authoring_revision_id",)]
    assert revision_key["referred_table"] == "authoring_revisions"
    assert revision_key["options"].get("ondelete") == "RESTRICT"

    promotion_foreign_keys = {
        tuple(key["constrained_columns"]): key
        for key in sa.inspect(pg_engine).get_foreign_keys("environment_promotions", schema="admin")
    }
    promotion_revision_key = promotion_foreign_keys[("authoring_revision_id",)]
    assert promotion_revision_key["referred_table"] == "authoring_revisions"
    assert promotion_revision_key["options"].get("ondelete") == "RESTRICT"
    assert promotions["authoring_revision_id"]["nullable"] is True
    assert promotions["planned_manifest_hash"]["nullable"] is True
    constraints = _constraint_definitions(pg_engine, "environment_promotions")
    assert "[0-9a-f]{64}" in constraints["ck_admin_environment_promotions_planned_manifest_hash"]
    assert (
        "authoring_revision_id" in constraints["ck_admin_environment_promotions_recovery_identity"]
    )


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


def test_authoring_downgrade_to_remote_head_and_reupgrade_restores_admin_schema(
    pg_engine: sa.Engine,
) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    try:
        command.downgrade(config, "0006_drop_quest_playthroughs")
        names = set(sa.inspect(pg_engine).get_table_names(schema="admin"))
        assert {
            "authoring_projects",
            "authoring_documents",
            "authoring_revisions",
            "authoring_revision_documents",
            "draft_evidence",
        }.isdisjoint(names)
    finally:
        command.upgrade(config, "head")

    assert set(sa.inspect(pg_engine).get_table_names(schema="admin")) == EXPECTED_ADMIN_TABLES
