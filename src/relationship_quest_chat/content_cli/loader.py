"""`data/` 트리 로드와 교차 참조 검증 (설계 §5.2, §5.3, §6.2, §7.2 1~3단계).

publish가 DB를 만지기 **전에** 하는 전부가 여기 있다. 하나라도 실패하면 아무것도 쓰지 않는다.

인코딩 규칙(BOM 없음·LF 개행·NUL 없음)은 §5.2의 TEXT 왕복 보증이다 — Postgres TEXT는 NUL을
담지 못하고, BOM·CRLF는 바이트가 보존돼도 저작 정본과 digest가 갈라지는 경로를 만든다.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    KIND_POINTER_KEY_FIELDS,
    KIND_REVISION_FIELDS,
    POINTER_MANIFEST_SCHEMAS,
    existing_pointer_manifests,
)
from relationship_quest_chat.domain.activity.models import (
    ActivityDefinition,
    parse_activity_definition,
)
from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinition,
    ChapterMode,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    LOCALE_TOKEN_PATTERN,
)
from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.bundles import (
    LEGACY_IMPLICIT_FRAME_REVISION,
    SplitPromptBundle,
    parse_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.frame import (
    PromptFrame,
    PromptFrameError,
    parse_prompt_frame,
)
from relationship_quest_chat.domain.prompting.modular_models import R5_PERSONA_TYPES, R5Persona
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION_V4,
    QuestSpec,
    parse_quest,
)
from relationship_quest_chat.ports.content_registry import (
    CONTENT_KINDS,
    POINTER_KINDS,
    UnknownContentPointer,
    UnknownContentRevision,
)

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
    pointers: tuple[tuple[str, str, str, str], ...]  # (kind, key, locale, revision)
    retired_pointers: tuple[tuple[str, str, str], ...] = ()  # (kind, key, locale)
    explicit_pointer_manifest: bool = False

    @property
    def locales(self) -> tuple[str, ...]:
        """ACTIVE pointer에 등장하는 locale 정렬 집합. v1 매니페스트는 언제나 ko 하나다.

        RETIRED pointer는 세지 않는다 — 이 값의 쓰임새는 "무엇을 컴파일·발행할 언어인가"고,
        내려간 pointer는 그 대상이 아니다. ACTIVE pointer가 없는 트리는 빈 튜플이 된다.
        """

        return tuple(sorted({locale for _, _, locale, _ in self.pointers}))


class LoadedTreeContentSource:
    """Resolver source pinned to one already-loaded and validated authoring snapshot."""

    def __init__(self, tree: LoadedTree) -> None:
        self._definitions = {
            (definition.kind, definition.revision): definition for definition in tree.definitions
        }
        self._pointers = tree.pointers

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        try:
            definition = self._definitions[kind, revision]
        except KeyError as exc:
            raise UnknownContentRevision(f"no {kind} definition: {revision}") from exc
        return deepcopy(definition.payload), definition.content_hash

    def pointer(self, kind: str, key: str, *, locale: str = DEFAULT_CONTENT_LOCALE) -> str:
        for pointer_kind, pointer_key, pointer_locale, revision in self._pointers:
            if pointer_kind == kind and pointer_key == key and pointer_locale == locale:
                return revision
        raise UnknownContentPointer(f"no {kind} pointer: {key}")

    def list_pointers(
        self, kind: str, *, locale: str = DEFAULT_CONTENT_LOCALE
    ) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (key, revision)
                for pointer_kind, key, pointer_locale, revision in self._pointers
                if pointer_kind == kind and pointer_locale == locale
            )
        )


def load_data_tree(data_dir: Path) -> LoadedTree:
    definitions: list[LoadedDefinition] = []
    pointers: list[tuple[str, str, str, str]] = []
    manifests = existing_pointer_manifests(data_dir)
    if len(manifests) > 1:
        raise ContentLoadError(
            "data tree carries two pointer manifests: "
            + ", ".join(path.name for path in manifests)
        )
    manifest = manifests[0] if manifests else None
    has_manifest = manifest is not None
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
            if kind not in POINTER_KINDS or has_manifest:
                continue
            key = definition.payload.get(KIND_POINTER_KEY_FIELDS[kind])
            if kind == "quest" and definition.payload.get("schemaVersion") != (
                "character-quest-v4"
            ):
                key = definition.payload.get("characterId")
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
            # 매니페스트 없는 디렉터리 스캔 트리는 기본 언어 트리다.
            pointers.append((kind, key, DEFAULT_CONTENT_LOCALE, definition.revision))
    if manifest is not None:
        pointers, retired = _load_pointer_manifest(manifest, definitions)
        return LoadedTree(
            definitions=tuple(definitions),
            pointers=tuple(pointers),
            retired_pointers=tuple(retired),
            explicit_pointer_manifest=True,
        )
    return LoadedTree(definitions=tuple(definitions), pointers=tuple(pointers))


def _load_pointer_manifest(
    path: Path, definitions: list[LoadedDefinition]
) -> tuple[list[tuple[str, str, str, str]], list[tuple[str, str, str]]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContentLoadError(f"pointer manifest is not valid UTF-8 JSON: {path}") from exc
    if not isinstance(payload, dict) or set(payload) != {"schemaVersion", "pointers"}:
        raise ContentLoadError("pointer manifest fields differ")
    if payload["schemaVersion"] != POINTER_MANIFEST_SCHEMAS[path.name]:
        raise ContentLoadError("unsupported pointer manifest schema")
    # v2만 항목에 locale을 싣는다. v1은 전부 기본 언어(ko)로 읽는 호환 경로다(설계 §4.2-5).
    versioned = payload["schemaVersion"] == "content-pointer-manifest-v2"
    entry_fields = {"kind", "key", "state", "revision"}
    if versioned:
        entry_fields = entry_fields | {"locale"}
    items = payload["pointers"]
    if not isinstance(items, list):
        raise ContentLoadError("pointer manifest pointers must be a list")
    known = {(definition.kind, definition.revision) for definition in definitions}
    seen: set[tuple[str, str, str]] = set()
    active: list[tuple[str, str, str, str]] = []
    retired: list[tuple[str, str, str]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict) or set(item) != entry_fields:
            raise ContentLoadError(f"pointer manifest entry {index} fields differ")
        kind = item["kind"]
        key = item["key"]
        state = item["state"]
        revision = item["revision"]
        locale = item["locale"] if versioned else DEFAULT_CONTENT_LOCALE
        if kind not in POINTER_KINDS or not isinstance(key, str) or not key.strip():
            raise ContentLoadError(f"invalid pointer manifest entry {index}")
        if not isinstance(locale, str) or LOCALE_TOKEN_PATTERN.match(locale) is None:
            raise ContentLoadError(
                f"pointer manifest entry {index} has an invalid locale token: {locale!r}"
            )
        identity = (kind, key, locale)
        if identity in seen:
            raise ContentLoadError(f"pointer manifest repeats {kind}/{key}/{locale}")
        seen.add(identity)
        if state == "ACTIVE" and isinstance(revision, str) and (kind, revision) in known:
            active.append((kind, key, locale, revision))
        elif state == "RETIRED" and revision is None:
            retired.append((kind, key, locale))
        else:
            raise ContentLoadError(f"invalid pointer target/state at entry {index}")
    return sorted(active), sorted(retired)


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
        raise ContentLoadError(f"{kind} file name and revision differ: {path.name} != {revision}")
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
    chapter_definitions = _chapter_definitions(tree)
    activities = _activities(tree)
    prompt_bundles = _prompt_bundles(tree)
    # 모든 frame이 파싱돼야 한다 — model_config와 같은 규율(현재 quest가 참조하지 않아도).
    prompt_frames = _prompt_frames(tree)
    # Every model config must parse even when no current quest references it.
    for definition in tree.definitions:
        if definition.kind == "model_config":
            parse_model_config(definition.revision, definition.payload, definition.content_hash)
    for definition in tree.definitions:
        if definition.kind != "quest":
            continue
        quest = parse_quest(definition.revision, definition.payload, definition.content_hash)
        _validate_quest(
            quest,
            definitions=definitions,
            assets=assets,
            chapter_definitions=chapter_definitions,
            activities=activities,
            prompt_bundles=prompt_bundles,
            prompt_frames=prompt_frames,
        )
    if tree.explicit_pointer_manifest:
        _validate_active_pointer_keys(tree)
        _validate_active_quest_packs(
            tree,
            definitions,
            chapter_definitions=chapter_definitions,
            prompt_bundles=prompt_bundles,
        )


def _validate_active_quest_packs(
    tree: LoadedTree,
    definitions: dict[tuple[str, str], LoadedDefinition],
    *,
    chapter_definitions: dict[str, ChapterDefinition],
    prompt_bundles: dict[str, SplitPromptBundle],
) -> None:
    """ACTIVE quest packs must be exactly three chapters with globally unique IDs.

    Only runs when an explicit pointer manifest is present so fixture trees without
    a manifest (legacy auto-pointer discovery) stay usable for unit tests.
    """

    active_quests = []
    for kind, key, _locale, revision in tree.pointers:
        if kind != "quest":
            continue
        definition = definitions[("quest", revision)]
        active_quests.append(
            (key, _locale, parse_quest(revision, definition.payload, definition.content_hash))
        )

    # 정체성 검사는 locale 안에서 본다 — 같은 캐릭터·챕터가 언어마다 하나씩 있는 것이
    # v2 매니페스트의 정상이고, 언어를 가로지르는 소유자 검사는 컴파일러가 한다.
    seen_characters: dict[tuple[str, UUID], str] = {}
    seen_chapters: dict[tuple[str, UUID], str] = {}
    active_frame_revisions: dict[str, set[str]] = {}
    for pointer_key, locale, quest in active_quests:
        if quest.schema_version != QUEST_SCHEMA_VERSION_V4:
            raise ContentLoadError("active quest must use character-quest-v4")
        if quest.character_uid is None:
            raise ContentLoadError(f"active quest {quest.quest_revision} is missing characterUid")
        if pointer_key != str(quest.character_uid):
            raise ContentLoadError("quest pointer key and characterUid differ")
        previous_character = seen_characters.get((locale, quest.character_uid))
        if previous_character is not None:
            raise ContentLoadError(
                f"duplicate characterUid {quest.character_uid} in {previous_character} and "
                f"{quest.quest_revision}"
            )
        seen_characters[locale, quest.character_uid] = quest.quest_revision
        # 활성 quest는 gate를 가진 메인 챕터 3개로 시작한다. 그 뒤에는 gate가 없는
        # FREE_CHAT 챕터(자유 통화)가 붙을 수 있다(설계 §2.10-8).
        gated = [
            binding
            for binding in quest.chapters
            if binding.chapter_revision is not None
            and chapter_definitions[binding.chapter_revision].gate is not None
        ]
        trailing = quest.chapters[len(gated) :]
        if len(gated) != 3 or any(
            binding.chapter_revision is None
            or chapter_definitions[binding.chapter_revision].gate is not None
            for binding in trailing
        ):
            raise ContentLoadError(
                f"active quest {quest.quest_revision} must bind exactly 3 gated chapters, "
                "optionally followed by FREE_CHAT chapters"
            )
        for binding in quest.chapters:
            if binding.chapter_uid is None:
                raise ContentLoadError(f"active quest {quest.quest_revision} is missing chapterUid")
            previous = seen_chapters.get((locale, binding.chapter_uid))
            if previous is not None:
                raise ContentLoadError(
                    f"duplicate chapterUid {binding.chapter_uid} in {previous} and "
                    f"{quest.quest_revision}"
                )
            seen_chapters[locale, binding.chapter_uid] = quest.quest_revision
            if binding.chapter_revision is None:
                continue
            chapter = chapter_definitions[binding.chapter_revision]
            bundle = prompt_bundles[chapter.split_prompt_bundle_revision]
            active_frame_revisions.setdefault(locale, set()).add(bundle.effective_frame_revision)

    # frame은 locale 자산이다 — 한 언어 안에서 하나면 된다(설계 §4.1).
    for locale, revisions in sorted(active_frame_revisions.items()):
        if len(revisions) > 1:
            raise ContentLoadError(
                f"active quest packs must use one prompt frame; locale={locale} "
                f"found={sorted(revisions)}"
            )


def _validate_active_pointer_keys(tree: LoadedTree) -> None:
    for kind, key, _locale, _revision in tree.pointers:
        if kind not in {"quest", "chapter_asset"}:
            continue
        try:
            parsed = UUID(key)
        except ValueError as exc:
            raise ContentLoadError(
                f"active {kind} pointer key must be a canonical UUID: {key}"
            ) from exc
        if key != str(parsed):
            raise ContentLoadError(
                f"active {kind} pointer key must be a canonical UUID: {key}"
            )


def _chapter_assets(tree: LoadedTree) -> dict[str, ChapterPromptAssets]:
    assets: dict[str, ChapterPromptAssets] = {}
    for definition in tree.definitions:
        if definition.kind != "chapter_asset":
            continue
        parsed = parse_chapter_assets(
            definition.revision, definition.payload, definition.content_hash
        )
        assets[definition.revision] = parsed
    return assets


def _chapter_definitions(tree: LoadedTree) -> dict[str, ChapterDefinition]:
    result: dict[str, ChapterDefinition] = {}
    for definition in tree.definitions:
        if definition.kind == "chapter_definition":
            result[definition.revision] = parse_chapter_definition(
                definition.revision, definition.payload, definition.content_hash
            )
    return result


def _activities(tree: LoadedTree) -> dict[str, ActivityDefinition]:
    result: dict[str, ActivityDefinition] = {}
    for definition in tree.definitions:
        if definition.kind == "activity":
            result[definition.revision] = parse_activity_definition(
                definition.revision, definition.payload, definition.content_hash
            )
    return result


def _prompt_bundles(tree: LoadedTree) -> dict[str, SplitPromptBundle]:
    result: dict[str, SplitPromptBundle] = {}
    for definition in tree.definitions:
        if definition.kind == "split_prompt_bundle":
            result[definition.revision] = parse_split_prompt_bundle(
                definition.revision, definition.payload, definition.content_hash
            )
    return result


def _prompt_frames(tree: LoadedTree) -> dict[str, PromptFrame]:
    result: dict[str, PromptFrame] = {}
    for definition in tree.definitions:
        if definition.kind == "prompt_frame":
            try:
                result[definition.revision] = parse_prompt_frame(
                    definition.revision, definition.payload, definition.content_hash
                )
            except PromptFrameError as exc:
                raise ContentLoadError(str(exc)) from exc
    return result


def _validate_quest(
    quest: QuestSpec,
    *,
    definitions: dict[tuple[str, str], LoadedDefinition],
    assets: dict[str, ChapterPromptAssets],
    chapter_definitions: dict[str, ChapterDefinition],
    activities: dict[str, ActivityDefinition],
    prompt_bundles: dict[str, SplitPromptBundle],
    prompt_frames: dict[str, PromptFrame],
) -> None:
    persona = _persona_v5(quest, definitions)
    previous = None
    for index, binding in enumerate(quest.chapters):
        profile_definition = definitions.get(("relationship_profile", binding.profile_revision))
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
        if binding.chapter_revision is None:
            # Archive-only binding (historical quest-v1): still publishable as an
            # immutable definition, but not serveable — no runtime contract, stage
            # chain, or profile.validate_for.
            continue

        chapter_definition = chapter_definitions.get(binding.chapter_revision)
        if chapter_definition is None:
            raise ContentLoadError(
                f"quest {quest.quest_revision} pins an unknown chapterRevision: "
                f"{binding.chapter_revision}"
            )
        chapter_assets = assets.get(chapter_definition.scene.chapter_asset_revision)
        if chapter_assets is None:
            raise ContentLoadError(
                f"chapter {binding.chapter_revision} pins an unknown "
                f"chapterAssetRevision: {chapter_definition.scene.chapter_asset_revision}"
            )
        if chapter_assets.chapter_key != chapter_definition.chapter_key:
            raise ContentLoadError(
                f"chapter {binding.chapter_revision} asset targets a different chapter key"
            )
        for key, background_revision in chapter_definition.scene.backgrounds:
            background = assets.get(background_revision)
            if background is None:
                raise ContentLoadError(
                    f"chapter {binding.chapter_revision} background {key} pins an unknown "
                    f"chapterAssetRevision: {background_revision}"
                )
            if background.chapter_key != chapter_definition.chapter_key:
                raise ContentLoadError(
                    f"chapter {binding.chapter_revision} background {key} targets a "
                    "different chapter key"
                )
        bundle = prompt_bundles.get(chapter_definition.split_prompt_bundle_revision)
        if bundle is None:
            raise ContentLoadError(
                f"chapter {binding.chapter_revision} pins an unknown "
                f"splitPromptBundleRevision: "
                f"{chapter_definition.split_prompt_bundle_revision}"
            )
        for role in (
            bundle.dialogue, bundle.assessment, bundle.final_dialogue, bundle.reply_suggestions
        ):
            if role is None:
                continue
            if ("model_config", role.model_config_revision) not in definitions:
                raise ContentLoadError(
                    f"prompt bundle {bundle.revision} pins an unknown "
                    f"modelConfigRevision: {role.model_config_revision}"
                )
        if bundle.frame_revision is not None and bundle.frame_revision not in prompt_frames:
            raise ContentLoadError(
                f"prompt bundle {bundle.revision} pins an unknown frameRevision: "
                f"{bundle.frame_revision}"
            )
        if bundle.reply_suggestions is not None and (
            prompt_frames[bundle.effective_frame_revision].reply_suggestions is None
        ):
            raise ContentLoadError(
                f"prompt bundle {bundle.revision} replySuggestions needs a frame block"
            )
        if (chapter_definition.mode is ChapterMode.FREE_CHAT) != (bundle.assessment is None):
            raise ContentLoadError(
                f"chapter {binding.chapter_revision} mode and bundle {bundle.revision} "
                "roles disagree"
            )
        if chapter_definition.mode is ChapterMode.FREE_CHAT and (
            bundle.dialogue.turn_block is None or bundle.dialogue.opening_block is None
        ):
            raise ContentLoadError(
                f"FREE_CHAT bundle {bundle.revision} needs dialogue.turnBlock and openingBlock"
            )
        if chapter_definition.mode is ChapterMode.CHAPTER and (
            bundle.dialogue.turn_block is not None or bundle.dialogue.opening_block is not None
        ):
            # 컴파일러는 두 필드를 mode가 아니라 유무로 분기한다(`split_writer`) —
            # CHAPTER 번들에 하나라도 실리면 frame 블록이 조용히 대체되므로 여기서 막는다.
            raise ContentLoadError(
                f"bundle {bundle.revision} turn block overrides are FREE_CHAT only"
            )
        if bundle.frame_revision is None and LEGACY_IMPLICIT_FRAME_REVISION not in prompt_frames:
            raise ContentLoadError(
                f"v1 prompt bundle {bundle.revision} needs the implicit frame "
                f"{LEGACY_IMPLICIT_FRAME_REVISION} in the tree"
            )
        terminal = chapter_definition.terminal
        gate = chapter_definition.gate
        activity_revisions = {
            revision
            for revision in (
                chapter_definition.scene.activity_revision,
                terminal.activity_revision if terminal is not None else None,
                gate.prerequisite_activity_revision if gate is not None else None,
            )
            if revision is not None
        }
        for revision in activity_revisions:
            activity = activities.get(revision)
            if activity is None:
                raise ContentLoadError(
                    f"chapter {binding.chapter_revision} pins an unknown "
                    f"activityRevision: {revision}"
                )
            # The current kernel enum seam accepts a validated activity id; this
            # conversion also rejects a definition whose revision and id disagree.
            if not revision.lower().startswith(activity.activity_id.lower() + "-"):
                raise ContentLoadError(
                    f"activity revision/id differ: {revision} != {activity.activity_id}"
                )
        # 뒤따르는 FREE_CHAT 챕터는 다음 챕터가 아니다 — 정산이 있는 챕터만 이어받는다.
        next_chapter_id = None
        if index + 1 < len(quest.chapters):
            next_revision = quest.chapters[index + 1].chapter_revision
            if next_revision is not None:
                next_definition = chapter_definitions[next_revision]
                if next_definition.turn_limit is not None:
                    next_chapter_id = next_definition.chapter_key
        contract = chapter_definition.to_contract(
            starting_relationship_canon=chapter_assets.relationship_canon,
            next_chapter_id=next_chapter_id,
        )
        try:
            profile.validate_for(persona=persona, contract=contract)
        except ValueError as exc:
            raise ContentLoadError(
                f"quest {quest.quest_revision} chapter {binding.chapter_uid}: {exc}"
            ) from exc
        if previous is not None and previous.target_stage is not contract.entry_stage:
            raise ContentLoadError(
                f"quest {quest.quest_revision} stage chain breaks before "
                f"{binding.chapter_uid}: {previous.target_stage} != {contract.entry_stage}"
            )
        previous = contract
    # Pure archive quests never produce a contract; serveable quests must.
    if previous is None and any(binding.chapter_revision is not None for binding in quest.chapters):
        raise ContentLoadError(
            f"quest {quest.quest_revision} has chapterRevision pins but no contract"
        )


def _persona_v5(
    quest: QuestSpec, definitions: dict[tuple[str, str], LoadedDefinition]
) -> R5Persona:
    definition = definitions.get(("persona", quest.persona_revision))
    if definition is None:
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins an unknown personaRevision: "
            f"{quest.persona_revision}"
        )
    persona = parse_persona(quest.persona_revision, definition.payload, definition.content_hash)
    if not isinstance(persona, R5_PERSONA_TYPES):
        # 이 검사가 없으면 아래 `validate_for`가 AttributeError로 죽는다(§6.2-3).
        raise ContentLoadError(
            f"quest {quest.quest_revision} pins a legacy persona: {quest.persona_revision}"
        )
    return persona


__all__ = [
    "ContentLoadError",
    "LoadedDefinition",
    "LoadedTree",
    "LoadedTreeContentSource",
    "load_data_tree",
    "validate_tree",
]
