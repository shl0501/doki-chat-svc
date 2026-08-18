"""콘텐츠 정의 조회 포트 (설계 §8.2).

`data/` 파일 트리와 `content_definitions` 두 저장소가 **같은 의미를 갖게 하는 유일한 경계**다.
평가·테스트는 파일 구현을, 서빙은 pg 구현을 쓴다(D6/D1). 두 구현이 같은 revision에 같은 스펙을
돌려주는지는 `tests/test_content_registry_contract.py`가 고정한다.

`raw()`의 두 번째 반환값은 **파일 raw bytes의 sha256**이다. pg 구현은 publish 시점에 저장해 둔
`content_hash`를 그대로 돌려준다 — 저장된 텍스트를 재직렬화해 다시 계산하면 Langfuse
managed prompt 왕복 검증이 정상 데이터에서도 전량 깨진다(§5.2, §14-1).
"""
from __future__ import annotations

from typing import Any, Protocol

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
    """저장소 중립 조회 3종. 파싱·검증은 이 위의 resolver가 한다."""

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        """`(payload, digest)`. 없으면 `UnknownContentRevision`."""
        ...

    def pointer(self, kind: str, key: str) -> str:
        """현재 서빙 revision. 없으면 `UnknownContentPointer`."""
        ...

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        """`key` 오름차순 `(key, revision)` 목록. 비어 있으면 빈 튜플."""
        ...


__all__ = [
    "CONTENT_KINDS",
    "POINTER_KINDS",
    "ContentDefinitionSource",
    "ContentSourceError",
    "UnknownContentPointer",
    "UnknownContentRevision",
]
