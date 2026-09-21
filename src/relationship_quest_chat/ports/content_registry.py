"""Authoring/compiler content-definition reads over the Git ``data/`` tree.

Production API and workers consume typed Aggregate versions through
``ContentRepository``. This protocol remains only for file-backed authoring, compiler,
validation, golden-test, and evaluation paths. ``raw()`` returns the payload plus the
SHA-256 digest of the original file bytes.
"""
from __future__ import annotations

from typing import Any, Protocol

from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE

CONTENT_KINDS: tuple[str, ...] = (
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

# pointer를 갖는 kind. quest는 characterId, chapter_asset은 chapterId가 key다(§5.1).
POINTER_KINDS: tuple[str, ...] = ("quest", "chapter_asset")


class ContentSourceError(RuntimeError):
    """콘텐츠 저장소 조회 실패의 기본 타입."""


class UnknownContentRevision(ContentSourceError):
    """`(kind, revision)` 정의가 저장소에 없다."""


class UnknownContentPointer(ContentSourceError):
    """`(kind, key)` pointer가 저장소에 없다 — 아직 publish되지 않았을 수 있다."""


class ContentDefinitionSource(Protocol):
    """Authoring-only reads parsed by ``domain.content.resolvers``."""

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        """`(payload, digest)`. 없으면 `UnknownContentRevision`."""
        ...

    def pointer(self, kind: str, key: str, *, locale: str = DEFAULT_CONTENT_LOCALE) -> str:
        """해당 locale의 현재 서빙 revision. 없으면 `UnknownContentPointer`."""
        ...

    def list_pointers(
        self, kind: str, *, locale: str = DEFAULT_CONTENT_LOCALE
    ) -> tuple[tuple[str, str], ...]:
        """해당 locale의 `key` 오름차순 `(key, revision)` 목록. 비어 있으면 빈 튜플."""
        ...


__all__ = [
    "CONTENT_KINDS",
    "POINTER_KINDS",
    "ContentDefinitionSource",
    "ContentSourceError",
    "UnknownContentPointer",
    "UnknownContentRevision",
]
