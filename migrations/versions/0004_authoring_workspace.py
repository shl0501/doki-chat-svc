"""Add the Admin character-authoring workspace and evidence lineage.

Revision ID: 0004_authoring_workspace
Revises: 0003_ordered_terminal_delivery
Create Date: 2026-09-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_authoring_workspace"
down_revision = "0003_ordered_terminal_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "authoring_projects",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("platform_character_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column(
            "character_uid",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            unique=True,
        ),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("workspace_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("latest_revision_id", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "state IN ('ACTIVE','ARCHIVED')",
            name="ck_admin_authoring_projects_state",
        ),
        sa.CheckConstraint(
            "workspace_version > 0",
            name="ck_admin_authoring_projects_version",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_authoring_projects_created_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_authoring_projects_updated_by_principals",
            ondelete="RESTRICT",
        ),
        schema="admin",
    )
    op.create_table(
        "authoring_documents",
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("document_key", sa.Text(), nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        sa.Column("body_sha256", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "body_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_admin_authoring_documents_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["admin.authoring_projects.id"],
            name="fk_admin_authoring_documents_project_id_projects",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "project_id",
            "document_type",
            "document_key",
            name="pk_admin_authoring_documents",
        ),
        schema="admin",
    )
    op.create_table(
        "authoring_revisions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("previous_revision_id", sa.Text(), nullable=True),
        sa.Column("change_type", sa.Text(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=True),
        sa.Column("snapshot_digest", sa.Text(), nullable=False),
        sa.Column(
            "validation_state",
            sa.Text(),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("validation_report", postgresql.JSONB(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "revision_number > 0",
            name="ck_admin_authoring_revisions_number",
        ),
        sa.CheckConstraint(
            "change_type IN "
            "('INITIAL_CHARACTER','CHARACTER_REVISION','CHAPTER_REVISION','QUEST_REVISION')",
            name="ck_admin_authoring_revisions_change_type",
        ),
        sa.CheckConstraint(
            "snapshot_digest ~ '^[0-9a-f]{64}$'",
            name="ck_admin_authoring_revisions_snapshot_digest",
        ),
        sa.CheckConstraint(
            "validation_state IN ('PENDING','VALIDATED','INVALID')",
            name="ck_admin_authoring_revisions_validation_state",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_authoring_revisions_created_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["previous_revision_id"],
            ["admin.authoring_revisions.id"],
            name="fk_admin_authoring_revisions_previous_revision",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["admin.authoring_projects.id"],
            name="fk_admin_authoring_revisions_project_id_projects",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "project_id",
            "revision_number",
            name="uq_admin_authoring_revisions_number",
        ),
        schema="admin",
    )
    op.create_foreign_key(
        "fk_admin_authoring_projects_latest_revision",
        "authoring_projects",
        "authoring_revisions",
        ["latest_revision_id"],
        ["id"],
        source_schema="admin",
        referent_schema="admin",
        ondelete="RESTRICT",
    )
    op.create_table(
        "authoring_revision_documents",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("revision_id", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("document_key", sa.Text(), nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        sa.Column("body_sha256", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "body_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_admin_revision_documents_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["admin.authoring_revisions.id"],
            name="fk_admin_revision_documents_revision_id_revisions",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "revision_id",
            "document_type",
            "document_key",
            name="uq_admin_revision_documents_key",
        ),
        schema="admin",
    )

    op.add_column(
        "content_drafts",
        sa.Column("authoring_revision_id", sa.Text(), nullable=True),
        schema="admin",
    )
    op.add_column(
        "content_drafts",
        sa.Column("evidence_digest", sa.Text(), nullable=True),
        schema="admin",
    )
    op.create_foreign_key(
        "fk_admin_content_drafts_authoring_revision",
        "content_drafts",
        "authoring_revisions",
        ["authoring_revision_id"],
        ["id"],
        source_schema="admin",
        referent_schema="admin",
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_admin_content_drafts_evidence_digest",
        "content_drafts",
        "evidence_digest IS NULL OR evidence_digest ~ '^[0-9a-f]{64}$'",
        schema="admin",
    )
    op.add_column(
        "draft_reviews",
        sa.Column("evidence_digest", sa.Text(), nullable=True),
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_draft_reviews_evidence_digest",
        "draft_reviews",
        "evidence_digest IS NULL OR evidence_digest ~ '^[0-9a-f]{64}$'",
        schema="admin",
    )
    op.create_table(
        "draft_evidence",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("draft_id", sa.Text(), nullable=False),
        sa.Column("authoring_revision_id", sa.Text(), nullable=False),
        sa.Column("scenario", sa.Text(), nullable=False),
        sa.Column("target_chapter_uid", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_by", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_admin_draft_evidence_content_sha256",
        ),
        sa.CheckConstraint(
            "(deleted_by IS NULL) = (deleted_at IS NULL)",
            name="ck_admin_draft_evidence_deletion",
        ),
        sa.ForeignKeyConstraint(
            ["authoring_revision_id"],
            ["admin.authoring_revisions.id"],
            name="fk_admin_draft_evidence_authoring_revision",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_draft_evidence_created_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_draft_evidence_deleted_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["admin.content_drafts.id"],
            name="fk_admin_draft_evidence_draft_id_drafts",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "draft_id",
            "content_sha256",
            name="uq_admin_draft_evidence_digest",
        ),
        schema="admin",
    )
    op.create_index(
        "idx_admin_draft_evidence_active",
        "draft_evidence",
        ["draft_id", "scenario"],
        unique=False,
        schema="admin",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.add_column(
        "environment_promotions",
        sa.Column("authoring_revision_id", sa.Text(), nullable=True),
        schema="admin",
    )
    op.add_column(
        "environment_promotions",
        sa.Column("planned_manifest_hash", sa.Text(), nullable=True),
        schema="admin",
    )
    op.create_foreign_key(
        "fk_admin_environment_promotions_authoring_revision",
        "environment_promotions",
        "authoring_revisions",
        ["authoring_revision_id"],
        ["id"],
        source_schema="admin",
        referent_schema="admin",
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_admin_environment_promotions_planned_manifest_hash",
        "environment_promotions",
        "planned_manifest_hash IS NULL OR planned_manifest_hash ~ '^[0-9a-f]{64}$'",
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_environment_promotions_recovery_identity",
        "environment_promotions",
        "(authoring_revision_id IS NULL) = (planned_manifest_hash IS NULL)",
        schema="admin",
    )
    op.add_column(
        "environment_promotions",
        sa.Column(
            "platform_sync_state",
            sa.Text(),
            nullable=False,
            server_default="NOT_REQUESTED",
        ),
        schema="admin",
    )
    op.add_column(
        "environment_promotions",
        sa.Column("platform_sync_error_code", sa.Text(), nullable=True),
        schema="admin",
    )
    op.add_column(
        "environment_promotions",
        sa.Column("platform_synced_at", sa.DateTime(timezone=True), nullable=True),
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_environment_promotions_platform_sync_state",
        "environment_promotions",
        "platform_sync_state IN ('NOT_REQUESTED','PENDING','SYNCED','FAILED')",
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_environment_promotions_platform_sync_error_code",
        "environment_promotions",
        "platform_sync_error_code IS NULL OR platform_sync_error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_environment_promotions_platform_sync_completion",
        "environment_promotions",
        "(platform_sync_state IN ('NOT_REQUESTED','PENDING') "
        "AND platform_sync_error_code IS NULL AND platform_synced_at IS NULL) OR "
        "(platform_sync_state = 'SYNCED' AND platform_sync_error_code IS NULL "
        "AND platform_synced_at IS NOT NULL) OR "
        "(platform_sync_state = 'FAILED' AND platform_sync_error_code IS NOT NULL "
        "AND platform_synced_at IS NULL)",
        schema="admin",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_admin_environment_promotions_platform_sync_completion",
        "environment_promotions",
        schema="admin",
        type_="check",
    )
    op.drop_constraint(
        "ck_admin_environment_promotions_platform_sync_error_code",
        "environment_promotions",
        schema="admin",
        type_="check",
    )
    op.drop_constraint(
        "ck_admin_environment_promotions_platform_sync_state",
        "environment_promotions",
        schema="admin",
        type_="check",
    )
    op.drop_column("environment_promotions", "platform_synced_at", schema="admin")
    op.drop_column("environment_promotions", "platform_sync_error_code", schema="admin")
    op.drop_column("environment_promotions", "platform_sync_state", schema="admin")
    op.drop_constraint(
        "ck_admin_environment_promotions_recovery_identity",
        "environment_promotions",
        schema="admin",
        type_="check",
    )
    op.drop_constraint(
        "ck_admin_environment_promotions_planned_manifest_hash",
        "environment_promotions",
        schema="admin",
        type_="check",
    )
    op.drop_constraint(
        "fk_admin_environment_promotions_authoring_revision",
        "environment_promotions",
        schema="admin",
        type_="foreignkey",
    )
    op.drop_column("environment_promotions", "planned_manifest_hash", schema="admin")
    op.drop_column("environment_promotions", "authoring_revision_id", schema="admin")

    op.drop_index(
        "idx_admin_draft_evidence_active",
        table_name="draft_evidence",
        schema="admin",
    )
    op.drop_table("draft_evidence", schema="admin")
    op.drop_constraint(
        "ck_admin_draft_reviews_evidence_digest",
        "draft_reviews",
        schema="admin",
        type_="check",
    )
    op.drop_column("draft_reviews", "evidence_digest", schema="admin")
    op.drop_constraint(
        "ck_admin_content_drafts_evidence_digest",
        "content_drafts",
        schema="admin",
        type_="check",
    )
    op.drop_constraint(
        "fk_admin_content_drafts_authoring_revision",
        "content_drafts",
        schema="admin",
        type_="foreignkey",
    )
    op.drop_column("content_drafts", "evidence_digest", schema="admin")
    op.drop_column("content_drafts", "authoring_revision_id", schema="admin")

    op.drop_table("authoring_revision_documents", schema="admin")
    op.drop_constraint(
        "fk_admin_authoring_projects_latest_revision",
        "authoring_projects",
        schema="admin",
        type_="foreignkey",
    )
    op.drop_table("authoring_revisions", schema="admin")
    op.drop_table("authoring_documents", schema="admin")
    op.drop_table("authoring_projects", schema="admin")
