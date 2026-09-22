"""Immutable Aggregate versions and release membership PostgreSQL tables."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

CONTENT_SCHEMA = "content"
content_metadata = sa.MetaData(schema=CONTENT_SCHEMA)


def _published_at() -> sa.Column:
    return sa.Column(
        "published_at",
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _payload_hash_check(column: str, name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} ~ '^[0-9a-f]{{64}}$'", name=name)


characters = sa.Table(
    "characters",
    content_metadata,
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.PrimaryKeyConstraint("character_uid", name="pk_content_characters"),
)

chapters = sa.Table(
    "chapters",
    content_metadata,
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.PrimaryKeyConstraint("chapter_uid", name="pk_content_chapters"),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_chapters_character",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "chapter_uid",
        "character_uid",
        name="uq_content_chapters_owner_projection",
    ),
)

character_versions = sa.Table(
    "character_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("slug", sa.Text),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("tagline", sa.Text, nullable=False),
    sa.Column("display_order", sa.Integer, nullable=False),
    sa.Column("persona", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_character_versions"),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_character_versions_character",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "character_uid",
        "revision",
        name="uq_character_versions_owner_revision",
    ),
    sa.UniqueConstraint(
        "id",
        "character_uid",
        "display_order",
        name="uq_character_versions_release_projection",
    ),
    _payload_hash_check(
        "payload_hash",
        "ck_content_character_versions_payload_hash",
    ),
)

chapter_versions = sa.Table(
    "chapter_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("source_chapter_revision", sa.Text, nullable=False),
    sa.Column("slug", sa.Text),
    sa.Column("number", sa.Integer, nullable=False),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("goal", sa.Text, nullable=False),
    # FREE_CHAT 챕터는 턴 예산이 없다 → NULL
    sa.Column("turn_limit", sa.Integer, nullable=True),
    sa.Column("entry_stage", sa.Text, nullable=False),
    sa.Column("kernel_ready", sa.Boolean, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_chapter_versions"),
    sa.ForeignKeyConstraint(
        ["chapter_uid"],
        ["content.chapters.chapter_uid"],
        name="fk_content_chapter_versions_chapter",
        ondelete="RESTRICT",
    ),
    sa.UniqueConstraint(
        "chapter_uid",
        "revision",
        name="uq_chapter_versions_owner_revision",
    ),
    sa.UniqueConstraint(
        "id",
        "chapter_uid",
        "number",
        name="uq_chapter_versions_release_projection",
    ),
    _payload_hash_check("payload_hash", "ck_content_chapter_versions_payload_hash"),
)

generation_profile_versions = sa.Table(
    "generation_profile_versions",
    content_metadata,
    sa.Column("id", sa.BigInteger, sa.Identity(), nullable=False),
    sa.Column("revision", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("payload_hash", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("id", name="pk_content_generation_profile_versions"),
    sa.UniqueConstraint("revision", name="uq_generation_profile_versions_revision"),
    _payload_hash_check(
        "payload_hash",
        "ck_content_generation_profile_versions_payload_hash",
    ),
)

content_releases = sa.Table(
    "content_releases",
    content_metadata,
    sa.Column("id", sa.Text, nullable=False),
    sa.Column("previous_release_id", sa.Text),
    sa.Column("source_commit", sa.Text),
    sa.Column("manifest_hash", sa.Text, nullable=False),
    sa.Column("published_by", sa.Text),
    _published_at(),
    sa.PrimaryKeyConstraint("id", name="pk_content_content_releases"),
    sa.ForeignKeyConstraint(
        ["previous_release_id"],
        ["content.content_releases.id"],
        name="fk_content_releases_previous",
        ondelete="RESTRICT",
    ),
    _payload_hash_check("manifest_hash", "ck_content_releases_manifest_hash"),
)

release_characters = sa.Table(
    "release_characters",
    content_metadata,
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    # 콘텐츠 변형 축(migration 0026). persona·name·tagline이 캐릭터 버전 payload에
    # 실리므로, 언어별 버전을 pin하려면 membership 키에 언어가 있어야 한다.
    sa.Column("locale", sa.Text, nullable=False, server_default=sa.text("'ko'")),
    sa.Column("character_version_id", sa.BigInteger, nullable=False),
    sa.Column("display_order", sa.Integer, nullable=False),
    sa.PrimaryKeyConstraint(
        "release_id",
        "character_uid",
        "locale",
        name="pk_content_release_characters",
    ),
    sa.ForeignKeyConstraint(
        ["release_id"],
        ["content.content_releases.id"],
        name="fk_content_release_characters_release",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["character_uid"],
        ["content.characters.character_uid"],
        name="fk_content_release_characters_character",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["character_version_id", "character_uid", "display_order"],
        [
            "content.character_versions.id",
            "content.character_versions.character_uid",
            "content.character_versions.display_order",
        ],
        name="fk_content_release_characters_version_projection",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint(
        "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'",
        name="ck_content_release_characters_locale",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "character_version_id",
        name="uq_release_characters_snapshot_target",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "locale",
        "character_version_id",
        name="uq_release_characters_locale_snapshot",
    ),
    sa.Index(
        "idx_release_characters_page",
        "release_id",
        "display_order",
        "character_uid",
    ),
)

release_chapters = sa.Table(
    "release_chapters",
    content_metadata,
    sa.Column("release_id", sa.Text, nullable=False),
    sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
    sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
    # 콘텐츠 변형 축(migration 0025). 같은 chapterUid가 언어별 revision을 가질 수 있다.
    sa.Column("locale", sa.Text, nullable=False, server_default=sa.text("'ko'")),
    sa.Column("chapter_version_id", sa.BigInteger, nullable=False),
    sa.Column("generation_profile_version_id", sa.BigInteger, nullable=False),
    sa.Column("number", sa.Integer, nullable=False),
    sa.PrimaryKeyConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "locale",
        name="pk_content_release_chapters",
    ),
    sa.ForeignKeyConstraint(
        ["release_id", "character_uid", "locale"],
        [
            "content.release_characters.release_id",
            "content.release_characters.character_uid",
            "content.release_characters.locale",
        ],
        name="fk_content_release_chapters_release_character",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["chapter_uid", "character_uid"],
        ["content.chapters.chapter_uid", "content.chapters.character_uid"],
        name="fk_content_release_chapters_chapter_owner",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["chapter_version_id", "chapter_uid", "number"],
        [
            "content.chapter_versions.id",
            "content.chapter_versions.chapter_uid",
            "content.chapter_versions.number",
        ],
        name="fk_content_release_chapters_version_projection",
        ondelete="RESTRICT",
    ),
    sa.ForeignKeyConstraint(
        ["generation_profile_version_id"],
        ["content.generation_profile_versions.id"],
        name="fk_content_release_chapters_generation_profile_version",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint(
        "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'",
        name="ck_content_release_chapters_locale",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "chapter_version_id",
        "generation_profile_version_id",
        name="uq_release_chapters_snapshot_target",
    ),
    sa.UniqueConstraint(
        "release_id",
        "character_uid",
        "chapter_uid",
        "locale",
        "chapter_version_id",
        "generation_profile_version_id",
        name="uq_release_chapters_locale_snapshot",
    ),
    sa.Index(
        "idx_release_chapters_character",
        "release_id",
        "character_uid",
        "number",
        "chapter_uid",
    ),
)

content_release_head = sa.Table(
    "content_release_head",
    content_metadata,
    sa.Column("singleton", sa.SmallInteger, nullable=False, server_default=sa.text("1")),
    sa.Column("release_id", sa.Text, nullable=False),
    sa.PrimaryKeyConstraint("singleton", name="pk_content_content_release_head"),
    sa.ForeignKeyConstraint(
        ["release_id"],
        ["content.content_releases.id"],
        name="fk_content_release_head_release",
        ondelete="RESTRICT",
    ),
    sa.CheckConstraint("singleton = 1", name="ck_content_release_head_singleton"),
)


__all__ = [
    "CONTENT_SCHEMA",
    "chapter_versions",
    "chapters",
    "character_versions",
    "characters",
    "content_metadata",
    "content_release_head",
    "content_releases",
    "generation_profile_versions",
    "release_chapters",
    "release_characters",
]
