"""persist asynchronous turn generation jobs and replayable output events

Revision ID: 0008_async_turn_output
Revises: 0007_canonical_playthrough
Create Date: 2026-08-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008_async_turn_output"
down_revision = "0007_canonical_playthrough"
branch_labels = None
depends_on = None


def _created_at(name: str = "created_at") -> sa.Column:
    return sa.Column(
        name, sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_table(
        "generation_jobs",
        sa.Column("job_id", sa.Text(), primary_key=True),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("client_message_id", sa.Text(), nullable=False),
        sa.Column("user_text", sa.Text(), nullable=False),
        sa.Column("context_ref", sa.Text()),
        sa.Column("preset_id", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','GENERATING_TEXT','PREPARING_TURN_OUTPUT','READY','FAILED')",
            name="ck_generation_jobs_status",
        ),
        sa.UniqueConstraint(
            "run_id", "client_message_id", name="uq_generation_jobs_client_message"
        ),
        schema="runtime",
    )
    op.create_index(
        "uq_generation_jobs_active_run",
        "generation_jobs",
        ["run_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status IN ('PENDING','GENERATING_TEXT','PREPARING_TURN_OUTPUT')"),
    )
    op.create_index(
        "idx_generation_jobs_claim", "generation_jobs", ["status", "available_at"], schema="runtime"
    )
    op.create_table(
        "turn_outputs",
        sa.Column("turn_output_id", sa.Text(), primary_key=True),
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("runtime.generation_jobs.job_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("segments", JSONB(), nullable=False),
        sa.Column("audio_refs", JSONB(), nullable=False),
        sa.Column("preset_ref", sa.Text()),
        sa.Column("video_ref", sa.Text()),
        _created_at(),
        sa.UniqueConstraint("run_id", "turn_no", name="uq_turn_outputs_run_turn"),
        schema="runtime",
    )
    op.create_table(
        "generation_events",
        sa.Column("event_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "job_id", sa.Text(), sa.ForeignKey("runtime.generation_jobs.job_id"), nullable=False
        ),
        sa.Column("run_id", sa.Text(), sa.ForeignKey("runtime.chapter_runs.id"), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        _created_at(),
        schema="runtime",
    )
    op.create_index(
        "idx_generation_events_replay",
        "generation_events",
        ["run_id", "event_id"],
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_index("idx_generation_events_replay", table_name="generation_events", schema="runtime")
    op.drop_table("generation_events", schema="runtime")
    op.drop_table("turn_outputs", schema="runtime")
    op.drop_index("idx_generation_jobs_claim", table_name="generation_jobs", schema="runtime")
    op.drop_index("uq_generation_jobs_active_run", table_name="generation_jobs", schema="runtime")
    op.drop_table("generation_jobs", schema="runtime")
