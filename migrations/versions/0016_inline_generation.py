"""Add fenced inline generation and presentation outbox.

Revision ID: 0016_inline_generation
Revises: 0015_admin_control_plane
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_inline_generation"
down_revision = "0015_admin_control_plane"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "generation_jobs",
        sa.Column("execution_mode", sa.Text(), nullable=False, server_default="worker"),
        schema="runtime",
    )
    op.add_column("generation_jobs", sa.Column("last_error_code", sa.Text()), schema="runtime")
    op.add_column(
        "generation_jobs", sa.Column("last_error_retryable", sa.Boolean()), schema="runtime"
    )
    op.create_check_constraint(
        "ck_generation_jobs_execution_mode",
        "generation_jobs",
        "execution_mode IN ('worker','inline')",
        schema="runtime",
    )
    op.execute(
        "UPDATE runtime.generation_jobs SET execution_mode='worker', "
        "attempts=GREATEST(attempts, 1)"
    )
    op.execute(
        "UPDATE runtime.generation_events e SET payload = e.payload || "
        "jsonb_build_object('attempt', j.attempts) "
        "FROM runtime.generation_jobs j WHERE e.job_id=j.job_id "
        "AND NOT (e.payload ? 'attempt')"
    )
    op.execute(
        "UPDATE runtime.generation_events SET payload = payload || "
        "jsonb_build_object('executionMode','worker') "
        "WHERE event_type='accepted' AND NOT (payload ? 'executionMode')"
    )
    op.drop_index("idx_generation_jobs_claim", table_name="generation_jobs", schema="runtime")
    op.create_index(
        "idx_generation_jobs_claim",
        "generation_jobs",
        ["status", "available_at", "created_at", "job_id"],
        schema="runtime",
        postgresql_where=sa.text("execution_mode = 'worker'"),
    )
    op.create_table(
        "presentation_jobs",
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("runtime.generation_jobs.job_id"),
            primary_key=True,
        ),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("generation_attempt", sa.Integer(), nullable=False),
        sa.Column("tts_client_id", sa.Text()),
        sa.Column("preset_id", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("last_error_code", sa.Text()),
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
            "status IN ('PENDING','RUNNING','DONE','FAILED')",
            name="ck_presentation_jobs_status",
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_presentation_jobs_sweep",
        "presentation_jobs",
        ["status", "next_retry_at", "created_at"],
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )


def downgrade() -> None:
    op.drop_index("idx_presentation_jobs_sweep", table_name="presentation_jobs", schema="runtime")
    op.drop_table("presentation_jobs", schema="runtime")
    op.drop_index("idx_generation_jobs_claim", table_name="generation_jobs", schema="runtime")
    op.create_index(
        "idx_generation_jobs_claim",
        "generation_jobs",
        ["status", "available_at"],
        schema="runtime",
    )
    op.drop_constraint(
        "ck_generation_jobs_execution_mode", "generation_jobs", schema="runtime"
    )
    op.drop_column("generation_jobs", "last_error_retryable", schema="runtime")
    op.drop_column("generation_jobs", "last_error_code", schema="runtime")
    op.drop_column("generation_jobs", "execution_mode", schema="runtime")
