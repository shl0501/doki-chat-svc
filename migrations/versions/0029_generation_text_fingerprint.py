"""Store the message fingerprint on every generation job.

Platform API는 사용자 원문을 저장하지 않고 `sha256(" ".join(text.split()))` 지문만 가진다.
`POST /internal/generations:fence`는 원문 없이 지문만으로 "그 시도는 접수되지 않았다"를 확정해
새 job을 만들 수 있어야 하므로, 이 리비전은 `runtime.generation_jobs.user_text_fingerprint`
(nullable `varchar(64)`)를 더한다. 이 리비전 뒤에 만드는 일반 턴 job(접수·fence)은 모두 지문을
쓴다. 기존 행은 채우지 않는다 — 지문이 없는 행은 지금처럼 `user_text`로 같은 메시지인지 판정한다.
값의 모양(소문자 hex 64자)은 쓰는 쪽 입력 검증이 맡고 DB 제약은 두지 않는다.

변경은 기본값 없는 nullable 컬럼 추가 하나라 테이블 재작성도 기존 행 스캔도 없다. downgrade는
컬럼을 지운다. 지문만으로 만든 job은 `user_text`가 빈 문자열이므로, 그런 행이 남은 채
downgrade하면 옛 코드의 같은-메시지 판정이 그 clientMessageId 재시도를 `IDEMPOTENCY_KEY_REUSED`로
거절한다.

Revision ID: 0029_generation_text_fingerprint
Revises: 0028_authoring_project_locale
Create Date: 2026-10-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0029_generation_text_fingerprint"
down_revision = "0028_authoring_project_locale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.add_column(
        "generation_jobs",
        sa.Column("user_text_fingerprint", sa.String(64), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.drop_column("generation_jobs", "user_text_fingerprint", schema="runtime")
