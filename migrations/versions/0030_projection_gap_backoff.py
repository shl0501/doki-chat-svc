"""Record how long a run's assessment projection has been blocked by a turn gap.

projector는 `assessedThroughTurn + 1`부터 연속된 결과만 반영한다. 앞 턴 평가가 FAILED로 끝나고 뒤
턴 결과만 있으면 반영은 영원히 gap이고, 지금은 poll 간격(1초)마다 같은 시도를 되풀이하며
`assessment.projected`를 남긴다(운영 run_b237: 6턴 FAILED, 7·8턴 DONE, 정산 영구 대기).

이 리비전은 `runtime.assessment_projection_jobs`에 세 컬럼을 더한다.

- `gap_streak integer not null default 0`: 연속으로 gap이라 반영하지 못한 횟수
- `gap_since timestamptz null`: 이번 gap이 처음 관측된 시각
- `gap_alerted_at timestamptz null`: 마지막 정체 경고 시각

재시도 간격 백오프·정체 경고·`GET /v1/runs/{id}`의 `assessment.blocked`가 이 값을 읽는다.
PostgreSQL 11+에서 상수 기본값 NOT NULL 컬럼 추가는 메타데이터만 바꾸므로 테이블 재작성이 없다.
기존 행은 0·null로 시작하고, 진행 중인 gap은 다음 반영 시도부터 기록된다. 옛 이미지는 이 컬럼을
읽지도 쓰지도 않는다. downgrade는 세 컬럼을 지운다.

Revision ID: 0030_projection_gap_backoff
Revises: 0029_generation_text_fingerprint
Create Date: 2026-11-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030_projection_gap_backoff"
down_revision = "0029_generation_text_fingerprint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.add_column(
        "assessment_projection_jobs",
        sa.Column("gap_streak", sa.Integer, nullable=False, server_default=sa.text("0")),
        schema="runtime",
    )
    op.add_column(
        "assessment_projection_jobs",
        sa.Column("gap_since", sa.TIMESTAMP(timezone=True), nullable=True),
        schema="runtime",
    )
    op.add_column(
        "assessment_projection_jobs",
        sa.Column("gap_alerted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        schema="runtime",
    )


def downgrade() -> None:
    # contract-step: 0030 컬럼은 이 리비전 이전 이미지가 읽지 않는다(downgrade 전용)
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.drop_column("assessment_projection_jobs", "gap_alerted_at", schema="runtime")
    op.drop_column("assessment_projection_jobs", "gap_since", schema="runtime")
    op.drop_column("assessment_projection_jobs", "gap_streak", schema="runtime")
