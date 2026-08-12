"""`data/` 트리 로드와 교차 참조 검증 (설계 §5.2, §5.3, §6.2, §7.2 1~3단계).

publish가 DB를 만지기 **전에** 하는 전부가 여기 있다. 하나라도 실패하면 아무것도 쓰지 않는다.

인코딩 규칙(BOM 없음·LF 개행·NUL 없음)은 §5.2의 TEXT 왕복 보증이다 — Postgres TEXT는 NUL을
담지 못하고, BOM·CRLF는 바이트가 보존돼도 저작 정본과 digest가 갈라지는 경로를 만든다.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    KIND_POINTER_KEY_FIELDS,
    KIND_REVISION_FIELDS,
)
from relationship_quest_chat.domain.chapter.module_registry import (
    chapter_module,
    chapter_module_ids,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, parse_quest
from relationship_quest_chat.ports.content_registry import CONTENT_KINDS, POINTER_KINDS

_BOM = b"\xef\xbb\xbf"


class ContentLoadError(ValueError):
    """`data/` 트리의 인코딩·명명·교차 참조 위반."""


@dataclass(frozen=True, slots=True)
class LoadedDefinition:
    kind: str
    revision: str
    content_text: str
    content_hash: str
    payload: dict[str, Any]
    path: Path


@dataclass(frozen=True, slots=True)
class LoadedTree:
    definitions: tuple[LoadedDefinition, ...]
    pointers: tuple[tuple[str, str, str], ...]  # (kind, key, revision)


def load_data_tree(data_dir: Path) -> LoadedTree:
    definitions: list[LoadedDefinition] = []
    pointers: list[tuple[str, str, str]] = []
    for kind in CONTENT_KINDS:
        directory = data_dir / KIND_DIRECTORIES[kind]
        by_revision: dict[str, Path] = {}
        by_key: dict[str, Path] = {}
        # 없는 디렉토리는 0개 정의다 — Phase 2에는 `data/quests/`가 아직 없다.
        for path in sorted(directory.glob("*.json")):
            definition = _load_definition(kind, path)
            previous = by_revision.get(definition.revision)
            if previous is not None:
                raise ContentLoadError(
                    f"{kind} revision {definition.revision} is declared by two files: "
                    f"{previous.name}, {path.name}"
                )
            by_revision[definition.revision] = path
            definitions.append(definition)
            if kind not in POINTER_KINDS:
                continue
            key = definition.payload.get(KIND_POINTER_KEY_FIELDS[kind])
            if not isinstance(key, str) or not key.strip():
                raise ContentLoadError(
                    f"{kind} file is missing {KIND_POINTER_KEY_FIELDS[kind]}: {path.name}"
                )
            first = by_key.get(key)
            if first is not None:
                raise ContentLoadError(
                    f"{kind} key {key} is declared by two files: {first.name}, {path.name}"
                )
            by_key[key] = path
            pointers.append((kind, key, definition.revision))
    return LoadedTree(definitions=tuple(definitions), pointers=tuple(pointers))


def _load_definition(kind: str, path: Path) -> LoadedDefinition:
    raw = path.read_bytes()
    if raw.startswith(_BOM):
        raise ContentLoadError(f"content file must not start with a UTF-8 BOM: {path.name}")
    if b"\r" in raw:
        raise ContentLoadError(f"content file must use LF newlines: {path.name}")
    if b"\x00" in raw:
        raise ContentLoadError(f"content file must not contain NUL bytes: {path.name}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContentLoadError(f"content file must be UTF-8: {path.name}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ContentLoadError(f"content file is not valid JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise ContentLoadError(f"content file root must be an object: {path.name}")
    field = KIND_REVISION_FIELDS[kind]
    revision = payload.get(field)
    if not isinstance(revision, str) or not revision.strip():
        raise ContentLoadError(f"{kind} file is missing {field}: {path.name}")
    # chapter_asset만 파일명 일치 검증에서 제외한다(§5.3) — 현행 3개 파일의 stem과
    # chapterAssetId가 다르고, payload에 revision 키를 넣으면 exact-field 검사가 깨진다.
    if kind != "chapter_asset" and path.stem != revision:
        raise ContentLoadError(
            f"{kind} file name and revision differ: {path.name} != {revision}"
        )
    return LoadedDefinition(
        kind=kind,
        revision=revision,
        content_text=text,
        content_hash=hashlib.sha256(raw).hexdigest(),
        payload=payload,
        path=path,
    )


def validate_tree(tree: LoadedTree) -> None:
    """설계 §6.2의 정적 검증 전체. 실패하면 publish는 아무것도 쓰지 않는다."""

    definitions = {(d.kind, d.revision): d for d in tree.definitions}
    assets = _chapter_assets(tree)
    for definition in tree.definitions:
        if definition.kind != "quest":
            continue
        quest = parse_quest(definition.revision, definition.payload, definition.content_hash)
        _validate_quest(quest, definitions=definitions, assets=assets)


def _chapter_assets(tree: LoadedTree) -> dict[str, ChapterPromptAssets]:
    known = set(chapter_module_ids())
    assets: dict[str, ChapterPromptAssets] = {}
    for definition in tree.definitions:
        if definition.kind != "chapter_asset":
            continue
        parsed = parse_chapter_assets(
            definition.revision, definition.payload, definition.content_hash
        )
        if parsed.chapter_id not in known:
            raise ContentLoadError(
                f"chapter asset {definition.revision} targets an unknown chapterId: "
                f"{parsed.chapter_id}"
            )
        assets[parsed.chapter_id] = parsed
    return assets


def _validate_quest(
    quest: QuestSpec,
    *,
    definitions: dict[tuple[str, str], LoadedDefinition],
    assets: dict[str, ChapterPromptAssets],
) -> None:
    persona = _persona_v5(quest, definitions)
    known = set(chapter_module_ids())
    previous = None
    quest_chapter_ids = {binding.chapter_id for binding in quest.chapters}
    for binding in quest.chapters:
        if binding.chapter_id not in known:
            raise ContentLoadError(
                f"quest {quest.quest_revision} references an unknown chapterId: "
                f"{binding.chapter_id}"
            )
        # 계약은 **이 트리의 자산**으로 만든다 — 파일 기본 폴백을 타면 발행 대상이 아닌 내용으로
        # 검증하게 된다(§9.2의 주입 seam과 같은 이유).
        contract = chapter_module(binding.chapter_id).contract_factory(
            assets=assets.get(binding.chapter_id)
        )
        profile_definition = definitions.get(
            ("relationship_profile", binding.profile_revision)
        )
        if profile_definition is None:
            raise ContentLoadError(
                f"quest {quest.quest_revision} pins an unknown profileRevision: "
                f"{binding.profile_revision}"
            )
        profile = parse_relationship_profile(
            binding.profile_revision,
            profile_definition.payload,
            profile_definition.content_hash,
        )
        try:
            profile.validate_for(persona=persona, contract=contract)
        except ValueError as exc:
            raise ContentLoadError(
                f"quest {quest.quest_revision} chapter {binding.chapter_id}: {exc}"
            ) from exc
        if previous is not None:
            if previous.target_stage is not contract.entry_stage:
                raise ContentLoadError(
                    f"quest {quest.quest_revision} stage chain breaks before "
                    f"{binding.chapter_id}: {previous.target_stage} != {contract.entry_stage}"
                )
            if (
                previous.next_chapter_id is not None
                and previous.next_chapter_id != binding.chapter_id
            ):
                raise ContentLoadError(
                    f"quest {quest.quest_revision} contradicts contract next_chapter_id: "
                    f"{previous.next_chapter_id} != {binding.chapter_id}"
                )
        previous = contract
    assert previous is not None  # QuestSpec.__post_init__이 빈 배열을 막는다
    if previous.next_chapter_id in quest_chapter_ids:
        raise ContentLoadError(
            f"quest {quest.quest_revision} ends before its contract's next chapter: "
            f"{previous.next_chapter_id}"
        )


def _persona_v5(
    quest: QuestSpec, definitions: dict[tuple[str, str], LoadedDefinition]
) -> PersonaSpecV5:
    definition = definitions.get(("persona", quest.persona_revision))
    if definition is None:
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins an unknown personaRevision: "
            f"{quest.persona_revision}"
        )
    persona = parse_persona(quest.persona_revision, definition.payload, definition.content_hash)
    if not isinstance(persona, PersonaSpecV5):
        # 이 검사가 없으면 아래 `validate_for`가 AttributeError로 죽는다(§6.2-3).
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins a legacy persona: {quest.persona_revision}"
        )
    return persona


__all__ = [
    "ContentLoadError",
    "LoadedDefinition",
    "LoadedTree",
    "load_data_tree",
    "validate_tree",
]
