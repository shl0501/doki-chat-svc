"""Add the content locale axis to release chapters and runtime runs.

`locale`은 콘텐츠 변형 축이다. 같은 `chapterUid`가 언어별 revision을 여러 개 가질 수
있다(EN 퀘스트는 ko와 같은 chapterUid를 재사용하고 persona·bundle만 갈아낀다), 그래서
membership 키에 언어가 들어가야 어떤 run이 어느 언어의 콘텐츠를 pin했는지가 DB 계약이
된다. M1은 배선뿐이다 — ko-only 발행이고 EN 자산은 포인터 매니페스트에 없어 compile이
여전히 ko-only다. 발행 여부 판정은 설정 플래그가 아니라 콘텐츠 존재로만 한다.

토큰은 소문자 2~3자 + 선택적 하위 태그(`ko`·`en`·`pt-BR`) 문법 check다. IN 목록이
아닌 이유는 확장점이다 — 새 언어는 코드 상수(`SUPPORTED_CONTENT_LOCALES`) 확장 하나로
들어오고 migration은 필요 없다. `server_default 'ko'`는 기존 행을 채우기 위한 것이고
살아 남는다 — 새 행은 코드가 언제나 명시한다.

**membership 키 확장**. `content.release_chapters`의 PK는 3컬럼에서
`(release_id, character_uid, chapter_uid, locale)`로 바뀌고, 6컬럼 unique
`uq_release_chapters_locale_snapshot`이 run 스냅샷 FK의 참조 대상이 된다 — 기존
5컬럼 FK(`fk_run_content_snapshots_chapter_membership`)는 locale 없는
`uq_release_chapters_snapshot_target`을 가리켰으므로 drop 뒤 locale을 포함한 6컬럼
FK로 재건된다. `use_alter` FK라 drop→add 순서가 계약이다. 기존 5컬럼 unique는
유지한다 — 같은 (release, chapter, version id) 쌍이 locale만 다르게 중복되는 걸
막아 준다. `runtime.chapter_runs.locale`은 run이 만들어진 언어의 pin이고, FK 강제는
스냅샷 6컬럼 FK가 대신 한다.

downgrade는 0024와 같이 **구조만** 복원한다. locale이 붙은 행이 하나라도 있으면
3컬럼 PK 복원이 충돌하므로, 이 리비전의 downgrade는 ko-only 시대의 되돌리기라는
가정을 문서로 남긴다.

Revision ID: 0025_release_chapter_locale
Revises: 0024_drop_relationship_axes
Create Date: 2026-09-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025_release_chapter_locale"
down_revision = "0024_drop_relationship_axes"
branch_labels = None
depends_on = None

# 코드 상수(aggregates.SUPPORTED_CONTENT_LOCALES)와 같은 문법이다.
_LOCALE_GRAMMAR = "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'"
_CHAPTER_MEMBERSHIP_LOCAL_COLS = (
    "release_id",
    "character_uid",
    "chapter_uid",
    "locale",
    "chapter_version_id",
    "generation_profile_version_id",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.add_column(
        "release_chapters",
        sa.Column("locale", sa.Text(), nullable=False, server_default=sa.text("'ko'")),
        schema="content",
    )
    op.create_check_constraint(
        "ck_content_release_chapters_locale",
        "release_chapters",
        _LOCALE_GRAMMAR,
        schema="content",
    )
    op.drop_constraint(
        "pk_content_release_chapters", "release_chapters", type_="primary", schema="content"
    )
    op.create_primary_key(
        "pk_content_release_chapters",
        "release_chapters",
        ["release_id", "character_uid", "chapter_uid", "locale"],
        schema="content",
    )
    op.create_unique_constraint(
        "uq_release_chapters_locale_snapshot",
        "release_chapters",
        list(_CHAPTER_MEMBERSHIP_LOCAL_COLS),
        schema="content",
    )
    op.add_column(
        "chapter_runs",
        sa.Column("locale", sa.Text(), nullable=False, server_default=sa.text("'ko'")),
        schema="runtime",
    )
    op.create_check_constraint(
        "ck_chapter_runs_locale", "chapter_runs", _LOCALE_GRAMMAR, schema="runtime"
    )
    op.add_column(
        "run_content_snapshots",
        sa.Column("locale", sa.Text(), nullable=False, server_default=sa.text("'ko'")),
        schema="runtime",
    )
    op.drop_constraint(
        "fk_run_content_snapshots_chapter_membership",
        "run_content_snapshots",
        type_="foreignkey",
        schema="runtime",
    )
    op.create_foreign_key(
        "fk_run_content_snapshots_chapter_membership",
        "run_content_snapshots",
        "release_chapters",
        list(_CHAPTER_MEMBERSHIP_LOCAL_COLS),
        list(_CHAPTER_MEMBERSHIP_LOCAL_COLS),
        ondelete="RESTRICT",
        source_schema="runtime",
        referent_schema="content",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.drop_constraint(
        "fk_run_content_snapshots_chapter_membership",
        "run_content_snapshots",
        type_="foreignkey",
        schema="runtime",
    )
    op.drop_column("run_content_snapshots", "locale", schema="runtime")
    op.create_foreign_key(
        "fk_run_content_snapshots_chapter_membership",
        "run_content_snapshots",
        "release_chapters",
        ["release_id", "character_uid", "chapter_uid", "chapter_version_id",
         "generation_profile_version_id"],
        ["release_id", "character_uid", "chapter_uid", "chapter_version_id",
         "generation_profile_version_id"],
        ondelete="RESTRICT",
        source_schema="runtime",
        referent_schema="content",
    )
    op.drop_constraint("ck_chapter_runs_locale", "chapter_runs", type_="check", schema="runtime")
    op.drop_column("chapter_runs", "locale", schema="runtime")
    op.drop_constraint(
        "uq_release_chapters_locale_snapshot",
        "release_chapters",
        type_="unique",
        schema="content",
    )
    op.drop_constraint(
        "pk_content_release_chapters", "release_chapters", type_="primary", schema="content"
    )
    op.create_primary_key(
        "pk_content_release_chapters",
        "release_chapters",
        ["release_id", "character_uid", "chapter_uid"],
        schema="content",
    )
    op.drop_constraint(
        "ck_content_release_chapters_locale", "release_chapters", type_="check", schema="content"
    )
    op.drop_column("release_chapters", "locale", schema="content")
