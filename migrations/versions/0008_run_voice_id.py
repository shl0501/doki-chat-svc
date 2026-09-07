"""Rename the run's pinned voice column voice_set → voice_id.

`chapter_runs.voice_set` 의 값은 처음부터 voice-svc 의 영구 Voice UUID 였고 발화 접수에는
`voice_id` 로 나갔다. "세트"("1-ai" 같은 성우 세트 별칭)는 voice-svc 가 더 이상 받지 않는
옛 모양이라 이름이 값을 거짓말했다. 세션 body(`voiceId`)·파이썬 이름(`voice_id`)과 함께
컬럼도 같은 이름으로 맞춘다. 타입·nullable·값은 그대로다(NULL = 자막 폴백).

**한 번에 rename 한다**(expand/contract 로 나누지 않는다). 마이그레이션은 태스크 교체보다
먼저 돌므로, 그 창에서 옛 태스크의 `chapter_runs` INSERT 와 `_header_query` SELECT 가 이
이름으로 깨진다 — 0005 가 피하려던 바로 그 창이다. 그래도 나누지 않는 이유: prod 배포 이전이고
dev 만 돌고 있으며, 실패는 트랜잭션 단위라 부분 상태를 남기지 않고 태스크 교체와 함께 끝난다.
나누면 컬럼 하나의 이름 때문에 두 릴리스에 걸친 이중 쓰기 코드와 마이그레이션 둘이 필요한데,
그 비용이 dev 의 몇 분짜리 5xx 보다 크다. prod 가 생긴 뒤에는 이 선택을 반복하지 않는다 —
그때는 0005/0006 처럼 나눈다.

downgrade 는 이름만 되돌린다. 값은 잃지 않는다.

Revision ID: 0008_run_voice_id
Revises: 0007_authoring_workspace
Create Date: 2026-09-08
"""

from __future__ import annotations

from alembic import op

revision = "0008_run_voice_id"
down_revision = "0007_authoring_workspace"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("chapter_runs", "voice_set", new_column_name="voice_id", schema="runtime")


def downgrade() -> None:
    op.alter_column("chapter_runs", "voice_id", new_column_name="voice_set", schema="runtime")
