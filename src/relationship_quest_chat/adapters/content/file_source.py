"""`data/` 트리를 읽는 `ContentDefinitionSource` 구현 (설계 §8.2).

평가·테스트가 쓰는 쪽이다(D6). 서빙은 pg 구현을 쓴다(D1). 디렉토리 매핑은 현행 저작 구조를
그대로 따르고 파일을 고치지 않는다.

`chapter_asset`만 파일명 규약이 없다 — `first-meeting-cafe-v2.json`의 `chapterAssetId`는
`first-meeting-cafe-context-v2`다. payload에 `revision` 키를 새로 넣으면
`_CHAPTER_ASSET_FIELDS` exact-match가 기존 3개 파일을 전부 깨뜨리므로, 이 kind는
`chapterAssetId`를 revision으로 쓰고 파일명 일치 검증에서 제외한다(§5.3).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.ports.content_registry import (
    POINTER_KINDS,
    ContentSourceError,
    UnknownContentPointer,
    UnknownContentRevision,
)

KIND_DIRECTORIES: dict[str, str] = {
    "persona": "personas",
    "relationship_profile": "relationship_profiles",
    "quest": "quests",
    "chapter_asset": "chapters",
    "model_config": "models",
}

# kind별 revision 원천 필드 (§5.3). Task 10의 publish 로더가 같은 맵을 재사용한다.
KIND_REVISION_FIELDS: dict[str, str] = {
    "persona": "revision",
    "relationship_profile": "revision",
    "quest": "questRevision",
    "chapter_asset": "chapterAssetId",
    "model_config": "configVersion",
}

KIND_POINTER_KEY_FIELDS: dict[str, str] = {
    "quest": "characterId",
    "chapter_asset": "chapterId",
}


class FileContentSource:
    """`data_dir` 아래 5개 디렉토리를 스캔하는 파일 구현."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        directory = self._directory(kind)
        if kind == "chapter_asset":
            for path in sorted(directory.glob("*.json")):
                payload, digest = _load_json(path)
                if payload.get("chapterAssetId") == revision:
                    return payload, digest
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        path = directory / f"{revision}.json"
        if not path.is_file():
            raise UnknownContentRevision(f"no {kind} definition: {revision}")
        return _load_json(path)

    def pointer(self, kind: str, key: str) -> str:
        for pointer_key, revision in self.list_pointers(kind):
            if pointer_key == key:
                return revision
        raise UnknownContentPointer(f"no {kind} pointer: {key}")

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        key_field = self._pointer_field(kind)
        revision_field = KIND_REVISION_FIELDS[kind]
        pairs: dict[str, str] = {}
        for path in sorted(self._directory(kind).glob("*.json")):
            payload, _ = _load_json(path)
            key = payload.get(key_field)
            revision = payload.get(revision_field)
            if not isinstance(key, str) or not isinstance(revision, str):
                raise ContentSourceError(
                    f"{kind} definition is missing pointer fields: {path.name}"
                )
            if key in pairs:
                raise ContentSourceError(f"{kind} key {key} matches multiple definitions")
            pairs[key] = revision
        return tuple(sorted(pairs.items()))

    def _directory(self, kind: str) -> Path:
        try:
            name = KIND_DIRECTORIES[kind]
        except KeyError as exc:
            raise ContentSourceError(f"unknown content kind: {kind}") from exc
        # 없는 디렉토리의 glob은 예외 없이 빈 목록이다 — Phase 2에는 `data/quests/`가 없다.
        return self._data_dir / name

    @staticmethod
    def _pointer_field(kind: str) -> str:
        if kind not in KIND_DIRECTORIES:
            raise ContentSourceError(f"unknown content kind: {kind}")
        if kind not in POINTER_KINDS:
            raise ContentSourceError(f"content kind has no pointers: {kind}")
        return KIND_POINTER_KEY_FIELDS[kind]


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ContentSourceError(f"content definition root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


__all__ = [
    "KIND_DIRECTORIES",
    "KIND_POINTER_KEY_FIELDS",
    "KIND_REVISION_FIELDS",
    "FileContentSource",
]
