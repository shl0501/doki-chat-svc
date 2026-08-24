"""Mutable PostgreSQL metadata for the private Admin control plane."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

ADMIN_SCHEMA = "admin"
admin_metadata = sa.MetaData(schema=ADMIN_SCHEMA)


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=nullable,
        server_default=None if nullable else sa.text("now()"),
    )


principals = sa.Table(
    "principals",
    admin_metadata,
    sa.Column("actor_id", sa.Text, primary_key=True),
    sa.Column("status", sa.Text, nullable=False),
    _timestamp("created_at"),
    _timestamp("updated_at"),
    sa.CheckConstraint(
        "char_length(actor_id) BETWEEN 1 AND 128",
        name="ck_admin_principals_actor_id_length",
    ),
    sa.CheckConstraint(
        "status IN ('ACTIVE','INACTIVE')",
        name="ck_admin_principals_status",
    ),
    sa.Index("idx_admin_principals_created", sa.text("created_at DESC"), sa.text("actor_id DESC")),
)

role_bindings = sa.Table(
    "role_bindings",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("role", sa.Text, nullable=False),
    sa.Column(
        "granted_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    _timestamp("granted_at"),
    sa.Column(
        "revoked_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
    ),
    _timestamp("revoked_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_role_bindings_id_length",
    ),
    sa.CheckConstraint(
        "role IN ('AUTHOR','REVIEWER','PROMOTER','PRODUCTION_PUBLISHER','OWNER')",
        name="ck_admin_role_bindings_role",
    ),
    sa.CheckConstraint(
        "(revoked_by IS NULL) = (revoked_at IS NULL)",
        name="ck_admin_role_bindings_revocation",
    ),
    sa.Index(
        "uq_admin_role_bindings_active",
        "actor_id",
        "role",
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    ),
)

content_drafts = sa.Table(
    "content_drafts",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("artifact_uri", sa.Text, nullable=False),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("quest_revision", sa.Text, nullable=False),
    sa.Column("closure_digest", sa.Text),
    sa.Column("closure_report", JSONB(none_as_null=True)),
    sa.Column("release_notes", sa.Text),
    sa.Column(
        "created_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "submitted_by",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
    ),
    _timestamp("created_at"),
    _timestamp("updated_at"),
    _timestamp("validated_at", nullable=True),
    _timestamp("submitted_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_content_drafts_id_length",
    ),
    sa.CheckConstraint(
        "state IN ('DRAFT','VALIDATED','SUBMITTED','APPROVED','REJECTED')",
        name="ck_admin_content_drafts_state",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_content_drafts_version",
    ),
    sa.CheckConstraint(
        "char_length(artifact_uri) BETWEEN 1 AND 500",
        name="ck_admin_content_drafts_artifact_uri_length",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_content_drafts_artifact_sha256",
    ),
    sa.CheckConstraint(
        "char_length(quest_revision) BETWEEN 1 AND 128",
        name="ck_admin_content_drafts_quest_revision_length",
    ),
    sa.CheckConstraint(
        "closure_digest IS NULL OR closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_content_drafts_closure_digest",
    ),
    sa.CheckConstraint(
        "release_notes IS NULL OR char_length(release_notes) <= 2000",
        name="ck_admin_content_drafts_release_notes_length",
    ),
    sa.Index(
        "idx_admin_content_drafts_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
)

draft_reviews = sa.Table(
    "draft_reviews",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "draft_id",
        sa.Text,
        sa.ForeignKey("admin.content_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("decision", sa.Text, nullable=False),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("closure_digest", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=False),
    _timestamp("created_at"),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_draft_reviews_id_length",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_draft_reviews_version",
    ),
    sa.CheckConstraint(
        "decision IN ('APPROVED','REJECTED')",
        name="ck_admin_draft_reviews_decision",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_reviews_artifact_sha256",
    ),
    sa.CheckConstraint(
        "closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_draft_reviews_closure_digest",
    ),
    sa.CheckConstraint(
        "char_length(reason) BETWEEN 1 AND 500",
        name="ck_admin_draft_reviews_reason_length",
    ),
    sa.UniqueConstraint(
        "draft_id",
        "draft_version",
        name="uq_admin_draft_reviews_version",
    ),
)

environment_promotions = sa.Table(
    "environment_promotions",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "draft_id",
        sa.Text,
        sa.ForeignKey("admin.content_drafts.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("draft_version", sa.Integer, nullable=False),
    sa.Column("environment", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "review_id",
        sa.Text,
        sa.ForeignKey("admin.draft_reviews.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("artifact_sha256", sa.Text, nullable=False),
    sa.Column("closure_digest", sa.Text, nullable=False),
    sa.Column("expected_release_id", sa.Text, nullable=False),
    sa.Column("source_environment", sa.Text),
    sa.Column("source_release_id", sa.Text),
    sa.Column("target_release_id", sa.Text),
    sa.Column("verify_status", sa.Text),
    sa.Column("error_code", sa.Text),
    _timestamp("created_at"),
    _timestamp("completed_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_id_length",
    ),
    sa.CheckConstraint(
        "draft_version > 0",
        name="ck_admin_environment_promotions_version",
    ),
    sa.CheckConstraint(
        "state IN ('PENDING','PUBLISHED','CONFLICT','FAILED')",
        name="ck_admin_environment_promotions_state",
    ),
    sa.CheckConstraint(
        "char_length(environment) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_environment_length",
    ),
    sa.CheckConstraint(
        "artifact_sha256 ~ '^[0-9a-f]{64}$'",
        name="ck_admin_environment_promotions_artifact_sha256",
    ),
    sa.CheckConstraint(
        "closure_digest ~ '^[0-9a-f]{64}$'",
        name="ck_admin_environment_promotions_closure_digest",
    ),
    sa.CheckConstraint(
        "(source_environment IS NULL) = (source_release_id IS NULL)",
        name="ck_admin_environment_promotions_source",
    ),
    sa.CheckConstraint(
        "source_environment IS NULL OR char_length(source_environment) BETWEEN 1 AND 128",
        name="ck_admin_environment_promotions_source_environment_length",
    ),
    sa.CheckConstraint(
        "expected_release_id ~ '^release-[0-9a-f]{32}$' AND "
        "(source_release_id IS NULL OR source_release_id ~ '^release-[0-9a-f]{32}$') "
        "AND (target_release_id IS NULL OR target_release_id ~ '^release-[0-9a-f]{32}$')",
        name="ck_admin_environment_promotions_release_ids",
    ),
    sa.CheckConstraint(
        "verify_status IS NULL OR verify_status IN ('PASSED','FAILED')",
        name="ck_admin_environment_promotions_verify_status",
    ),
    sa.CheckConstraint(
        "error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
        name="ck_admin_environment_promotions_error_code",
    ),
    sa.CheckConstraint(
        "(state = 'PENDING' AND completed_at IS NULL) OR "
        "(state <> 'PENDING' AND completed_at IS NOT NULL)",
        name="ck_admin_environment_promotions_completion",
    ),
    sa.Index(
        "idx_admin_environment_promotions_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
)

idempotency_records = sa.Table(
    "idempotency_records",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("operation", sa.Text, nullable=False),
    sa.Column("idempotency_key", sa.Text, nullable=False),
    sa.Column("request_hash", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=False),
    sa.Column("status_code", sa.Integer),
    sa.Column("response_body", JSONB(none_as_null=True)),
    sa.Column("resource_type", sa.Text),
    sa.Column("resource_id", sa.Text),
    _timestamp("created_at"),
    _timestamp("completed_at", nullable=True),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_idempotency_records_id_length",
    ),
    sa.CheckConstraint(
        "char_length(operation) BETWEEN 1 AND 128",
        name="ck_admin_idempotency_records_operation_length",
    ),
    sa.CheckConstraint(
        "char_length(idempotency_key) BETWEEN 1 AND 200",
        name="ck_admin_idempotency_records_key_length",
    ),
    sa.CheckConstraint(
        "request_hash ~ '^[0-9a-f]{64}$'",
        name="ck_admin_idempotency_records_request_hash",
    ),
    sa.CheckConstraint(
        "state IN ('IN_PROGRESS','COMPLETED')",
        name="ck_admin_idempotency_records_state",
    ),
    sa.CheckConstraint(
        "status_code IS NULL OR status_code BETWEEN 100 AND 599",
        name="ck_admin_idempotency_records_status_code",
    ),
    sa.CheckConstraint(
        "(resource_type IS NULL) = (resource_id IS NULL) AND "
        "(resource_type IS NULL OR (char_length(resource_type) BETWEEN 1 AND 128 "
        "AND char_length(resource_id) BETWEEN 1 AND 128))",
        name="ck_admin_idempotency_records_resource_length",
    ),
    sa.CheckConstraint(
        "(state = 'IN_PROGRESS' AND status_code IS NULL AND response_body IS NULL "
        "AND completed_at IS NULL) OR "
        "(state = 'COMPLETED' AND status_code IS NOT NULL AND response_body IS NOT NULL "
        "AND completed_at IS NOT NULL)",
        name="ck_admin_idempotency_records_completion",
    ),
    sa.UniqueConstraint(
        "actor_id",
        "operation",
        "idempotency_key",
        name="uq_admin_idempotency_records_scope",
    ),
)

audit_events = sa.Table(
    "audit_events",
    admin_metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "actor_id",
        sa.Text,
        sa.ForeignKey("admin.principals.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column("action", sa.Text, nullable=False),
    sa.Column("target_type", sa.Text, nullable=False),
    sa.Column("target_id", sa.Text, nullable=False),
    sa.Column("request_id", sa.Text),
    sa.Column("idempotency_key", sa.Text),
    sa.Column("metadata", JSONB, nullable=False),
    _timestamp("created_at"),
    sa.CheckConstraint(
        "char_length(id) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_id_length",
    ),
    sa.CheckConstraint(
        "char_length(action) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_action_length",
    ),
    sa.CheckConstraint(
        "char_length(target_type) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_target_type_length",
    ),
    sa.CheckConstraint(
        "char_length(target_id) BETWEEN 1 AND 128",
        name="ck_admin_audit_events_target_id_length",
    ),
    sa.CheckConstraint(
        "(request_id IS NULL OR char_length(request_id) BETWEEN 1 AND 200) AND "
        "(idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 200)",
        name="ck_admin_audit_events_correlation_length",
    ),
    sa.Index(
        "idx_admin_audit_events_created",
        sa.text("created_at DESC"),
        sa.text("id DESC"),
    ),
    sa.Index("idx_admin_audit_events_actor", "actor_id"),
    sa.Index("idx_admin_audit_events_target", "target_type", "target_id"),
)


__all__ = [
    "ADMIN_SCHEMA",
    "admin_metadata",
    "audit_events",
    "content_drafts",
    "draft_reviews",
    "environment_promotions",
    "idempotency_records",
    "principals",
    "role_bindings",
]
