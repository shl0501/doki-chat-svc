"""Add chapter_runs.user_display_name — 이 run에서 캐릭터가 부를 사용자 이름.

지금까지 사용자 이름은 `DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"` 상수 하나였다.
프로세스 수명 동안 하나뿐인 `PipelineFactory`가 그 값을 들고 있어서, 누가 대화하든
캐릭터는 같은 이름으로 불렀다.

`voice_set`과 같은 자리에 같은 방식으로 pin한다 — 이름의 정본은 플랫폼 api(회원 프로필)이고
chat-svc는 run 생성 요청이 실어 온 값을 저장했다가 프롬프트에 넣기만 한다. NULL이면 예전처럼
상수를 쓴다(구 run과 이름을 안 보낸 클라이언트).

Revision ID: 0019_run_user_display_name
Revises: 0018_run_voice_set
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# alembic_version.version_num is varchar(32); keep the persisted id within it.
revision = "0019_run_user_display"
down_revision = "0018_run_voice_set"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chapter_runs",
        sa.Column("user_display_name", sa.Text, nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("chapter_runs", "user_display_name", schema="runtime")
