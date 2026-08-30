"""Add chapter_runs.voice_set — the run's pinned voice-service set.

캐릭터→성우 매핑의 정본은 플랫폼 api이고, run 생성 요청이 값을 실어 온다.
chat-svc는 pin된 값을 발화 접수(`set`)에 그대로 나른다. NULL은 자막 폴백
(구 run·매핑 미지정 캐릭터)이다.

Revision ID: 0018_run_voice_set
Revises: 0017_opening_gen_singleton
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# alembic_version.version_num is varchar(32); keep the persisted id within it.
revision = "0018_run_voice_set"
down_revision = "0017_opening_gen_singleton"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chapter_runs",
        sa.Column("voice_set", sa.Text, nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("chapter_runs", "voice_set", schema="runtime")
