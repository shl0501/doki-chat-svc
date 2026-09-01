"""Aggregate content and runtime snapshot metadata contract."""

from __future__ import annotations

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import content_schema
from relationship_quest_chat.adapters.storage.postgres import schema as runtime_schema

content_metadata = content_schema.content_metadata
runtime_metadata = runtime_schema.metadata


def _columns(constraint: sa.ColumnCollectionConstraint) -> tuple[str, ...]:
    return tuple(column.name for column in constraint.columns)


def _named_constraints(table: sa.Table, kind: type) -> dict[str, tuple[str, ...]]:
    return {
        str(constraint.name): _columns(constraint)
        for constraint in table.constraints
        if isinstance(constraint, kind)
    }


def _foreign_keys(table: sa.Table) -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    return {
        str(constraint.name): (
            _columns(constraint),
            tuple(element.target_fullname for element in constraint.elements),
        )
        for constraint in table.foreign_key_constraints
    }


def test_content_metadata_has_only_aggregate_release_tables() -> None:
    assert {table.name for table in content_metadata.tables.values()} == {
        "characters",
        "chapters",
        "character_versions",
        "chapter_versions",
        "generation_profile_versions",
        "content_releases",
        "release_characters",
        "release_chapters",
        "content_release_head",
    }
    assert all(table.schema == "content" for table in content_metadata.tables.values())


def test_content_primary_keys_are_named_and_use_canonical_identity() -> None:
    characters = content_schema.characters
    chapters = content_schema.chapters
    character_versions = content_schema.character_versions
    chapter_versions = content_schema.chapter_versions
    generation_profile_versions = content_schema.generation_profile_versions
    content_releases = content_schema.content_releases
    release_characters = content_schema.release_characters
    release_chapters = content_schema.release_chapters
    content_release_head = content_schema.content_release_head
    expected = {
        characters: ("pk_content_characters", ("character_uid",)),
        chapters: ("pk_content_chapters", ("chapter_uid",)),
        character_versions: ("pk_content_character_versions", ("id",)),
        chapter_versions: ("pk_content_chapter_versions", ("id",)),
        generation_profile_versions: (
            "pk_content_generation_profile_versions",
            ("id",),
        ),
        content_releases: ("pk_content_content_releases", ("id",)),
        release_characters: (
            "pk_content_release_characters",
            ("release_id", "character_uid"),
        ),
        release_chapters: (
            "pk_content_release_chapters",
            ("release_id", "character_uid", "chapter_uid"),
        ),
        content_release_head: (
            "pk_content_content_release_head",
            ("singleton",),
        ),
    }
    for table, (name, columns) in expected.items():
        assert table.primary_key.name == name
        assert _columns(table.primary_key) == columns

    assert isinstance(characters.c.character_uid.type, sa.Uuid)
    assert isinstance(chapters.c.chapter_uid.type, sa.Uuid)
    for table in (character_versions, chapter_versions, generation_profile_versions):
        assert isinstance(table.c.id.type, sa.BigInteger)
        assert isinstance(table.c.id.server_default, sa.Identity)


def test_content_foreign_keys_bind_owners_and_release_projections() -> None:
    chapters = content_schema.chapters
    character_versions = content_schema.character_versions
    chapter_versions = content_schema.chapter_versions
    release_characters = content_schema.release_characters
    release_chapters = content_schema.release_chapters
    content_releases = content_schema.content_releases
    content_release_head = content_schema.content_release_head
    assert _foreign_keys(chapters) == {
        "fk_content_chapters_character": (
            ("character_uid",),
            ("content.characters.character_uid",),
        )
    }
    assert _foreign_keys(character_versions) == {
        "fk_content_character_versions_character": (
            ("character_uid",),
            ("content.characters.character_uid",),
        )
    }
    assert _foreign_keys(chapter_versions) == {
        "fk_content_chapter_versions_chapter": (
            ("chapter_uid",),
            ("content.chapters.chapter_uid",),
        )
    }
    assert _foreign_keys(content_releases) == {
        "fk_content_releases_previous": (
            ("previous_release_id",),
            ("content.content_releases.id",),
        )
    }
    assert _foreign_keys(release_characters) == {
        "fk_content_release_characters_character": (
            ("character_uid",),
            ("content.characters.character_uid",),
        ),
        "fk_content_release_characters_release": (
            ("release_id",),
            ("content.content_releases.id",),
        ),
        "fk_content_release_characters_version_projection": (
            ("character_version_id", "character_uid", "display_order"),
            (
                "content.character_versions.id",
                "content.character_versions.character_uid",
                "content.character_versions.display_order",
            ),
        ),
    }
    assert _foreign_keys(release_chapters) == {
        "fk_content_release_chapters_chapter_owner": (
            ("chapter_uid", "character_uid"),
            (
                "content.chapters.chapter_uid",
                "content.chapters.character_uid",
            ),
        ),
        "fk_content_release_chapters_generation_profile_version": (
            ("generation_profile_version_id",),
            ("content.generation_profile_versions.id",),
        ),
        "fk_content_release_chapters_release_character": (
            ("release_id", "character_uid"),
            (
                "content.release_characters.release_id",
                "content.release_characters.character_uid",
            ),
        ),
        "fk_content_release_chapters_version_projection": (
            ("chapter_version_id", "chapter_uid", "number"),
            (
                "content.chapter_versions.id",
                "content.chapter_versions.chapter_uid",
                "content.chapter_versions.number",
            ),
        ),
    }
    assert _foreign_keys(content_release_head) == {
        "fk_content_release_head_release": (
            ("release_id",),
            ("content.content_releases.id",),
        )
    }


