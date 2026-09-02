"""Create the initial Aggregate content, runtime, and admin schemas.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-09-01
"""

# ruff: noqa: E501 -- frozen DDL keeps PostgreSQL check expressions intact

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema("content"))
    op.execute(sa.schema.CreateSchema("runtime"))
    op.execute(sa.schema.CreateSchema("admin"))
    op.create_table(
        "characters",
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("character_uid", name="pk_content_characters"),
        schema="content",
    )
    op.create_table(
        "content_releases",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("previous_release_id", sa.Text(), nullable=True),
        sa.Column("source_commit", sa.Text(), nullable=True),
        sa.Column("manifest_hash", sa.Text(), nullable=False),
        sa.Column("published_by", sa.Text(), nullable=True),
        sa.Column(
            "published_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "manifest_hash ~ '^[0-9a-f]{64}$'", name="ck_content_releases_manifest_hash"
        ),
        sa.ForeignKeyConstraint(
            ["previous_release_id"],
            ["content.content_releases.id"],
            name="fk_content_releases_previous",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_content_content_releases"),
        schema="content",
    )
    op.create_table(
        "generation_profile_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_content_generation_profile_versions_payload_hash",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_content_generation_profile_versions"),
        sa.UniqueConstraint("revision", name="uq_generation_profile_versions_revision"),
        schema="content",
    )
    op.create_table(
        "chapters",
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["character_uid"],
            ["content.characters.character_uid"],
            name="fk_content_chapters_character",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("chapter_uid", name="pk_content_chapters"),
        sa.UniqueConstraint(
            "chapter_uid", "character_uid", name="uq_content_chapters_owner_projection"
        ),
        schema="content",
    )
    op.create_table(
        "character_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("tagline", sa.Text(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("persona", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "payload_hash ~ '^[0-9a-f]{64}$'", name="ck_content_character_versions_payload_hash"
        ),
        sa.ForeignKeyConstraint(
            ["character_uid"],
            ["content.characters.character_uid"],
            name="fk_content_character_versions_character",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_content_character_versions"),
        sa.UniqueConstraint(
            "character_uid", "revision", name="uq_character_versions_owner_revision"
        ),
        sa.UniqueConstraint(
            "id", "character_uid", "display_order", name="uq_character_versions_release_projection"
        ),
        schema="content",
    )
    op.create_table(
        "content_release_head",
        sa.Column("singleton", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("release_id", sa.Text(), nullable=False),
        sa.CheckConstraint("singleton = 1", name="ck_content_release_head_singleton"),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["content.content_releases.id"],
            name="fk_content_release_head_release",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("singleton", name="pk_content_content_release_head"),
        schema="content",
    )
    op.create_table(
        "chapter_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("source_chapter_revision", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=True),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("turn_limit", sa.Integer(), nullable=False),
        sa.Column("entry_stage", sa.Text(), nullable=False),
        sa.Column("kernel_ready", sa.Boolean(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "payload_hash ~ '^[0-9a-f]{64}$'", name="ck_content_chapter_versions_payload_hash"
        ),
        sa.ForeignKeyConstraint(
            ["chapter_uid"],
            ["content.chapters.chapter_uid"],
            name="fk_content_chapter_versions_chapter",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_content_chapter_versions"),
        sa.UniqueConstraint("chapter_uid", "revision", name="uq_chapter_versions_owner_revision"),
        sa.UniqueConstraint(
            "id", "chapter_uid", "number", name="uq_chapter_versions_release_projection"
        ),
        schema="content",
    )
    op.create_table(
        "release_characters",
        sa.Column("release_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.Column("character_version_id", sa.BigInteger(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["character_uid"],
            ["content.characters.character_uid"],
            name="fk_content_release_characters_character",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["character_version_id", "character_uid", "display_order"],
            [
                "content.character_versions.id",
                "content.character_versions.character_uid",
                "content.character_versions.display_order",
            ],
            name="fk_content_release_characters_version_projection",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["content.content_releases.id"],
            name="fk_content_release_characters_release",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "character_uid", name="pk_content_release_characters"
        ),
        sa.UniqueConstraint(
            "release_id",
            "character_uid",
            "character_version_id",
            name="uq_release_characters_snapshot_target",
        ),
        schema="content",
    )
    op.create_index(
        "idx_release_characters_page",
        "release_characters",
        ["release_id", "display_order", "character_uid"],
        unique=False,
        schema="content",
    )
    op.create_table(
        "release_chapters",
        sa.Column("release_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("chapter_version_id", sa.BigInteger(), nullable=False),
        sa.Column("generation_profile_version_id", sa.BigInteger(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chapter_uid", "character_uid"],
            ["content.chapters.chapter_uid", "content.chapters.character_uid"],
            name="fk_content_release_chapters_chapter_owner",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["chapter_version_id", "chapter_uid", "number"],
            [
                "content.chapter_versions.id",
                "content.chapter_versions.chapter_uid",
                "content.chapter_versions.number",
            ],
            name="fk_content_release_chapters_version_projection",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["generation_profile_version_id"],
            ["content.generation_profile_versions.id"],
            name="fk_content_release_chapters_generation_profile_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "character_uid"],
            ["content.release_characters.release_id", "content.release_characters.character_uid"],
            name="fk_content_release_chapters_release_character",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "release_id", "character_uid", "chapter_uid", name="pk_content_release_chapters"
        ),
        sa.UniqueConstraint(
            "release_id",
            "character_uid",
            "chapter_uid",
            "chapter_version_id",
            "generation_profile_version_id",
            name="uq_release_chapters_snapshot_target",
        ),
        schema="content",
    )
    op.create_index(
        "idx_release_chapters_character",
        "release_chapters",
        ["release_id", "character_uid", "number", "chapter_uid"],
        unique=False,
        schema="content",
    )
    op.create_table(
        "quest_playthroughs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.Column("content_release_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'ACTIVE'"), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_activity_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'COMPLETED' AND completed_at IS NOT NULL) OR (status <> 'COMPLETED' AND completed_at IS NULL)",
            name="ck_quest_playthroughs_completion",
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE','COMPLETED','ABANDONED')", name="ck_quest_playthroughs_status"
        ),
        sa.ForeignKeyConstraint(
            ["content_release_id"],
            ["content.content_releases.id"],
            name="fk_quest_playthroughs_content_release",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "content_release_id", name="uq_quest_playthroughs_id_release"),
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_activity",
        "quest_playthroughs",
        ["user_id", sa.literal_column("last_activity_at DESC")],
        unique=False,
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_character",
        "quest_playthroughs",
        ["user_id", "character_uid", "status"],
        unique=False,
        schema="runtime",
    )
    op.create_index(
        "uq_quest_playthroughs_active",
        "quest_playthroughs",
        ["user_id", "character_uid"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_table(
        "chapter_runs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("playthrough_id", sa.Text(), nullable=False),
        sa.Column("content_release_id", sa.Text(), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("meeting_context", sa.Text(), nullable=True),
        sa.Column("voice_set", sa.Text(), nullable=True),
        sa.Column("user_display_name", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'ACTIVE'"), nullable=False),
        sa.Column("current_turn_no", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "assessed_through_turn", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("opening_dialogue", sa.Text(), nullable=True),
        sa.Column("state_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("carryover_from_run_id", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED')",
            name="ck_chapter_runs_status",
        ),
        sa.ForeignKeyConstraint(
            ["carryover_from_run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["playthrough_id", "content_release_id"],
            ["runtime.quest_playthroughs.id", "runtime.quest_playthroughs.content_release_id"],
            name="fk_chapter_runs_playthrough_release",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "content_release_id", name="uq_chapter_runs_id_release"),
        schema="runtime",
    )
    op.create_index(
        "idx_chapter_runs_playthrough",
        "chapter_runs",
        ["playthrough_id", sa.literal_column("started_at DESC")],
        unique=False,
        schema="runtime",
    )
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["playthrough_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    )
    op.create_table(
        "assessment_jobs",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED')", name="ck_assessment_jobs_status"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "turn_no"),
        schema="runtime",
    )
    op.create_index(
        "idx_assessment_jobs_sweep",
        "assessment_jobs",
        ["status", "next_retry_at"],
        unique=False,
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )
    op.create_table(
        "chapter_run_aggregate",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("familiarity", sa.SmallInteger(), nullable=False),
        sa.Column("trust", sa.SmallInteger(), nullable=False),
        sa.Column("comfort", sa.SmallInteger(), nullable=False),
        sa.Column("attraction", sa.SmallInteger(), nullable=False),
        sa.Column("meaningful_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "distinct_positive_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "flags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "blockers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "recent_turn_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "assessed_through_turn", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id"),
        schema="runtime",
    )
    op.create_table(
        "dialogue_turns",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("route", sa.Text(), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("character_dialogue", sa.Text(), nullable=False),
        sa.Column("emotion", sa.Text(), nullable=True),
        sa.Column("beat_variant", sa.Text(), nullable=True),
        sa.Column("beat_id", sa.Text(), nullable=True),
        sa.Column("beat_candidate_id", sa.Text(), nullable=True),
        sa.Column("client_message_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("route IN ('NORMAL','FINAL')", name="ck_dialogue_turns_route"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "turn_no"),
        schema="runtime",
    )
    op.create_index(
        "uq_dialogue_turns_client_msg",
        "dialogue_turns",
        ["run_id", "client_message_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )
    op.create_table(
        "final_proposals",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("proposal_turn_no", sa.Integer(), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("router_evidence", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id"),
        schema="runtime",
    )
    op.create_table(
        "generation_jobs",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("client_message_id", sa.Text(), nullable=False),
        sa.Column("user_text", sa.Text(), nullable=False),
        sa.Column("context_ref", sa.Text(), nullable=True),
        sa.Column("preset_id", sa.Text(), nullable=True),
        sa.Column("tts_client_id", sa.Text(), nullable=True),
        sa.Column("committed_turn_no", sa.Integer(), nullable=True),
        sa.Column("committed_segments", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("execution_mode", sa.Text(), server_default=sa.text("'worker'"), nullable=False),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_error_retryable", sa.Boolean(), nullable=True),
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "execution_mode IN ('worker','inline')", name="ck_generation_jobs_execution_mode"
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT','READY','FAILED')",
            name="ck_generation_jobs_status",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint(
            "run_id", "client_message_id", name="uq_generation_jobs_client_message"
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_generation_jobs_claim",
        "generation_jobs",
        ["status", "available_at", "created_at", "job_id"],
        unique=False,
        schema="runtime",
        postgresql_where=sa.text("execution_mode = 'worker'"),
    )
    op.create_index(
        "uq_generation_jobs_active_run",
        "generation_jobs",
        ["run_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text(
            "status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED','PREPARING_TURN_OUTPUT')"
        ),
    )
    op.create_index(
        "uq_generation_jobs_opening_run",
        "generation_jobs",
        ["run_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("turn_no = 0"),
    )
    op.create_table(
        "objective_events",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "seq"),
        schema="runtime",
    )
    op.create_table(
        "relationship_events",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("axis", sa.Text(), nullable=True),
        sa.Column("delta", sa.SmallInteger(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "axis IN ('FAMILIARITY','TRUST','COMFORT','ATTRACTION')",
            name="ck_relationship_events_axis",
        ),
        sa.CheckConstraint(
            "kind IN ('IMPACT','FLAG','BLOCKER','TURN')", name="ck_relationship_events_kind"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "turn_no", "seq"),
        schema="runtime",
    )
    op.create_table(
        "run_content_snapshots",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("release_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("character_version_id", sa.BigInteger(), nullable=False),
        sa.Column("chapter_version_id", sa.BigInteger(), nullable=False),
        sa.Column("generation_profile_version_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            [
                "release_id",
                "character_uid",
                "chapter_uid",
                "chapter_version_id",
                "generation_profile_version_id",
            ],
            [
                "content.release_chapters.release_id",
                "content.release_chapters.character_uid",
                "content.release_chapters.chapter_uid",
                "content.release_chapters.chapter_version_id",
                "content.release_chapters.generation_profile_version_id",
            ],
            name="fk_run_content_snapshots_chapter_membership",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["release_id", "character_uid", "character_version_id"],
            [
                "content.release_characters.release_id",
                "content.release_characters.character_uid",
                "content.release_characters.character_version_id",
            ],
            name="fk_run_content_snapshots_character_membership",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "release_id"],
            ["runtime.chapter_runs.id", "runtime.chapter_runs.content_release_id"],
            name="fk_run_content_snapshots_run_release",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_runtime_run_content_snapshots"),
        schema="runtime",
    )
    op.create_table(
        "settlements",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("character_act", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("axes_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decision_digest", sa.Text(), nullable=False),
        sa.Column("rules_version", sa.Text(), nullable=False),
        sa.Column("metrics_version", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "settled_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("outcome IN ('PASS','FAIL')", name="ck_settlements_outcome"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id"),
        schema="runtime",
    )
    op.create_table(
        "topic_events",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "turn_no", "seq"),
        schema="runtime",
    )
    op.create_table(
        "turn_assessments",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("assessor_version", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "received_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "turn_no", "assessor_version"),
        schema="runtime",
    )
    op.create_table(
        "generation_events",
        sa.Column("event_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["runtime.generation_jobs.job_id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("event_id"),
        schema="runtime",
    )
    op.create_index(
        "idx_generation_events_replay",
        "generation_events",
        ["run_id", "event_id"],
        unique=False,
        schema="runtime",
    )
    op.create_table(
        "presentation_jobs",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("generation_attempt", sa.Integer(), nullable=False),
        sa.Column("tts_client_id", sa.Text(), nullable=True),
        sa.Column("preset_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED')", name="ck_presentation_jobs_status"
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["runtime.generation_jobs.job_id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("job_id"),
        schema="runtime",
    )
    op.create_index(
        "idx_presentation_jobs_sweep",
        "presentation_jobs",
        ["status", "next_retry_at", "created_at"],
        unique=False,
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )
    op.create_table(
        "terminal_delivery_jobs",
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("client_message_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("generation_attempt", sa.Integer(), nullable=False),
        sa.Column("execution_mode", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("claim_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED')",
            name="ck_terminal_delivery_jobs_status",
        ),
        sa.CheckConstraint(
            "event_type IN ('output_ready','failed')",
            name="ck_terminal_delivery_jobs_event_type",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["runtime.generation_events.event_id"]),
        sa.ForeignKeyConstraint(["job_id"], ["runtime.generation_jobs.job_id"]),
        sa.ForeignKeyConstraint(["run_id"], ["runtime.chapter_runs.id"]),
        sa.PrimaryKeyConstraint("event_id"),
        schema="runtime",
    )
    op.create_index(
        "idx_terminal_delivery_jobs_sweep",
        "terminal_delivery_jobs",
        ["status", "next_retry_at", "created_at"],
        unique=False,
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )
    op.create_table(
        "turn_outputs",
        sa.Column("turn_output_id", sa.Text(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("segments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("audio_refs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("preset_ref", sa.Text(), nullable=True),
        sa.Column("video_ref", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["runtime.generation_jobs.job_id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
        ),
        sa.PrimaryKeyConstraint("turn_output_id"),
        sa.UniqueConstraint("job_id"),
        sa.UniqueConstraint("run_id", "turn_no", name="uq_turn_outputs_run_turn"),
        schema="runtime",
    )
    op.create_table(
        "principals",
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="ck_admin_principals_status"),
        sa.CheckConstraint(
            "char_length(actor_id) BETWEEN 1 AND 128", name="ck_admin_principals_actor_id_length"
        ),
        sa.PrimaryKeyConstraint("actor_id"),
        schema="admin",
    )
    op.create_index(
        "idx_admin_principals_created",
        "principals",
        [sa.literal_column("created_at DESC"), sa.literal_column("actor_id DESC")],
        unique=False,
        schema="admin",
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(request_id IS NULL OR char_length(request_id) BETWEEN 1 AND 200) AND (idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 200)",
            name="ck_admin_audit_events_correlation_length",
        ),
        sa.CheckConstraint(
            "char_length(action) BETWEEN 1 AND 128", name="ck_admin_audit_events_action_length"
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_audit_events_id_length"
        ),
        sa.CheckConstraint(
            "char_length(target_id) BETWEEN 1 AND 128",
            name="ck_admin_audit_events_target_id_length",
        ),
        sa.CheckConstraint(
            "char_length(target_type) BETWEEN 1 AND 128",
            name="ck_admin_audit_events_target_type_length",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["admin.principals.actor_id"],
            name="fk_admin_audit_events_actor_id_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="admin",
    )
    op.create_index(
        "idx_admin_audit_events_actor", "audit_events", ["actor_id"], unique=False, schema="admin"
    )
    op.create_index(
        "idx_admin_audit_events_created",
        "audit_events",
        [sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
        schema="admin",
    )
    op.create_index(
        "idx_admin_audit_events_target",
        "audit_events",
        ["target_type", "target_id"],
        unique=False,
        schema="admin",
    )
    op.create_table(
        "content_drafts",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("artifact_uri", sa.Text(), nullable=False),
        sa.Column("artifact_sha256", sa.Text(), nullable=False),
        sa.Column("quest_revision", sa.Text(), nullable=False),
        sa.Column("closure_digest", sa.Text(), nullable=True),
        sa.Column(
            "closure_report",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("release_notes", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("submitted_by", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("validated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "artifact_sha256 ~ '^[0-9a-f]{64}$'", name="ck_admin_content_drafts_artifact_sha256"
        ),
        sa.CheckConstraint(
            "closure_digest IS NULL OR closure_digest ~ '^[0-9a-f]{64}$'",
            name="ck_admin_content_drafts_closure_digest",
        ),
        sa.CheckConstraint(
            "state IN ('DRAFT','VALIDATED','SUBMITTED','APPROVED','REJECTED')",
            name="ck_admin_content_drafts_state",
        ),
        sa.CheckConstraint(
            "char_length(artifact_uri) BETWEEN 1 AND 500",
            name="ck_admin_content_drafts_artifact_uri_length",
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_content_drafts_id_length"
        ),
        sa.CheckConstraint(
            "char_length(quest_revision) BETWEEN 1 AND 128",
            name="ck_admin_content_drafts_quest_revision_length",
        ),
        sa.CheckConstraint("draft_version > 0", name="ck_admin_content_drafts_version"),
        sa.CheckConstraint(
            "release_notes IS NULL OR char_length(release_notes) <= 2000",
            name="ck_admin_content_drafts_release_notes_length",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_content_drafts_created_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_content_drafts_submitted_by_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="admin",
    )
    op.create_index(
        "idx_admin_content_drafts_created",
        "content_drafts",
        [sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
        schema="admin",
    )
    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column(
            "response_body",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("resource_type", sa.Text(), nullable=True),
        sa.Column("resource_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state = 'IN_PROGRESS' AND status_code IS NULL AND response_body IS NULL AND completed_at IS NULL) OR (state = 'COMPLETED' AND status_code IS NOT NULL AND response_body IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_admin_idempotency_records_completion",
        ),
        sa.CheckConstraint(
            "request_hash ~ '^[0-9a-f]{64}$'", name="ck_admin_idempotency_records_request_hash"
        ),
        sa.CheckConstraint(
            "state IN ('IN_PROGRESS','COMPLETED')", name="ck_admin_idempotency_records_state"
        ),
        sa.CheckConstraint(
            "(resource_type IS NULL) = (resource_id IS NULL) AND (resource_type IS NULL OR (char_length(resource_type) BETWEEN 1 AND 128 AND char_length(resource_id) BETWEEN 1 AND 128))",
            name="ck_admin_idempotency_records_resource_length",
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_idempotency_records_id_length"
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 200",
            name="ck_admin_idempotency_records_key_length",
        ),
        sa.CheckConstraint(
            "char_length(operation) BETWEEN 1 AND 128",
            name="ck_admin_idempotency_records_operation_length",
        ),
        sa.CheckConstraint(
            "status_code IS NULL OR status_code BETWEEN 100 AND 599",
            name="ck_admin_idempotency_records_status_code",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["admin.principals.actor_id"],
            name="fk_admin_idempotency_records_actor_id_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "actor_id", "operation", "idempotency_key", name="uq_admin_idempotency_records_scope"
        ),
        schema="admin",
    )
    op.create_table(
        "role_bindings",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("granted_by", sa.Text(), nullable=False),
        sa.Column(
            "granted_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_by", sa.Text(), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('AUTHOR','REVIEWER','PROMOTER','PRODUCTION_PUBLISHER','OWNER')",
            name="ck_admin_role_bindings_role",
        ),
        sa.CheckConstraint(
            "(revoked_by IS NULL) = (revoked_at IS NULL)", name="ck_admin_role_bindings_revocation"
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_role_bindings_id_length"
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["admin.principals.actor_id"],
            name="fk_admin_role_bindings_actor_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_role_bindings_granted_by_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by"],
            ["admin.principals.actor_id"],
            name="fk_admin_role_bindings_revoked_by_principals",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="admin",
    )
    op.create_index(
        "uq_admin_role_bindings_active",
        "role_bindings",
        ["actor_id", "role"],
        unique=True,
        schema="admin",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "draft_reviews",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("draft_id", sa.Text(), nullable=False),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("artifact_sha256", sa.Text(), nullable=False),
        sa.Column("closure_digest", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "artifact_sha256 ~ '^[0-9a-f]{64}$'", name="ck_admin_draft_reviews_artifact_sha256"
        ),
        sa.CheckConstraint(
            "closure_digest ~ '^[0-9a-f]{64}$'", name="ck_admin_draft_reviews_closure_digest"
        ),
        sa.CheckConstraint(
            "decision IN ('APPROVED','REJECTED')", name="ck_admin_draft_reviews_decision"
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_draft_reviews_id_length"
        ),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 500", name="ck_admin_draft_reviews_reason_length"
        ),
        sa.CheckConstraint("draft_version > 0", name="ck_admin_draft_reviews_version"),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["admin.principals.actor_id"],
            name="fk_admin_draft_reviews_actor_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["admin.content_drafts.id"],
            name="fk_admin_draft_reviews_draft_id_content_drafts",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("draft_id", "draft_version", name="uq_admin_draft_reviews_version"),
        schema="admin",
    )
    op.create_table(
        "environment_promotions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("draft_id", sa.Text(), nullable=False),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("environment", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("review_id", sa.Text(), nullable=False),
        sa.Column("artifact_sha256", sa.Text(), nullable=False),
        sa.Column("closure_digest", sa.Text(), nullable=False),
        sa.Column("expected_release_id", sa.Text(), nullable=False),
        sa.Column("source_environment", sa.Text(), nullable=True),
        sa.Column("source_release_id", sa.Text(), nullable=True),
        sa.Column("target_release_id", sa.Text(), nullable=True),
        sa.Column("verify_status", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(state = 'PENDING' AND completed_at IS NULL) OR (state <> 'PENDING' AND completed_at IS NOT NULL)",
            name="ck_admin_environment_promotions_completion",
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
            "error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'",
            name="ck_admin_environment_promotions_error_code",
        ),
        sa.CheckConstraint(
            "expected_release_id ~ '^release-[0-9a-f]{32}$' AND (source_release_id IS NULL OR source_release_id ~ '^release-[0-9a-f]{32}$') AND (target_release_id IS NULL OR target_release_id ~ '^release-[0-9a-f]{32}$')",
            name="ck_admin_environment_promotions_release_ids",
        ),
        sa.CheckConstraint(
            "state IN ('PENDING','PUBLISHED','CONFLICT','FAILED')",
            name="ck_admin_environment_promotions_state",
        ),
        sa.CheckConstraint(
            "verify_status IS NULL OR verify_status IN ('PASSED','FAILED')",
            name="ck_admin_environment_promotions_verify_status",
        ),
        sa.CheckConstraint(
            "(source_environment IS NULL) = (source_release_id IS NULL)",
            name="ck_admin_environment_promotions_source",
        ),
        sa.CheckConstraint(
            "char_length(environment) BETWEEN 1 AND 128",
            name="ck_admin_environment_promotions_environment_length",
        ),
        sa.CheckConstraint(
            "char_length(id) BETWEEN 1 AND 128", name="ck_admin_environment_promotions_id_length"
        ),
        sa.CheckConstraint("draft_version > 0", name="ck_admin_environment_promotions_version"),
        sa.CheckConstraint(
            "source_environment IS NULL OR char_length(source_environment) BETWEEN 1 AND 128",
            name="ck_admin_environment_promotions_source_environment_length",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["admin.principals.actor_id"],
            name="fk_admin_environment_promotions_actor_id_principals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["admin.content_drafts.id"],
            name="fk_admin_environment_promotions_draft_id_content_drafts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["review_id"],
            ["admin.draft_reviews.id"],
            name="fk_admin_environment_promotions_review_id_draft_reviews",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="admin",
    )
    op.create_index(
        "idx_admin_environment_promotions_created",
        "environment_promotions",
        [sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
        schema="admin",
    )


def downgrade() -> None:
    op.drop_table("environment_promotions", schema="admin")
    op.drop_table("draft_reviews", schema="admin")
    op.drop_table("role_bindings", schema="admin")
    op.drop_table("idempotency_records", schema="admin")
    op.drop_table("content_drafts", schema="admin")
    op.drop_table("audit_events", schema="admin")
    op.drop_table("principals", schema="admin")
    op.drop_table("turn_outputs", schema="runtime")
    op.drop_table("terminal_delivery_jobs", schema="runtime")
    op.drop_table("presentation_jobs", schema="runtime")
    op.drop_table("generation_events", schema="runtime")
    op.drop_table("turn_assessments", schema="runtime")
    op.drop_table("topic_events", schema="runtime")
    op.drop_table("settlements", schema="runtime")
    op.drop_table("run_content_snapshots", schema="runtime")
    op.drop_table("relationship_events", schema="runtime")
    op.drop_table("objective_events", schema="runtime")
    op.drop_table("generation_jobs", schema="runtime")
    op.drop_table("final_proposals", schema="runtime")
    op.drop_table("dialogue_turns", schema="runtime")
    op.drop_table("chapter_run_aggregate", schema="runtime")
    op.drop_table("assessment_jobs", schema="runtime")
    op.drop_table("chapter_runs", schema="runtime")
    op.drop_table("quest_playthroughs", schema="runtime")
    op.drop_table("release_chapters", schema="content")
    op.drop_table("release_characters", schema="content")
    op.drop_table("chapter_versions", schema="content")
    op.drop_table("content_release_head", schema="content")
    op.drop_table("character_versions", schema="content")
    op.drop_table("chapters", schema="content")
    op.drop_table("generation_profile_versions", schema="content")
    op.drop_table("content_releases", schema="content")
    op.drop_table("characters", schema="content")

    op.execute(sa.schema.DropSchema("admin"))
    op.execute(sa.schema.DropSchema("runtime"))
    op.execute(sa.schema.DropSchema("content"))
