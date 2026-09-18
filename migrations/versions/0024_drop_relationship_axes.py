"""Drop the frozen four relationship axes from the run aggregate.

`familiarity`·`trust`·`comfort`·`attraction`은 `RelationshipState`에서 사라졌다. 어떤
판정도 그것을 읽지 않았고(단계는 깬 챕터에서, 정산은 공략도와 terminal blocker에서 나온다),
평가기가 축을 제안하지 않게 된 뒤로는 run 내내 `initialState` 값에서 움직이지도 않았다.
원장 digest의 재료도 아니다 — `applied_impacts`와 축 값은 digest 입력에 들어가지 않으므로
이 네 컬럼을 지워도 아카이브 계약의 decision·evidence digest는 바이트 동일하게 남는다.

**되돌릴 수 없는 삭제다.** downgrade는 네 컬럼의 **모양만** 되살린다 — 지워진 값은
복원하지 않는다. 컬럼이 `nullable=False`이고 server_default가 없으므로 되살릴 때 기존 행을
무엇으로든 채워야 하는데, 그 run이 시작한 챕터의 `initialState`는 이제 정의에도 없다(활성
정의가 축 없는 `initialState`로 재발급됐다). 그래서 downgrade는 `RelationshipState`가
가지고 있던 dataclass 기본값(10/10/10/5)을 임시 server_default로 얹어 기존 행을 채운 뒤 그
기본값을 다시 떼어 낸다. 떼어 내는 이유는 0024 이전 head의 DDL에 server_default가 없었기
때문이다 — 남겨 두면 downgrade가 옛 스키마와 어긋난다. 채운 값이 그 run의 진짜 시작값이라는
뜻은 아니다. 그 정보는 이 리비전과 함께 사라지며, 되살아나는 것은 열의 모양뿐이다.

Revision ID: 0024_drop_relationship_axes
Revises: 0023_drop_legacy_presentation
Create Date: 2026-09-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024_drop_relationship_axes"
down_revision = "0023_drop_legacy_presentation"
branch_labels = None
depends_on = None

#: 옛 `RelationshipState` dataclass 기본값. downgrade가 기존 행을 채울 때만 쓴다.
_RESTORE_DEFAULTS = (
    ("familiarity", 10),
    ("trust", 10),
    ("comfort", 10),
    ("attraction", 5),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    for name, _ in _RESTORE_DEFAULTS:
        op.drop_column("chapter_run_aggregate", name, schema="runtime")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    for name, default in _RESTORE_DEFAULTS:
        op.add_column(
            "chapter_run_aggregate",
            sa.Column(
                name,
                sa.SmallInteger(),
                nullable=False,
                server_default=sa.text(str(default)),
            ),
            schema="runtime",
        )
        op.alter_column(
            "chapter_run_aggregate",
            name,
            server_default=None,
            schema="runtime",
        )
