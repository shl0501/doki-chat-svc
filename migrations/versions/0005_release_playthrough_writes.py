"""Stop requiring a playthrough on every run (expand step of the retirement).

회차(playthrough)는 제품 상태라 api-svc 가 갖는다(ADR-0017). 엔진에 남는 것은 run 과
`carryover_from_run_id` 사슬뿐이고, 0004 로 소유자까지 run 이 직접 들게 되면서
`chapter_runs.playthrough_id` 를 읽는 코드는 전부 사라졌다.

여기서는 **쓰기 의무만 놓는다** — 컬럼을 nullable 로 풀고 FK 와 playthrough 축 인덱스를
지운다. 컬럼과 `quest_playthroughs` 표 자체를 지우는 것은 다음 마이그레이션이다. 배포 중
잠깐은 옛 태스크가 아직 이 컬럼에 값을 쓰는데, nullable 로만 풀어 두면 그 쓰기도 새 코드의
NULL 쓰기도 둘 다 성립한다. 한 번에 지우면 그 창에서 옛 태스크의 INSERT 가 깨진다.

Revision ID: 0005_release_playthrough_writes
Revises: 0004_run_owner_columns
Create Date: 2026-09-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_release_playthrough_writes"
down_revision = "0004_run_owner_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_chapter_runs_playthrough",
        "chapter_runs",
        type_="foreignkey",
        schema="runtime",
    )
    op.drop_index("idx_chapter_runs_playthrough", table_name="chapter_runs", schema="runtime")
    op.alter_column("chapter_runs", "playthrough_id", nullable=True, schema="runtime")


def downgrade() -> None:
    # 되돌리려면 값이 다시 필요하다. 새 코드가 남긴 NULL 은 이 run 의 소유자로 만든
    # playthrough 한 줄로 채운다 — 회차 구분이 없으므로 소유자×캐릭터당 하나면 족하다.
    op.execute(
        "INSERT INTO runtime.quest_playthroughs "
        "            (id, user_id, character_uid, content_release_id, status) "
        "     SELECT DISTINCT ON (r.user_id, r.character_uid) "
        "            'quest_restored_' || md5(r.user_id || r.character_uid::text), "
        "            r.user_id, r.character_uid, r.content_release_id, 'ACTIVE' "
        "       FROM runtime.chapter_runs AS r "
        "      WHERE r.playthrough_id IS NULL "
        "   ORDER BY r.user_id, r.character_uid, r.started_at "
        " ON CONFLICT (id) DO NOTHING"
    )
    op.execute(
        "UPDATE runtime.chapter_runs AS r "
        "   SET playthrough_id = "
        "       'quest_restored_' || md5(r.user_id || r.character_uid::text) "
        " WHERE r.playthrough_id IS NULL"
    )
    op.alter_column("chapter_runs", "playthrough_id", nullable=False, schema="runtime")
    op.create_index(
        "idx_chapter_runs_playthrough",
        "chapter_runs",
        ["playthrough_id", sa.text("started_at DESC")],
        schema="runtime",
    )
    op.create_foreign_key(
        "fk_chapter_runs_playthrough",
        "chapter_runs",
        "quest_playthroughs",
        ["playthrough_id"],
        ["id"],
        ondelete="RESTRICT",
        source_schema="runtime",
        referent_schema="runtime",
    )