def test_content_uniques_and_indexes_preserve_version_and_page_lookup_keys() -> None:
    chapters = content_schema.chapters
    character_versions = content_schema.character_versions
    chapter_versions = content_schema.chapter_versions
    generation_profile_versions = content_schema.generation_profile_versions
    release_characters = content_schema.release_characters
    release_chapters = content_schema.release_chapters
    assert _named_constraints(chapters, sa.UniqueConstraint) == {
        "uq_content_chapters_owner_projection": ("chapter_uid", "character_uid")
    }
    assert _named_constraints(character_versions, sa.UniqueConstraint) == {
        "uq_character_versions_owner_revision": ("character_uid", "revision"),
        "uq_character_versions_release_projection": (
            "id",
            "character_uid",
            "display_order",
        ),
    }
    assert _named_constraints(chapter_versions, sa.UniqueConstraint) == {
        "uq_chapter_versions_owner_revision": ("chapter_uid", "revision"),
        "uq_chapter_versions_release_projection": ("id", "chapter_uid", "number"),
    }
    assert _named_constraints(generation_profile_versions, sa.UniqueConstraint) == {
        "uq_generation_profile_versions_revision": ("revision",)
    }
    assert _named_constraints(release_characters, sa.UniqueConstraint) == {
        "uq_release_characters_snapshot_target": (
            "release_id",
            "character_uid",
            "character_version_id",
        )
    }
    assert _named_constraints(release_chapters, sa.UniqueConstraint) == {
        "uq_release_chapters_snapshot_target": (
            "release_id",
            "character_uid",
            "chapter_uid",
            "chapter_version_id",
            "generation_profile_version_id",
        )
    }
    assert {
        index.name: tuple(column.name for column in index.columns)
        for index in release_characters.indexes
    } == {
        "idx_release_characters_page": (
            "release_id",
            "display_order",
            "character_uid",
        )
    }
    assert {
        index.name: tuple(column.name for column in index.columns)
        for index in release_chapters.indexes
    } == {
        "idx_release_chapters_character": (
            "release_id",
            "character_uid",
            "number",
            "chapter_uid",
        )
    }


def test_content_hash_and_singleton_checks_are_named() -> None:
    character_versions = content_schema.character_versions
    chapter_versions = content_schema.chapter_versions
    generation_profile_versions = content_schema.generation_profile_versions
    content_releases = content_schema.content_releases
    content_release_head = content_schema.content_release_head
    expected = {
        character_versions: {"ck_content_character_versions_payload_hash"},
        chapter_versions: {"ck_content_chapter_versions_payload_hash"},
        generation_profile_versions: {"ck_content_generation_profile_versions_payload_hash"},
        content_releases: {"ck_content_releases_manifest_hash"},
        content_release_head: {"ck_content_release_head_singleton"},
    }
    for table, names in expected.items():
        assert set(_named_constraints(table, sa.CheckConstraint)) == names


def test_runtime_snapshot_replaces_legacy_pin_tables_and_has_release_membership_fks() -> None:
    run_content_snapshots = runtime_schema.run_content_snapshots
    assert "runtime.run_content_pins" not in runtime_metadata.tables
    assert "runtime.run_generation_pins" not in runtime_metadata.tables
    assert run_content_snapshots.primary_key.name == "pk_runtime_run_content_snapshots"
    assert _columns(run_content_snapshots.primary_key) == ("run_id",)
    assert _foreign_keys(run_content_snapshots) == {
        "fk_run_content_snapshots_character_membership": (
            ("release_id", "character_uid", "character_version_id"),
            (
                "content.release_characters.release_id",
                "content.release_characters.character_uid",
                "content.release_characters.character_version_id",
            ),
        ),
        "fk_run_content_snapshots_chapter_membership": (
            (
                "release_id",
                "character_uid",
                "chapter_uid",
                "chapter_version_id",
                "generation_profile_version_id",
            ),
            (
                "content.release_chapters.release_id",
                "content.release_chapters.character_uid",
                "content.release_chapters.chapter_uid",
                "content.release_chapters.chapter_version_id",
                "content.release_chapters.generation_profile_version_id",
            ),
        ),
        "fk_run_content_snapshots_run_release": (
            ("run_id", "release_id"),
            ("runtime.chapter_runs.id", "runtime.chapter_runs.content_release_id"),
        ),
    }
