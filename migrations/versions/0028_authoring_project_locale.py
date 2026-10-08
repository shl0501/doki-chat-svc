"""Give Admin authoring projects a content locale.

chat-svc 콘텐츠는 언어마다 페르소나부터 챕터까지 통째로 따로 있는 팩이다. 0025·0027이 발행
목록(`release_chapters`·`release_characters`)에 언어 축을 넣었고, backoffice 저작 프로젝트는
그 팩 하나를 소유한다. 그래서 한 캐릭터는 언어마다 저작 프로젝트를 하나씩 가진다. 이
리비전은 프로젝트에 `locale`을 주고, 플랫폼 캐릭터 ID·캐릭터 UID의 고유성을
`(값, locale)` 고유성으로 넓힌다. 리비전·문서·초안·리뷰·승격은 프로젝트에 매달려 있으므로
바꾸지 않는다.

토큰 문법 check는 0025·0027과 같다(소문자 2~3자 + 선택적 하위 태그). 발행 가능한 언어는
코드 상수가 정하고 migration은 문법만 본다. `server_default 'ko'`는 기존 행을 채우고 남는다.

downgrade는 구조만 되돌린다. 같은 캐릭터에 언어가 다른 프로젝트가 둘 이상 있으면 옛 고유성
복원이 실패하므로, 이 리비전의 downgrade는 ko-only 시대의 되돌리기라는 가정을 남긴다.

Revision ID: 0028_authoring_project_locale
Revises: 0027_release_character_locale
Create Date: 2026-09-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0028_authoring_project_locale"
down_revision = "0027_release_character_locale"
branch_labels = None
depends_on = None

# 0025·0027과 같은 문법이다(aggregates.LOCALE_TOKEN_PATTERN).
_LOCALE_GRAMMAR = "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'"
# 0007이 컬럼 수준 unique=True로 만든 제약이다. 이름은 PostgreSQL 기본 규칙이 붙였다.
_LEGACY_UNIQUES = (
    ("authoring_projects_platform_character_id_key", "platform_character_id"),
    ("authoring_projects_character_uid_key", "character_uid"),
)
_LOCALE_UNIQUES = (
    ("uq_admin_authoring_projects_platform_locale", "platform_character_id"),
    ("uq_admin_authoring_projects_character_locale", "character_uid"),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.add_column(
        "authoring_projects",
        sa.Column("locale", sa.Text(), nullable=False, server_default=sa.text("'ko'")),
        schema="admin",
    )
    op.create_check_constraint(
        "ck_admin_authoring_projects_locale",
        "authoring_projects",
        _LOCALE_GRAMMAR,
        schema="admin",
    )
    for name, _column in _LEGACY_UNIQUES:
        op.drop_constraint(name, "authoring_projects", type_="unique", schema="admin")
    for name, column in _LOCALE_UNIQUES:
        op.create_unique_constraint(name, "authoring_projects", [column, "locale"], schema="admin")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    for name, _column in _LOCALE_UNIQUES:
        op.drop_constraint(name, "authoring_projects", type_="unique", schema="admin")
    for name, column in _LEGACY_UNIQUES:
        op.create_unique_constraint(name, "authoring_projects", [column], schema="admin")
    op.drop_constraint(
        "ck_admin_authoring_projects_locale",
        "authoring_projects",
        type_="check",
        schema="admin",
    )
    op.drop_column("authoring_projects", "locale", schema="admin")
