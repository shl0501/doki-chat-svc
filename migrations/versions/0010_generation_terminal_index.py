"""Index finite generation-result reads without changing stored events.

Revision ID: 0010_generation_terminal_index
Revises: 0009_assessment_projection
Create Date: 2026-09-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_generation_terminal_index"
down_revision = "0009_assessment_projection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep DDL transactional with the existing migration/rollback contract.
    # Large installations must budget the index build's write-lock duration.
    op.create_index(
        "idx_generation_events_terminal",
        "generation_events",
        ["job_id", sa.text("event_id DESC")],
        schema="runtime",
        postgresql_where=sa.text("event_type IN ('output_ready', 'failed')"),
    )


def downgrade() -> None:
    op.drop_index(
        "idx_generation_events_terminal", table_name="generation_events", schema="runtime"
    )
