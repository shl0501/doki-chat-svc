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
    """이 마이그레이션에는 schema downgrade가 없다.

    되돌리려면 복합 FK를 되살리고 `turn_limit IS NULL`인 챕터 버전을 지워야 한다. 앞은
    통화 run이 하나라도 있으면 실패하고(그 run의 release는 playthrough와 다르다), 뒤는
    발행된 불변 콘텐츠를 파괴한다 — 즉 "되돌리기"가 데이터 손실이거나 실패다.
    운영 정책도 같다: application rollback은 schema downgrade가 아니다
    (`docs/deployment/chat-svc-docker.md`).
    """

    raise NotImplementedError(
        "0002_free_chat has no schema downgrade: application rollback is not a schema "
        "downgrade (see docs/deployment/chat-svc-docker.md)"
    )
