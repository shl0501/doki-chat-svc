"""콘텐츠 저장소 스키마 (SQLAlchemy Core) — 설계 §5.1 DDL의 단일 정본.

**chat metadata(`schema.py`)와 분리된 별도 `MetaData`다.** 0001이 chat metadata를
`create_all` 하기 때문이다(§11.1) — 여기 두 테이블을 chat metadata에 얹으면 새 DB에서 0001이
먼저 만들어 버리고 0002의 `op.create_table`이 DuplicateTable로 죽는다. 별도 metadata면 새 DB든
기존 DB든 콘텐츠 테이블을 만드는 것은 언제나 0002 하나뿐이다.

`content`는 JSONB가 아니라 TEXT다(§5.2). 세 로더가 `sha256(파일 raw bytes)`를 `source_digest`로
스펙에 싣고 그 값이 Langfuse managed prompt 메타데이터의 `personaDigest`/
`relationshipProfileDigest`로 나가 왕복 검증에 쓰인다. JSONB는 키 순서와 공백을 보존하지 않아
재직렬화하면 정상 데이터에서도 digest가 달라진다.
"""

from __future__ import annotations

import sqlalchemy as sa

content_metadata = sa.MetaData()

content_definitions = sa.Table(
    "content_definitions",
    content_metadata,
    # persona | relationship_profile | quest | chapter_asset | model_config
    sa.Column("kind", sa.Text, primary_key=True),
    sa.Column("revision", sa.Text, primary_key=True),
    # 원본 파일 바이트를 UTF-8 텍스트 그대로. BOM/CRLF/NUL은 publish가 막는다(§5.2).
    sa.Column("content", sa.Text, nullable=False),
    # sha256(원본 파일 raw bytes). publish 시점에 한 번 계산하고 다시 계산하지 않는다(§14-1).
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.Column(
        "published_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
)

# "현재 서빙본" 지시자. revision을 직접 알지 못하는 조회에만 존재한다 — persona·프로필·모델
# 설정은 quest와 run pin이 revision으로 정확히 지목하므로 pointer가 없다(§5.1).
content_pointers = sa.Table(
    "content_pointers",
    content_metadata,
    sa.Column("kind", sa.Text, primary_key=True),  # quest | chapter_asset
    # quest: characterId, chapter_asset: chapterId
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column(
        "updated_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    ),
    sa.ForeignKeyConstraint(
        ["kind", "revision"],
        ["content_definitions.kind", "content_definitions.revision"],
        name="fk_content_pointers_definition",
    ),
)

__all__ = ["content_definitions", "content_metadata", "content_pointers"]
