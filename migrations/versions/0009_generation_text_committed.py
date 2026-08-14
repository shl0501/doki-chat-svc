"""separate canonical text projection from output presentation

Revision ID: 0009_generation_text_committed
Revises: 0008_async_turn_output
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009_generation_text_committed"
down_revision = "0008_async_turn_output"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("generation_jobs", sa.Column("committed_turn_no", sa.Integer()), schema="runtime")
    op.add_column("generation_jobs", sa.Column("committed_segments", JSONB()), schema="runtime")
    op.drop_constraint("ck_generation_jobs_status", "generation_jobs", schema="runtime")
    op.create_check_constraint(
        "ck_generation_jobs_status",
        "generation_jobs",
        "status IN ('PENDING','GENERATING_TEXT','TEXT_COMMITTED',"
        "'PREPARING_TURN_OUTPUT','READY','FAILED')",
        schema="runtime",
    )
    op.drop_index("uq_generation_jobs_active_run", table_name="generation_jobs", schema="runtime")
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


def downgrade() -> None:
    op.drop_index("uq_generation_jobs_active_run", table_name="generation_jobs", schema="runtime")
    op.create_index(
        "uq_generation_jobs_active_run",
        "generation_jobs",
        ["run_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status IN ('PENDING','GENERATING_TEXT','PREPARING_TURN_OUTPUT')"),
    )
    op.drop_constraint("ck_generation_jobs_status", "generation_jobs", schema="runtime")
    op.create_check_constraint(
        "ck_generation_jobs_status",
        "generation_jobs",
        "status IN ('PENDING','GENERATING_TEXT','PREPARING_TURN_OUTPUT','READY','FAILED')",
        schema="runtime",
    )
    op.drop_column("generation_jobs", "committed_segments", schema="runtime")
    op.drop_column("generation_jobs", "committed_turn_no", schema="runtime")
