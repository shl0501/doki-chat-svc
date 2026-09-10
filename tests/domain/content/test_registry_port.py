"""Contract for the authoring/compiler file-content boundary."""

from __future__ import annotations

from typing import Any, get_type_hints

from relationship_quest_chat.ports.content_registry import (
    CONTENT_KINDS,
    POINTER_KINDS,
    ContentDefinitionSource,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)


def test_content_kinds_are_the_publishable_kinds() -> None:
    assert CONTENT_KINDS == (
        "persona",
        "relationship_profile",
        "quest",
        "chapter_definition",
        "chapter_asset",
        "activity",
        "split_prompt_bundle",
        "model_config",
        "prompt_frame",
    )


def test_pointer_kinds_are_a_subset_of_content_kinds() -> None:
    # persona/relationship_profile/model_config는 quest와 run pin이 revision으로 정확히
    # 지목하므로 pointer가 없다(설계 §5.1).
    assert POINTER_KINDS == ("quest", "chapter_asset")
    assert set(POINTER_KINDS) < set(CONTENT_KINDS)


def test_errors_share_one_runtime_error_root() -> None:
    assert issubclass(ContentSourceError, RuntimeError)
    assert issubclass(UnknownContentRevision, ContentSourceError)
    assert issubclass(UnknownContentPointer, ContentSourceError)


def test_protocol_declares_the_three_reads() -> None:
    assert set(ContentDefinitionSource.__protocol_attrs__) == {
        "raw",
        "pointer",
        "list_pointers",
    }
    hints = get_type_hints(ContentDefinitionSource.raw)
    assert hints["return"] == tuple[dict[str, Any], str]
