"""Drop the retired playthrough table and its run column (contract step).

`0005_release_playthrough_writes` 가 쓰기 의무를 풀었고, 그 릴리스가 배포되어 도는 태스크는
`chapter_runs.playthrough_id` 를 읽지도 쓰지도 않는다. 여기서 컬럼과 표를 실제로 지운다.

회차는 제품 상태라 api-svc 가 갖는다(ADR-0017). 엔진에 남는 계보 축은 run 과
`carryover_from_run_id` 사슬뿐이고, 그 사슬은 `chapter_runs` 안에서 닫혀 있다.

**되돌릴 수 없는 삭제다.** downgrade 는 표와 컬럼의 **모양만** 되살린다 — 지워진 회차 행은
복원하지 않고, 컬럼은 nullable 로 남긴다. 0005 의 downgrade 가 그 위에서 소유자별 회차
한 줄을 만들어 NOT NULL 로 조인다.

Revision ID: 0006_drop_quest_playthroughs
Revises: 0005_release_playthrough_writes
Create Date: 2026-09-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_drop_quest_playthroughs"
down_revision = "0005_release_playthrough_writes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("chapter_runs", "playthrough_id", schema="runtime")
    op.drop_table("quest_playthroughs", schema="runtime")


def downgrade() -> None:
    op.create_table(
        "quest_playthroughs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("content_release_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "last_activity_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="pk_runtime_quest_playthroughs"),
        sa.CheckConstraint(
            "status IN ('ACTIVE','COMPLETED','ABANDONED')",
            name="ck_quest_playthroughs_status",
        ),
        sa.CheckConstraint(
            "(status = 'COMPLETED' AND completed_at IS NOT NULL) OR "
            "(status <> 'COMPLETED' AND completed_at IS NULL)",
            name="ck_quest_playthroughs_completion",
        ),
        sa.ForeignKeyConstraint(
            ["content_release_id"],
            ["content.content_releases.id"],
            name="fk_quest_playthroughs_content_release",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "id", "content_release_id", name="uq_quest_playthroughs_id_release"
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_activity",
        "quest_playthroughs",
        ["user_id", sa.text("last_activity_at DESC")],
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_character",
        "quest_playthroughs",
        ["user_id", "character_uid", "status"],
        schema="runtime",
    )
    op.create_index(
        "uq_quest_playthroughs_active",
        "quest_playthroughs",
        ["user_id", "character_uid"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
        schema="runtime",
    )
    # 0005 의 downgrade 가 값을 채우고 NOT NULL 로 조인다.
    op.add_column(
        "chapter_runs",
        sa.Column("playthrough_id", sa.Text(), nullable=True),
        schema="runtime",
    )
