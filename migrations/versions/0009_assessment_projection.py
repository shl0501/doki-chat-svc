"""Add durable assessment results and per-run projection work.

Revision ID: 0009_assessment_projection
Revises: 0008_run_voice_id
Create Date: 2026-09-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_assessment_projection"
down_revision = "0008_run_voice_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assessment_results",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("assessor_version", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("relationship_rule_set_version", sa.Text(), nullable=False),
        sa.Column("input_fingerprint", sa.Text(), nullable=False),
        sa.Column("release_id", sa.Text(), nullable=False),
        sa.Column("character_version_id", sa.BigInteger(), nullable=False),
        sa.Column("chapter_version_id", sa.BigInteger(), nullable=False),
        sa.Column("generation_profile_version_id", sa.BigInteger(), nullable=False),
        sa.Column("accepted_claim_version", sa.Integer(), nullable=False),
        sa.Column(
            "accepted_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("turn_no > 0", name="ck_assessment_results_turn_no"),
        sa.CheckConstraint(
            "input_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_assessment_results_fingerprint",
        ),
        sa.CheckConstraint(
            "accepted_claim_version > 0",
            name="ck_assessment_results_claim_version",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
            name="fk_assessment_results_run_id_chapter_runs",
        ),
        sa.PrimaryKeyConstraint(
            "run_id",
            "turn_no",
            "assessor_version",
            name="pk_assessment_results",
        ),
        schema="runtime",
    )
    op.create_table(
        "assessment_projection_jobs",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column(
            "requested_version", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "processed_version", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "next_retry_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "processed_version >= 0 AND requested_version >= processed_version",
            name="ck_assessment_projection_versions",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
            name="fk_assessment_projection_jobs_run_id_chapter_runs",
        ),
        sa.PrimaryKeyConstraint("run_id", name="pk_assessment_projection_jobs"),
        schema="runtime",
    )
    op.create_index(
        "idx_assessment_projection_jobs_due",
        "assessment_projection_jobs",
        ["next_retry_at", "updated_at"],
        unique=False,
        schema="runtime",
        postgresql_where=sa.text("requested_version > processed_version"),
    )
    op.execute(
        """
        INSERT INTO runtime.assessment_projection_jobs (run_id)
        SELECT id FROM runtime.chapter_runs
        ON CONFLICT (run_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index(
        "idx_assessment_projection_jobs_due",
        table_name="assessment_projection_jobs",
        schema="runtime",
    )
    op.drop_table("assessment_projection_jobs", schema="runtime")
    op.drop_table("assessment_results", schema="runtime")
