"""add pinned chapter opening dialogue on chapter_runs

Revision ID: 0010_opening_dialogue
Revises: 0009_generation_text_committed

revision id는 `alembic_version.version_num` varchar(32) 한도 안이어야 한다.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_opening_dialogue"
down_revision = "0009_generation_text_committed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chapter_runs",
        sa.Column("opening_dialogue", sa.Text(), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("chapter_runs", "opening_dialogue", schema="runtime")
