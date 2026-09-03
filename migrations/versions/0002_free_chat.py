"""FREE_CHAT chapters: nullable turn budget and a per-run background pin.

Revision ID: 0002_free_chat
Revises: 0001_initial_schema
Create Date: 2026-09-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_free_chat"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "chapter_versions",
        "turn_limit",
        existing_type=sa.Integer(),
        nullable=True,
        schema="content",
    )
    op.add_column(
        "chapter_runs",
        sa.Column("background", sa.Text(), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("chapter_runs", "background", schema="runtime")
    op.execute("DELETE FROM content.chapter_versions WHERE turn_limit IS NULL")
    op.alter_column(
        "chapter_versions",
        "turn_limit",
        existing_type=sa.Integer(),
        nullable=False,
        schema="content",
    )
