"""`content_definitions`/`content_pointers`를 읽는 서빙용 구현 (설계 §8.2/§8.3).

**정의 행은 불변이라 `(kind, revision)` 단위로 프로세스 캐시한다** — 무효화가 필요 없다.
**pointer는 매 호출 조회한다** — 이것이 "publish 즉시 반영"의 근거다. 두 정책을 뒤집으면
한쪽이 무너진다: 정의를 매번 읽으면 rehydration 경로(`snapshot_from_rows`)마다 질의가 붙고,
pointer를 캐시하면 새로 publish된 캐릭터가 프로세스 수명 동안 보이지 않는다.

digest는 저장된 `content_hash`를 **그대로** 돌려준다. 저장 텍스트를 재직렬화해 다시 계산하면
Golden·Langfuse parity가 정상 데이터에서도 전량 깨진다(§5.2, §14-1).
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)
from relationship_quest_chat.ports.content_registry import (
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)


class PostgresContentSource:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine
        self._definitions: dict[tuple[str, str], tuple[dict[str, Any], str]] = {}

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        cached = self._definitions.get((kind, revision))
        if cached is not None:
            return cached
        statement = sa.select(
            content_definitions.c.content, content_definitions.c.content_hash
        ).where(
            content_definitions.c.kind == kind,
            content_definitions.c.revision == revision,
        )
        with self._engine.connect() as conn:
            row = conn.execute(statement).one_or_none()
        if row is None:
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        content, content_hash = row
        payload = json.loads(content)
        if not isinstance(payload, dict):
            raise ContentSourceError(f"{kind} definition root must be an object: {revision}")
        resolved = (payload, content_hash)
        self._definitions[(kind, revision)] = resolved
        return resolved

    def pointer(self, kind: str, key: str) -> str:
        revision, _ = self.pointer_with_release(kind, key)
        return revision

    def pointer_with_release(self, kind: str, key: str) -> tuple[str, str]:
        statement = sa.select(
            content_pointers.c.revision,
            content_pointers.c.updated_by_release_id,
        ).where(
            content_pointers.c.kind == kind,
            content_pointers.c["key"] == key,
            content_pointers.c.state == "ACTIVE",
        )
        with self._engine.connect() as conn:
            row = conn.execute(statement).one_or_none()
        if row is None:
            raise UnknownContentPointer(f"no {kind} pointer: {key}")
        return row.revision, row.updated_by_release_id

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        statement = (
            sa.select(content_pointers.c["key"], content_pointers.c.revision)
            .where(
                content_pointers.c.kind == kind,
                content_pointers.c.state == "ACTIVE",
            )
            .order_by(content_pointers.c["key"])
        )
        with self._engine.connect() as conn:
            return tuple((key, revision) for key, revision in conn.execute(statement))


__all__ = ["PostgresContentSource"]
