"""0001 함정 회귀 가드 (설계 §11.1).

`migrations/versions/0001_chat_schema.py:37`은 **호출 시점의 살아있는 chat metadata**를
`create_all` 한다. 콘텐츠 테이블을 chat metadata에 등록하면 새 DB에서 0001이 그 테이블까지
만들어 버리고 뒤이은 0002의 `op.create_table`이 DuplicateTable로 죽는다 — 기존 DB는 0002가,
새 DB는 0001이 만드는 갈래가 생긴다. 이 테스트가 그 갈래를 코드 레벨에서 막는다.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_metadata,
    content_pointers,
)
from relationship_quest_chat.adapters.storage.postgres.schema import metadata as chat_metadata


def test_content_tables_are_not_registered_in_chat_metadata() -> None:
    assert "content_definitions" not in chat_metadata.tables
    assert "content_pointers" not in chat_metadata.tables


def test_content_metadata_holds_the_complete_content_schema() -> None:
    assert set(content_metadata.tables) == {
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
