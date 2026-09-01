"""Replace mutable runtime text identity with canonical UUID identity.

This migration intentionally discards every runtime playthrough and descendant row.
Authored content remains in the separate content schema.

Revision ID: 0020_uid_runtime_identity
Revises: 0019_run_user_display
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0020_uid_runtime_identity"
down_revision = "0019_run_user_display"
branch_labels = None
depends_on = None


def _truncate_runtime() -> None:
    op.execute("TRUNCATE TABLE runtime.quest_playthroughs CASCADE")


def upgrade() -> None:
    _truncate_runtime()
    op.drop_index(
        "idx_quest_playthroughs_user_character",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_index(
        "uq_quest_playthroughs_active",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_column("quest_playthroughs", "character_id", schema="runtime")
    op.add_column(
        "quest_playthroughs",
        sa.Column("character_uid", postgresql.UUID(as_uuid=True), nullable=False),
        schema="runtime",
    )
    op.drop_column("chapter_runs", "chapter_id", schema="runtime")
    op.add_column(
        "chapter_runs",
        sa.Column("chapter_uid", postgresql.UUID(as_uuid=True), nullable=False),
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


def downgrade() -> None:
    _truncate_runtime()
    op.drop_index(
        "idx_quest_playthroughs_user_character",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_index(
        "uq_quest_playthroughs_active",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_column("quest_playthroughs", "character_uid", schema="runtime")
    op.add_column(
        "quest_playthroughs",
        sa.Column("character_id", sa.Text(), nullable=False),
        schema="runtime",
    )
    op.drop_column("chapter_runs", "chapter_uid", schema="runtime")
    op.add_column(
        "chapter_runs",
        sa.Column("chapter_id", sa.Text(), nullable=False),
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_character",
        "quest_playthroughs",
        ["user_id", "character_id", "status"],
        unique=False,
        schema="runtime",
    )
    op.create_index(
        "uq_quest_playthroughs_active",
        "quest_playthroughs",
        ["user_id", "character_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
