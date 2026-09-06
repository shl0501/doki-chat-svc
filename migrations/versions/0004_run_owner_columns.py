"""Denormalize run ownership onto chapter_runs.

소유자(`user_id`)와 캐릭터(`character_uid`)를 run 행에 내린다. 지금까지 postgres 어댑터는
`chapter_runs → quest_playthroughs` 조인으로만 소유자를 알았고(`_header_query`), in-memory
어댑터는 이미 run 에 직접 들고 있었다 — **두 어댑터가 구조적으로 갈라져 있었다.** 이 마이그레이션은
postgres 를 in-memory 모양으로 맞춘다.

playthrough 은퇴(api-svc ADR-0017)의 선행 작업이다. 회차는 제품 상태라 api-svc 가 갖고, 엔진에는
run 과 `carryover_from_run_id` 사슬만 남는다. 그러면 소유자를 알려 줄 playthrough 가 없다.

`uq_chapter_runs_open` 의 범위도 함께 바꾼다. 지금은 playthrough 당 열린 run 하나라, 완주한
playthrough 의 통화와 새 playthrough 의 게이트 run 이 동시에 열릴 수 있다. 앞으로는
**사용자×캐릭터당 하나**다 — 의도적 조임이고, `_hang_up_open_calls` 와 `_create_free_chat` 의
거절이 이미 그 방향이다.

Revision ID: 0004_run_owner_columns
Revises: 0003_ordered_terminal_delivery
Create Date: 2026-09-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_run_owner_columns"
down_revision = "0003_ordered_terminal_delivery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chapter_runs",
        sa.Column("user_id", sa.Text(), nullable=True),
        schema="runtime",
    )
    op.add_column(
        "chapter_runs",
        sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=True),
        schema="runtime",
    )
    # 백필: 지금 소유자를 아는 유일한 곳이 playthrough 다.
    op.execute(
        "UPDATE runtime.chapter_runs AS r "
        "   SET user_id = p.user_id, character_uid = p.character_uid "
        "  FROM runtime.quest_playthroughs AS p "
        " WHERE p.id = r.playthrough_id"
    )
    op.alter_column("chapter_runs", "user_id", nullable=False, schema="runtime")
    op.alter_column("chapter_runs", "character_uid", nullable=False, schema="runtime")

    # 조회 축이 playthrough 에서 소유자로 바뀐다.
    op.create_index(
        "idx_chapter_runs_owner",
        "chapter_runs",
        ["user_id", "character_uid", sa.text("started_at DESC")],
        schema="runtime",
    )
    # 열린 run 은 사용자×캐릭터당 하나. 옛 범위(playthrough 당 하나)를 대체한다.
    op.drop_index("uq_chapter_runs_open", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["user_id", "character_uid"],
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_index("uq_chapter_runs_open", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["playthrough_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
        schema="runtime",
    )
    op.drop_index("idx_chapter_runs_owner", table_name="chapter_runs", schema="runtime")
    op.drop_column("chapter_runs", "character_uid", schema="runtime")
    op.drop_column("chapter_runs", "user_id", schema="runtime")
