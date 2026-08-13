"""chapter_runs.status CHECK: ABORTED → ABANDONED

Revision ID: 0003_status_abandoned
Revises: 0002_content_definitions
Create Date: 2026-08-13

도메인 `ChapterStatus.ABANDONED`·PRD와 철자를 맞춘다. 0001은 호출 시점의
`schema.py`로 create_all 하므로 새 DB는 이미 ABANDONED CHECK를 가질 수 있다.
drop+recreate는 그 경우에도 같은 제약을 다시 걸 뿐이라 안전하다. 이미 적용된
DB는 ABORTED 철자를 가지고 있어 abandon 쓰기가 IntegrityError로 죽는다.

revision id는 `alembic_version.version_num` varchar(32) 한도 안이어야 한다.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_status_abandoned"
down_revision = "0002_content_definitions"
branch_labels = None
depends_on = None

_NEW = "status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED')"
_OLD = "status IN ('ACTIVE','RESOLVING','COMPLETED','ABORTED')"


def upgrade() -> None:
    op.drop_constraint("ck_chapter_runs_status", "chapter_runs", type_="check")
    op.execute(
        sa.text("UPDATE chapter_runs SET status = 'ABANDONED' WHERE status = 'ABORTED'")
    )
    op.create_check_constraint("ck_chapter_runs_status", "chapter_runs", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_chapter_runs_status", "chapter_runs", type_="check")
    op.execute(
        sa.text("UPDATE chapter_runs SET status = 'ABORTED' WHERE status = 'ABANDONED'")
    )
    op.create_check_constraint("ck_chapter_runs_status", "chapter_runs", _OLD)
