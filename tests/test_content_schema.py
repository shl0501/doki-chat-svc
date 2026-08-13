"""Content/runtime metadata boundary regression guards."""

from __future__ import annotations

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_metadata,
    content_pointers,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata as chat_metadata


def test_content_tables_are_not_registered_in_chat_metadata() -> None:
    assert all(table.schema == "runtime" for table in chat_metadata.tables.values())
    assert "content.content_definitions" not in chat_metadata.tables
    assert "content.content_pointers" not in chat_metadata.tables


def test_content_metadata_holds_the_complete_content_schema() -> None:
    assert {table.name for table in content_metadata.tables.values()} == {
        "content_kinds",
        "content_pointer_kinds",
        "content_definitions",
        "content_releases",
        "content_release_head",
        "content_release_definitions",
        "content_release_pointers",
        "content_pointers",
        "content_pin_slots",
    }
    assert all(table.schema == "content" for table in content_metadata.tables.values())


def test_content_definitions_primary_key_is_kind_and_revision() -> None:
    assert [column.name for column in content_definitions.primary_key] == ["kind", "revision"]
    assert content_definitions.c.content.type.python_type is str
    assert content_definitions.c.content_hash.nullable is False


def test_content_pointers_primary_key_is_kind_and_key() -> None:
    assert [column.name for column in content_pointers.primary_key] == ["kind", "key"]
    target = {
        f"{fk.column.table.name}.{fk.column.name}"
        for constraint in content_pointers.foreign_key_constraints
        for fk in constraint.elements
    }
    assert target == {
        "content_definitions.kind",
        "content_definitions.revision",
        "content_pointer_kinds.kind",
        "content_releases.id",
    }
