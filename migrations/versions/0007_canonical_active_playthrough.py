"""enforce one canonical active playthrough per user and character

Revision ID: 0007_canonical_playthrough
Revises: 0006_normalized_run_provenance
Create Date: 2026-08-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_canonical_playthrough"
down_revision = "0006_normalized_run_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    # Keep the most recently active lineage as the canonical one. `id` makes the
    # decision stable even when two rows have the same database timestamp.
    bind.execute(
        sa.text(
            "WITH ranked AS ("
            "  SELECT id, row_number() OVER ("
            "    PARTITION BY user_id, character_id "
            "    ORDER BY last_activity_at DESC, id DESC"
            "  ) AS position "
            "  FROM runtime.quest_playthroughs WHERE status = 'ACTIVE'"
            "), abandoned AS ("
            "  UPDATE runtime.quest_playthroughs p "
            "  SET status = 'ABANDONED', completed_at = NULL "
            "  FROM ranked r WHERE p.id = r.id AND r.position > 1 "
            "  RETURNING p.id"
            ") "
            "UPDATE runtime.chapter_runs run "
            "SET status = 'ABANDONED', completed_at = COALESCE(run.completed_at, now()) "
            "FROM abandoned p "
            "WHERE run.playthrough_id = p.id "
            "  AND run.status IN ('ACTIVE', 'RESOLVING')"
        )
    )

    # Normalize legacy lifecycle timestamps before installing the invariant.
    bind.execute(
        sa.text(
            "UPDATE runtime.quest_playthroughs "
            "SET completed_at = CASE "
            "  WHEN status = 'COMPLETED' THEN COALESCE(completed_at, last_activity_at) "
            "  ELSE NULL END"
        )
    )
    op.create_check_constraint(
        "ck_quest_playthroughs_completion",
        "quest_playthroughs",
        "(status = 'COMPLETED' AND completed_at IS NOT NULL) OR "
        "(status <> 'COMPLETED' AND completed_at IS NULL)",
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


def downgrade() -> None:
    op.drop_index(
        "uq_quest_playthroughs_active",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_constraint(
        "ck_quest_playthroughs_completion",
        "quest_playthroughs",
        schema="runtime",
        type_="check",
    )
