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

from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    LOCALE_TOKEN_PATTERN,
)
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
    "chapter_definition": "chapter_definitions",
    "chapter_asset": "chapters",
    "activity": "activities",
    "split_prompt_bundle": "split_prompt_bundles",
    "model_config": "models",
    "prompt_frame": "prompt_frames",
}

# kind별 revision 원천 필드 (§5.3). Task 10의 publish 로더가 같은 맵을 재사용한다.
KIND_REVISION_FIELDS: dict[str, str] = {
    "persona": "revision",
    "relationship_profile": "revision",
    "quest": "questRevision",
    "chapter_definition": "chapterRevision",
    "chapter_asset": "chapterAssetId",
    "activity": "activityRevision",
    "split_prompt_bundle": "splitPromptBundleRevision",
    "model_config": "configVersion",
    "prompt_frame": "promptFrameRevision",
}

KIND_POINTER_KEY_FIELDS: dict[str, str] = {
    "quest": "characterUid",
    "chapter_asset": "chapterId",
}

# pointer manifest 파일명 → schemaVersion. v2가 먼저다 — 두 파일이 함께 있으면
# 어느 쪽이 정본인지 알 수 없으므로 읽는 쪽에서 거절한다.
POINTER_MANIFEST_SCHEMAS: dict[str, str] = {
    "content-pointers-v2.json": "content-pointer-manifest-v2",
    "content-pointers-v1.json": "content-pointer-manifest-v1",
}


def existing_pointer_manifests(data_dir: Path) -> tuple[Path, ...]:
    """트리에 실제로 있는 pointer manifest 경로. v2·v1 순서다."""

    return tuple(
        path
        for path in (data_dir / "pointers" / name for name in POINTER_MANIFEST_SCHEMAS)
        if path.is_file()
    )


class FileContentSource:
    """Scan the authored content directories below `data_dir`."""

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

    def pointer(self, kind: str, key: str, *, locale: str = DEFAULT_CONTENT_LOCALE) -> str:
        for pointer_key, revision in self.list_pointers(kind, locale=locale):
            if pointer_key == key:
                return revision
        raise UnknownContentPointer(f"no {kind} pointer: {key}")

    def list_pointers(
        self, kind: str, *, locale: str = DEFAULT_CONTENT_LOCALE
    ) -> tuple[tuple[str, str], ...]:
        # Validate the pointer capability even when the authored manifest is present.
        key_field = self._pointer_field(kind)
        manifests = existing_pointer_manifests(self._data_dir)
        if len(manifests) > 1:
            raise ContentSourceError(
                "data tree carries two pointer manifests: "
                + ", ".join(path.name for path in manifests)
            )
        if manifests:
            manifest = manifests[0]
            schema = POINTER_MANIFEST_SCHEMAS[manifest.name]
            payload, _ = _load_json(manifest)
            if payload.get("schemaVersion") != schema:
                raise ContentSourceError("unsupported pointer manifest schema")
            # v1은 locale 축이 없다 — 모든 항목이 기본 언어(ko)다(설계 §4.2-5).
            versioned = schema == "content-pointer-manifest-v2"
            result: list[tuple[str, str]] = []
            for item in payload.get("pointers", []):
                if not isinstance(item, dict):
                    raise ContentSourceError("pointer manifest entry must be an object")
                entry_locale = item.get("locale") if versioned else DEFAULT_CONTENT_LOCALE
                if versioned and (
                    not isinstance(entry_locale, str)
                    or LOCALE_TOKEN_PATTERN.match(entry_locale) is None
                ):
                    # 로더(`_load_pointer_manifest`)와 같은 판정이다 — 조용히 건너뛰면
                    # 같은 스키마를 읽는 두 경로가 갈라진다.
                    raise ContentSourceError(
                        f"pointer manifest entry has an invalid locale token: {entry_locale!r}"
                    )
                if entry_locale != locale:
                    continue
                if item.get("kind") == kind and item.get("state") == "ACTIVE":
                    key = item.get("key")
                    revision = item.get("revision")
                    if not isinstance(key, str) or not isinstance(revision, str):
                        raise ContentSourceError("active pointer requires key and revision")
                    result.append((key, revision))
            return tuple(sorted(result))
        if locale != DEFAULT_CONTENT_LOCALE:
            # manifest 없는 디렉터리 스캔은 기본 언어 트리다.
            return ()
        revision_field = KIND_REVISION_FIELDS[kind]
        pairs: dict[str, str] = {}
        for path in sorted(self._directory(kind).glob("*.json")):
            payload, _ = _load_json(path)
            key = payload.get(key_field)
            if kind == "quest" and payload.get("schemaVersion") != "character-quest-v4":
                key = payload.get("characterId")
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
