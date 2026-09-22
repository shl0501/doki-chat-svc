"""Add the content locale axis to release characters.

0025는 챕터 membership에 언어를 주었지만 캐릭터 membership은 `(release_id,
character_uid)` 그대로였다. persona·name·tagline은 챕터가 아니라 **캐릭터 버전
payload**에 실리므로, `locale="en"`으로 만든 run도 ko 캐릭터 버전을 읽었다 —
영어 run이 한국어 persona로 말한다. persona를 챕터 payload로 옮기면 ko 릴리스의
manifest_hash가 통째로 움직여 서빙 wire 고정이 깨지므로, 0025와 **동형으로**
캐릭터 membership에 언어 축을 준다.

토큰 문법 check는 0025와 같다(소문자 2~3자 + 선택적 하위 태그). IN 목록이 아닌
이유도 같다 — 새 언어는 코드 상수(`SUPPORTED_CONTENT_LOCALES`) 확장 하나로
들어오고 migration은 필요 없다. `server_default 'ko'`는 기존 행을 채우고 살아
남는다. 새 행은 코드가 언제나 명시한다.

**membership 키 확장**. `content.release_characters`의 PK는
`(release_id, character_uid, locale)`이 되고, 4컬럼 unique
`uq_release_characters_locale_snapshot`이 run 스냅샷 FK의 참조 대상이 된다.
세 FK가 옛 키를 참조하고 있었으므로 drop→재건 순서가 계약이다.

1. `fk_run_content_snapshots_character_membership`(runtime, `use_alter`)은
   3컬럼 unique를 가리켰다 → drop 뒤 locale을 포함한 4컬럼으로 재건한다.
2. `fk_content_release_chapters_release_character`는 PK 자체를 가리켰다 →
   PK를 바꾸려면 먼저 drop해야 하고, 재건할 때 locale을 함께 건다. 이 FK가 곧
   "그 언어의 챕터 membership은 그 언어의 캐릭터 membership을 요구한다"는 DB 계약이다.

기존 3컬럼 unique `uq_release_characters_snapshot_target`은 유지한다 — 같은
(release, character, version id) 쌍이 locale만 다르게 중복되는 걸 막아 준다. 즉 한
언어 membership은 그 언어로 저작된 **자기 버전**을 가리켜야 한다.

downgrade는 0025와 같이 **구조만** 복원한다. locale이 붙은 행이 하나라도 있으면
2컬럼 PK 복원이 충돌하므로, 이 리비전의 downgrade는 ko-only 시대의 되돌리기라는
가정을 문서로 남긴다.

Revision ID: 0026_release_character_locale
Revises: 0025_release_chapter_locale
Create Date: 2026-09-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026_release_character_locale"
down_revision = "0025_release_chapter_locale"
branch_labels = None
depends_on = None

# 코드 상수(aggregates.SUPPORTED_CONTENT_LOCALES)와 같은 문법이다.
_LOCALE_GRAMMAR = "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'"
_CHARACTER_MEMBERSHIP_COLS = (
    "release_id",
    "character_uid",
    "locale",
    "character_version_id",
)
_RELEASE_CHARACTER_KEY = ("release_id", "character_uid", "locale")


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.add_column(
        "release_characters",
        sa.Column("locale", sa.Text(), nullable=False, server_default=sa.text("'ko'")),
        schema="content",
    )
    op.create_check_constraint(
        "ck_content_release_characters_locale",
        "release_characters",
        _LOCALE_GRAMMAR,
        schema="content",
    )
    op.drop_constraint(
        "fk_run_content_snapshots_character_membership",
        "run_content_snapshots",
        type_="foreignkey",
        schema="runtime",
    )
    op.drop_constraint(
        "fk_content_release_chapters_release_character",
        "release_chapters",
        type_="foreignkey",
        schema="content",
    )
    op.drop_constraint(
        "pk_content_release_characters", "release_characters", type_="primary", schema="content"
    )
    op.create_primary_key(
        "pk_content_release_characters",
        "release_characters",
        list(_RELEASE_CHARACTER_KEY),
        schema="content",
    )
    op.create_unique_constraint(
        "uq_release_characters_locale_snapshot",
        "release_characters",
        list(_CHARACTER_MEMBERSHIP_COLS),
        schema="content",
    )
    op.create_foreign_key(
        "fk_content_release_chapters_release_character",
        "release_chapters",
        "release_characters",
        list(_RELEASE_CHARACTER_KEY),
        list(_RELEASE_CHARACTER_KEY),
        ondelete="RESTRICT",
        source_schema="content",
        referent_schema="content",
    )
    op.create_foreign_key(
        "fk_run_content_snapshots_character_membership",
        "run_content_snapshots",
        "release_characters",
        list(_CHARACTER_MEMBERSHIP_COLS),
        list(_CHARACTER_MEMBERSHIP_COLS),
        ondelete="RESTRICT",
        source_schema="runtime",
        referent_schema="content",
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.drop_constraint(
        "fk_run_content_snapshots_character_membership",
        "run_content_snapshots",
        type_="foreignkey",
        schema="runtime",
    )
    op.drop_constraint(
        "fk_content_release_chapters_release_character",
        "release_chapters",
        type_="foreignkey",
        schema="content",
    )
    op.drop_constraint(
        "uq_release_characters_locale_snapshot",
        "release_characters",
        type_="unique",
        schema="content",
    )
    op.drop_constraint(
        "pk_content_release_characters", "release_characters", type_="primary", schema="content"
    )
    op.create_primary_key(
        "pk_content_release_characters",
        "release_characters",
        ["release_id", "character_uid"],
        schema="content",
    )
    op.create_foreign_key(
        "fk_content_release_chapters_release_character",
        "release_chapters",
        "release_characters",
        ["release_id", "character_uid"],
        ["release_id", "character_uid"],
        ondelete="RESTRICT",
        source_schema="content",
        referent_schema="content",
    )
    op.create_foreign_key(
        "fk_run_content_snapshots_character_membership",
        "run_content_snapshots",
        "release_characters",
        ["release_id", "character_uid", "character_version_id"],
        ["release_id", "character_uid", "character_version_id"],
        ondelete="RESTRICT",
        source_schema="runtime",
        referent_schema="content",
    )
    op.drop_constraint(
        "ck_content_release_characters_locale",
        "release_characters",
        type_="check",
        schema="content",
    )
    op.drop_column("release_characters", "locale", schema="content")
