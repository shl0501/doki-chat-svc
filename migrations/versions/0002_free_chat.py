"""FREE_CHAT chapters: nullable turn budget, a per-run background pin, and a
playthrough FK that no longer forces run/playthrough release equality.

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
    # gate 없는 통화 run은 옛 release로 완주한 playthrough 위에서 현재 release로 열린다.
    # 복합 FK는 그 조합을 DB 차원에서 금지하므로 소속만 강제하는 단일 FK로 바꾼다.
    # 게이트 챕터의 release 일치는 애플리케이션 규칙(`_ensure_playthrough`)으로 남는다.
    op.drop_constraint(
        "fk_chapter_runs_playthrough_release",
        "chapter_runs",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_chapter_runs_playthrough",
        "chapter_runs",
        "quest_playthroughs",
        ["playthrough_id"],
        ["id"],
        source_schema="runtime",
        referent_schema="runtime",
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_chapter_runs_playthrough",
        "chapter_runs",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_chapter_runs_playthrough_release",
        "chapter_runs",
        "quest_playthroughs",
        ["playthrough_id", "content_release_id"],
        ["id", "content_release_id"],
        source_schema="runtime",
        referent_schema="runtime",
        ondelete="RESTRICT",
    )
    op.drop_column("chapter_runs", "background", schema="runtime")
    op.execute("DELETE FROM content.chapter_versions WHERE turn_limit IS NULL")
    op.alter_column(
        "chapter_versions",
        "turn_limit",
        existing_type=sa.Integer(),
        nullable=False,
        schema="content",
    )
