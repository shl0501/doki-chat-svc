"""content definitions/pointers + chapter_runs.content_revisions (설계 §5.1, §9.3)

Revision ID: 0002_content_definitions
Revises: 0001_chat_schema
Create Date: 2026-08-12

콘텐츠 테이블은 **명시적 `op.create_table`**로 만든다. 0001처럼 `create_all`에 얹지 않는
이유는 §11.1이다 — 콘텐츠 테이블은 별도 metadata(`content_schema.py`)에 있어 0001이 건드리지
않으므로, 새 DB와 기존 DB가 똑같이 이 리비전 하나로 테이블을 얻는다.

`chapter_runs.content_revisions`는 chat metadata에 속하는 컬럼이라 그 방법을 쓸 수 없다.
Phase 3이 `schema.py`의 `chapter_runs`에 이 컬럼을 추가하는 순간, 새 DB에서는 0001의
`create_all`이 컬럼까지 만들어 버려 여기 `op.add_column`이 DuplicateColumn으로 죽는다. 그래서
`sa.inspect`로 존재를 확인한 뒤 없을 때만 추가한다(§11.2-2). NULL 허용으로 두고 백필하지
않는다 — `content_revisions`가 NULL인 run은 rehydration 때 현행 pointer로 해석한다(§9.3).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_content_definitions"
down_revision = "0001_chat_schema"
branch_labels = None
depends_on = None


def _chapter_run_columns(bind: sa.Connection) -> set[str]:
    return {column["name"] for column in sa.inspect(bind).get_columns("chapter_runs")}


def upgrade() -> None:
    op.create_table(
        "content_definitions",
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("revision", sa.Text, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("content_hash", sa.Text, nullable=False),
        sa.Column(
            "published_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("kind", "revision"),
    )
    op.create_table(
        "content_pointers",
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("key", sa.Text, nullable=False),
        sa.Column("revision", sa.Text, nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("kind", "key"),
        sa.ForeignKeyConstraint(
            ["kind", "revision"],
            ["content_definitions.kind", "content_definitions.revision"],
            name="fk_content_pointers_definition",
        ),
    )
    bind = op.get_bind()
    if "content_revisions" not in _chapter_run_columns(bind):
        op.add_column("chapter_runs", sa.Column("content_revisions", JSONB, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "content_revisions" in _chapter_run_columns(bind):
        op.drop_column("chapter_runs", "content_revisions")
    op.drop_table("content_pointers")
    op.drop_table("content_definitions")
