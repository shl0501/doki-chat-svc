"""settlements를 이진 결과(PASS|FAIL) head 스키마로 리셋한다.

Revision ID: 0013_binary_chapter_outcome
Revises: 0012_prompt_frame_kind

제품이 HOLD를 버리면서 결과는 `PASS | FAIL` 둘뿐이 됐다(설계:
docs/superpowers/specs/2026-08-21-binary-chapter-outcome-design.md). 이 리비전은
스키마만 바꾼다 — 결과값·reason code·completion action·payload·digest를 하나도
변환하지 않는다. 보존할 사용자 데이터가 없다는 결정에 따라 배포는 빈 데이터베이스에서
시작하므로, 옛 3값 정산 행이 남아 있는 데이터베이스에 실수로 적용되는 것은 부분
마이그레이션이 아니라 즉시 실패여야 한다.

downgrade도 같은 빈 테이블 전제를 요구한다 — 로컬 도구용으로 옛 컬럼명과 3값 체크
제약을 되돌려 놓을 뿐이고, 운영 롤백은 배포 전 백업 복원이지 새로 쓰인 이진 정산의
역변환이 아니다.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_binary_chapter_outcome"
down_revision = "0012_prompt_frame_kind"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_settlements_outcome"


def _require_empty_settlements() -> None:
    count = op.get_bind().execute(
        sa.text("SELECT count(*) FROM runtime.settlements")
    ).scalar_one()
    if count:
        raise RuntimeError(
            "binary chapter outcome migration requires an empty runtime.settlements table"
        )


def upgrade() -> None:
    _require_empty_settlements()
    op.drop_constraint(_CONSTRAINT, "settlements", schema="runtime", type_="check")
    op.alter_column(
        "settlements",
        "hold_reason",
        new_column_name="failure_reason",
        schema="runtime",
    )
    op.create_check_constraint(
        _CONSTRAINT,
        "settlements",
        "outcome IN ('PASS','FAIL')",
        schema="runtime",
    )


def downgrade() -> None:
    _require_empty_settlements()
    op.drop_constraint(_CONSTRAINT, "settlements", schema="runtime", type_="check")
    op.alter_column(
        "settlements",
        "failure_reason",
        new_column_name="hold_reason",
        schema="runtime",
    )
    op.create_check_constraint(
        _CONSTRAINT,
        "settlements",
        "outcome IN ('PASS','HOLD','FAIL')",
        schema="runtime",
    )
