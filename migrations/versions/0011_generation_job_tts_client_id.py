"""add the app voice-channel id on generation_jobs

Revision ID: 0011_generation_tts_client_id
Revises: 0010_opening_dialogue

revision id는 `alembic_version.version_num` varchar(32) 한도 안이어야 한다.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_generation_tts_client_id"
down_revision = "0010_opening_dialogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "generation_jobs",
        sa.Column("tts_client_id", sa.Text(), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("generation_jobs", "tts_client_id", schema="runtime")
