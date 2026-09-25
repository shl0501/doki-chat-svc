"""Repository content revision bump helpers (스펙 §6).

leaf(새 번들 revision 또는 새 frame revision) 위의 chapter_definition·quest를 다음 revision으로
복사 재발급하고 pointer manifest를 옮긴다. 같은 quest는 여러 챕터가 바뀌어도 한 번만 재발급한다.
기본은 dry-run(계획만), `apply_bump`가 실제로 쓴다.

계획 단계(`plan_bump`)는 pointer manifest에서 시작해 ACTIVE quest → chapter_definition →
split_prompt_bundle로 이어지는 **활성 체인만** targeted로 읽는다 — `data/` 트리에 있는 무관한
과거 revision 파일이 불완전해도 계획을 막지 않는다.

`--frame` 경로는 번들의 세 역할(`dialogue`/`assessment`/`finalDialogue`) wire를 모두 바꾸므로,
"한 이름 = 한 wire" 규율에 따라 세 `promptVersion`을 각각 다음 revision으로 민다(assessment의
`[TURN_ASSESSOR: <old>]` 헤더도 같이 갱신). `--keep-prompt-versions`로 이 재발급을 끌 수 있지만,
frame 변경이 그 챕터 wire를 provably byte-identical하게 유지할 때만 써야 한다. `--bundle` 경로는
저작자가 이미 만든 번들을 그대로 연결하므로 이 재발급을 하지 않는다.

일반 `apply_bump`는 기존 트리를 strict validation한다. UID canonical migration은 dedicated legacy
parser로 v3 source identity를 읽는다. 둘 다 완성된 임시 staging tree를 strict validation한 뒤,
새 immutable revision을 원자적으로 배치하고 pointer manifest를 마지막 commit point로 교체한다.
manifest 교체 전 실패는 이전 release를 계속 보이게 하며 재시도할 수 있다.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from relationship_quest_chat.adapters.content.file_source import (
    KIND_DIRECTORIES,
    existing_pointer_manifests,
)
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    SUPPORTED_CONTENT_LOCALES,
)

_TRAILING = re.compile(r"^(?P<stem>.*-)(?P<tag>[a-z]*)(?P<number>\d+)$")


class ContentBumpError(ValueError):
    """The bump request cannot be planned or applied."""


@dataclass(frozen=True, slots=True)
class PlannedWrite:
    path: Path
    payload: dict[str, Any]
    kind: str
    revision: str
    reason: str


@dataclass(frozen=True, slots=True)
class BumpPlan:
    writes: tuple[PlannedWrite, ...]
    pointer_updates: tuple[tuple[str, str, str], ...]  # (kind, key, new_revision)
    pointer_rekeys: tuple[tuple[str, str, str, str], ...] = ()
    pointer_retirements: tuple[tuple[str, str], ...] = ()
    uid_canonical: bool = False
    locale: str = DEFAULT_CONTENT_LOCALE
    promote_manifest: bool = False


def next_revision(current: str) -> str:
    match = _TRAILING.match(current)
    if match is None:
        raise ContentBumpError(f"cannot derive the next revision from {current!r}")
    return f"{match['stem']}{match['tag']}{int(match['number']) + 1}"


def _read_manifest(data_dir: Path) -> dict[str, Any]:
    """v1/v2의 단일 manifest를 읽는다. 중복 파일은 실패시킨다."""

    manifests = existing_pointer_manifests(data_dir)
    if len(manifests) > 1:
        raise ContentBumpError(
            "data tree carries two pointer manifests: " + ", ".join(path.name for path in manifests)
        )
    if not manifests:
        raise ContentBumpError(f"pointer manifest not found: {data_dir / 'pointers'}")
    manifest_path = manifests[0]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContentBumpError(f"pointer manifest is not valid JSON: {manifest_path}") from exc
    schema = manifest.get("schemaVersion")
    if schema not in {"content-pointer-manifest-v1", "content-pointer-manifest-v2"}:
        raise ContentBumpError(f"bump cannot write {schema}: {manifest_path.name}")
    return manifest


def _active_quest_pointers(data_dir: Path, locale: str = DEFAULT_CONTENT_LOCALE) -> dict[str, str]:
    manifest = _read_manifest(data_dir)
    result: dict[str, str] = {}
    for item in manifest.get("pointers", []):
        if (
            item.get("kind") == "quest"
            and item.get("state") == "ACTIVE"
            and item.get("locale", DEFAULT_CONTENT_LOCALE) == locale
        ):
            key = item.get("key")
            revision = item.get("revision")
            if isinstance(key, str) and isinstance(revision, str):
                result[key] = revision
    return result


def _legacy_uid_migration_quest_pointers(data_dir: Path) -> dict[str, str]:
    """Parse the one historical v3/slug release accepted by UID migration only."""

    if _read_manifest(data_dir)["schemaVersion"] != "content-pointer-manifest-v1":
        raise ContentBumpError("UID canonical migration requires a v1 manifest")
    try:
        tree = load_data_tree(data_dir)
    except ContentLoadError as exc:
        raise ContentBumpError(f"legacy UID migration source cannot be loaded: {exc}") from exc
    if not tree.explicit_pointer_manifest:
        raise ContentBumpError("legacy UID migration source requires a pointer manifest")
    pointers = {
        key: revision
        for kind, key, locale, revision in tree.pointers
        if kind == "quest" and locale == DEFAULT_CONTENT_LOCALE
    }
    if not pointers:
        raise ContentBumpError("legacy UID migration source has no ACTIVE quest pointers")
    seen_character_uids: set[str] = set()
    seen_chapter_uids: set[str] = set()
    for slug, revision in pointers.items():
        payload = _read_definition(data_dir, "quest", revision)
        filename = f"{revision}.json"
        if payload.get("schemaVersion") != "character-quest-v3":
            raise ContentBumpError(f"{filename} is not a legacy character-quest-v3")
        if payload.get("questRevision") != revision:
            raise ContentBumpError(f"{filename} questRevision differs from its pointer")
        if payload.get("characterId") != slug:
            raise ContentBumpError(f"{filename} characterId differs from its slug pointer")
        character_uid = _canonical_uuid(payload.get("characterUid"), "characterUid", filename)
        if character_uid in seen_character_uids:
            raise ContentBumpError(f"legacy UID migration repeats characterUid {character_uid}")
        seen_character_uids.add(character_uid)
        chapters = payload.get("chapters")
        if not isinstance(chapters, list) or len(chapters) != 3:
            raise ContentBumpError(f"{filename} must contain exactly three chapter bindings")
        for index, binding in enumerate(chapters):
            if not isinstance(binding, dict):
                raise ContentBumpError(f"{filename} chapter binding {index} must be an object")
            chapter_id = binding.get("chapterId")
            if not isinstance(chapter_id, str) or not chapter_id:
                raise ContentBumpError(f"{filename} chapter binding {index} lacks chapterId")
            chapter_uid = _canonical_uuid(
                binding.get("chapterUid"), f"chapters[{index}].chapterUid", filename
            )
            if chapter_uid in seen_chapter_uids:
                raise ContentBumpError(f"legacy UID migration repeats chapterUid {chapter_uid}")
            seen_chapter_uids.add(chapter_uid)
            for field in ("chapterRevision", "profileRevision"):
                value = binding.get(field)
                if not isinstance(value, str) or not value:
                    raise ContentBumpError(f"{filename} chapter binding {index} lacks {field}")
    return pointers


def _canonical_uuid(value: object, field: str, filename: str) -> str:
    if not isinstance(value, str):
        raise ContentBumpError(f"{filename} {field} must be a canonical UUID")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ContentBumpError(f"{filename} {field} must be a canonical UUID") from exc
    if str(parsed) != value:
        raise ContentBumpError(f"{filename} {field} must be a canonical UUID")
    return value


def _read_definition(data_dir: Path, kind: str, revision: str) -> dict[str, Any]:
    path = data_dir / KIND_DIRECTORIES[kind] / f"{revision}.json"
    if not path.is_file():
        raise ContentBumpError(f"unknown {kind} revision: {revision}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContentBumpError(f"{kind} file is not valid JSON: {path.name}") from exc
    if not isinstance(payload, dict):
        raise ContentBumpError(f"{kind} file root must be an object: {path.name}")
    return payload


def _require(payload: dict[str, Any], key: str, filename: str) -> Any:
    try:
        return payload[key]
    except KeyError as exc:
        raise ContentBumpError(f"{filename} is missing required key {key!r}") from exc


_BUNDLE_ROLES = ("dialogue", "assessment", "finalDialogue", "replySuggestions")


def _bump_prompt_versions(bundle_payload: dict[str, Any]) -> tuple[tuple[str, str, str], ...]:
    """Mint a new `promptVersion` for each of the bundle's three roles in place.

    A frame revision change alters all three roles' wire, so "한 이름 = 한 wire" requires each
    `promptVersion` to move too. The assessor's `[TURN_ASSESSOR: <old version>]` header (its
    contract's first line only) is rewritten to match.
    """
    bumped: list[tuple[str, str, str]] = []
    for role in _BUNDLE_ROLES:
        role_payload = bundle_payload.get(role)
        if not isinstance(role_payload, dict) or "promptVersion" not in role_payload:
            continue
        old_version = role_payload["promptVersion"]
        new_version = next_revision(old_version)
        role_payload["promptVersion"] = new_version
        bumped.append((role, old_version, new_version))
        if role == "assessment":
            contract = role_payload.get("contract")
            if isinstance(contract, str):
                header = f"[TURN_ASSESSOR: {old_version}]"
                first_line, sep, rest = contract.partition("\n")
                if first_line == header:
                    role_payload["contract"] = f"[TURN_ASSESSOR: {new_version}]{sep}{rest}"
    return tuple(bumped)


def plan_bump(
    data_dir: Path,
    *,
    bundles: dict[str, str] | None = None,
    frame: str | None = None,
    openings: dict[str, dict[str, Any]] | None = None,
    names: dict[tuple[str, str], str] | None = None,
    settlement_versions: tuple[str, str] | None = None,
    drop_initial_state_axes: bool = False,
    keep_prompt_versions: bool = False,
    uid_canonical: bool = False,
    locale: str = DEFAULT_CONTENT_LOCALE,
    neutralize_speech_level: bool = False,
    personas: dict[str, str] | None = None,
    profiles: dict[str, str] | None = None,
    assets: dict[str, str] | None = None,
    meeting_contexts: dict[str, dict[str, str]] | None = None,
    backgrounds: dict[str, dict[str, str]] | None = None,
) -> BumpPlan:
    """`openings`: chapterId → 저작된 첫 마디 `{"text": ...}`.

    `personas`: quest `characterSlug` → 저작된 persona revision. quest를 재발급한다.
    `profiles`: chapterId → 저작된 relationship_profile revision. quest의 챕터 바인딩만 바꾼다.
    `assets`: chapterId → 저작된 chapter_asset revision. 정의(`scene.chapterAssetRevision`)와
    quest를 재발급한다. 세 leaf 모두 저작자가 이미 만든 revision을 그대로 연결한다.
    `meeting_contexts`: chapterId → 저작된 `scene.meetingContexts` 전체. 기존 키 집합을 그대로
    유지해야 하며 정의와 quest를 재발급한다.
    `backgrounds`: chapterId → {배경 키: 저작된 chapter_asset revision}. 자유 통화 정의의
    `scene.backgrounds`에 이미 있는 키만 바꾸며 정의와 quest를 재발급한다.

    `--bundle`처럼 chapter_definition 위의 체인(정의 → quest → manifest)을 재발급하는 leaf다.
    정의 파일은 손으로 만들지 않는다(`docs/agents/current-state.md` 함정 1) —
    첫 마디도 이 경로로만 들어간다.

    `settlement_versions`: (settlementRuleSetVersion, metricCatalogVersion). 공략도 게이트를
    저작한 활성 정의만 새 쌍으로 재발급한다. 게이트를 저작하지 않은 계약(아카이브 정의·자유
    통화)은 손대지 않으므로 그쪽 정산 결과와 digest는 바이트 동일하게 남는다.

    `drop_initial_state_axes`: `runtime.initialState`에서 옛 네 축을 비운 정의를 재발급한다.
    상태가 그 값을 더는 담지 않으므로 활성 정의가 그것을 싣고 있을 이유가 없다. 활성 퀘스트가
    묶은 CHAPTER 정의만 대상이다 — 아카이브 정의는 pointer가 가리키지 않으므로 손대지 않고,
    자유 통화는 `initialState`가 null이라 대상이 아니다.
    소리는 콘텐츠가 참조하지 않는다 — voice-svc 가 (voice_id, 문장) 으로 발행본을 찾는다. 그래서
    문장을 바꾸면 그 자리의 오프닝을 다시 합성·발행해야 저장본이 쓰인다(안 하면 매 통화 합성).
    """
    if locale not in SUPPORTED_CONTENT_LOCALES:
        raise ContentBumpError(f"unsupported content locale: {locale}")
    if uid_canonical and locale != DEFAULT_CONTENT_LOCALE:
        raise ContentBumpError("UID migration requires ko")
    if neutralize_speech_level:
        if (
            bundles
            or frame
            or openings
            or names
            or settlement_versions
            or uid_canonical
            or drop_initial_state_axes
            or keep_prompt_versions
            or personas
            or profiles
            or assets
            or meeting_contexts
            or backgrounds
        ):
            raise ContentBumpError(
                "speech neutralization cannot be combined with other bump actions"
            )
        return _plan_neutral_speech(data_dir, locale)
    bundles = dict(bundles or {})
    openings = dict(openings or {})
    names = dict(names or {})
    personas = dict(personas or {})
    profiles = dict(profiles or {})
    assets = dict(assets or {})
    meeting_contexts = dict(meeting_contexts or {})
    backgrounds = {chapter: dict(mapping) for chapter, mapping in (backgrounds or {}).items()}
    for mapping in backgrounds.values():
        for revision in mapping.values():
            _read_definition(data_dir, "chapter_asset", revision)
    for chapter_id, contexts in meeting_contexts.items():
        if (
            not isinstance(contexts, dict)
            or not contexts
            or not all(isinstance(k, str) and isinstance(v, str) and v for k, v in contexts.items())
        ):
            raise ContentBumpError(
                f"meeting contexts for {chapter_id} must be a non-empty object of strings"
            )
    if settlement_versions is not None:
        if len(settlement_versions) != 2 or not all(
            isinstance(value, str) and value for value in settlement_versions
        ):
            raise ContentBumpError(
                "settlement versions must be a non-empty "
                "(settlementRuleSetVersion, metricCatalogVersion) pair"
            )
    for chapter_id, opening in openings.items():
        if not isinstance(opening, dict) or set(opening) != {"text"}:
            raise ContentBumpError(f"opening for {chapter_id} must be an object with exactly text")

    # Fail fast on an unknown authored bundle/frame before touching anything else.
    for revision in bundles.values():
        _read_definition(data_dir, "split_prompt_bundle", revision)
    for revision in personas.values():
        _read_definition(data_dir, "persona", revision)
    for revision in profiles.values():
        _read_definition(data_dir, "relationship_profile", revision)
    for revision in assets.values():
        _read_definition(data_dir, "chapter_asset", revision)
    if frame is not None:
        _read_definition(data_dir, "prompt_frame", frame)

    quest_pointers = (
        _legacy_uid_migration_quest_pointers(data_dir)
        if uid_canonical
        else _active_quest_pointers(data_dir, locale)
    )
    if not quest_pointers:
        raise ContentBumpError(f"no active quest pointers for locale {locale}")
    planned_revisions: dict[str, set[str]] = {kind: set() for kind in KIND_DIRECTORIES}
    writes: list[PlannedWrite] = []
    quest_updates: dict[str, dict[str, Any]] = {}
    pointer_rekeys: list[tuple[str, str, str, str]] = []
    matched_chapter_ids: set[str] = set()
    matched_personas: set[str] = set()

    def name_for(kind: str, current: str) -> str:
        candidate = names.get((kind, current), next_revision(current))
        target_path = data_dir / KIND_DIRECTORIES[kind] / f"{candidate}.json"
        if target_path.exists() or candidate in planned_revisions[kind]:
            raise ContentBumpError(
                f"{kind} revision {candidate} already exists; pass --name to override"
            )
        return candidate

    for character_id, quest_revision in sorted(quest_pointers.items()):
        quest_payload = _read_definition(data_dir, "quest", quest_revision)
        if uid_canonical:
            character_uid = _require(quest_payload, "characterUid", f"{quest_revision}.json")
            new_quest = copy.deepcopy(quest_payload)
            new_quest["schemaVersion"] = "character-quest-v4"
            new_quest["characterSlug"] = new_quest.pop("characterId")
            for binding in _require(new_quest, "chapters", f"{quest_revision}.json"):
                binding["chapterSlug"] = binding.pop("chapterId").lower().replace("_", "-")
            new_quest_revision = name_for("quest", quest_revision)
            planned_revisions["quest"].add(new_quest_revision)
            new_quest["questRevision"] = new_quest_revision
            writes.append(
                PlannedWrite(
                    path=data_dir / KIND_DIRECTORIES["quest"] / f"{new_quest_revision}.json",
                    payload=new_quest,
                    kind="quest",
                    revision=new_quest_revision,
                    reason=f"UID canonical identity for {character_id}",
                )
            )
            pointer_rekeys.append(("quest", character_id, str(character_uid), new_quest_revision))
            continue
        new_quest: dict[str, Any] | None = None
        quest_filename = f"{quest_revision}.json"
        chapters = _require(quest_payload, "chapters", quest_filename)
        for binding_index, binding in enumerate(chapters):
            chapter_revision = binding.get("chapterRevision")
            if chapter_revision is None:
                continue
            chapter_payload = _read_definition(data_dir, "chapter_definition", chapter_revision)
            chapter_filename = f"{chapter_revision}.json"
            chapter_id = _require(chapter_payload, "chapterId", chapter_filename)
            current_bundle = _require(
                chapter_payload, "splitPromptBundleRevision", chapter_filename
            )
            bundle_payload = _read_definition(data_dir, "split_prompt_bundle", current_bundle)
            target_bundle = bundles.get(chapter_id)
            if target_bundle is not None:
                matched_chapter_ids.add(chapter_id)
            opening = openings.get(chapter_id)
            if opening is not None:
                matched_chapter_ids.add(chapter_id)
            new_versions = _settlement_versions_change(chapter_payload, settlement_versions)
            drop_axes = drop_initial_state_axes and _carries_initial_state_axes(chapter_payload)

            target_profile = profiles.get(chapter_id)
            if target_profile is not None:
                matched_chapter_ids.add(chapter_id)
                if binding.get("profileRevision") != target_profile:
                    if new_quest is None:
                        new_quest = copy.deepcopy(quest_payload)
                    _require(new_quest, "chapters", quest_filename)[binding_index][
                        "profileRevision"
                    ] = target_profile
            target_asset = assets.get(chapter_id)
            scene = chapter_payload.get("scene")
            if target_asset is not None:
                matched_chapter_ids.add(chapter_id)
                if not isinstance(scene, dict):
                    raise ContentBumpError(f"{chapter_filename} has no scene to relink an asset")
            asset_changes = (
                target_asset is not None
                and isinstance(scene, dict)
                and scene.get("chapterAssetRevision") != target_asset
            )
            target_contexts = meeting_contexts.get(chapter_id)
            contexts_change = False
            if target_contexts is not None:
                matched_chapter_ids.add(chapter_id)
                current_contexts = scene.get("meetingContexts") if isinstance(scene, dict) else None
                if not isinstance(current_contexts, dict) or set(current_contexts) != set(
                    target_contexts
                ):
                    raise ContentBumpError(
                        f"{chapter_filename}: meeting contexts must keep the keys "
                        f"{sorted(current_contexts or {})}"
                    )
                contexts_change = current_contexts != target_contexts
            target_backgrounds = backgrounds.get(chapter_id)
            new_backgrounds: dict[str, str] | None = None
            if target_backgrounds is not None:
                matched_chapter_ids.add(chapter_id)
                current_backgrounds = scene.get("backgrounds") if isinstance(scene, dict) else None
                if not isinstance(current_backgrounds, dict):
                    raise ContentBumpError(f"{chapter_filename} has no scene.backgrounds")
                unknown_keys = set(target_backgrounds) - set(current_backgrounds)
                if unknown_keys:
                    raise ContentBumpError(
                        f"{chapter_filename}: unknown background keys {sorted(unknown_keys)}"
                    )
                merged = {**current_backgrounds, **target_backgrounds}
                if merged != current_backgrounds:
                    new_backgrounds = merged

            if frame is not None and bundle_payload.get("frameRevision") != frame:
                if target_bundle is not None:
                    raise ContentBumpError(f"chapter {chapter_id}: --bundle and --frame both given")
                new_bundle = copy.deepcopy(bundle_payload)
                new_bundle["schemaVersion"] = (
                    "split-prompt-bundle-v3"
                    if bundle_payload.get("schemaVersion") == "split-prompt-bundle-v3"
                    else "split-prompt-bundle-v2"
                )
                new_bundle["frameRevision"] = frame
                reason = f"frame {frame} for {chapter_id}"
                if keep_prompt_versions:
                    reason += " (--keep-prompt-versions: promptVersion unchanged)"
                else:
                    bumped = _bump_prompt_versions(new_bundle)
                    if bumped:
                        summary = ", ".join(
                            f"{role}.promptVersion {old} -> {new}" for role, old, new in bumped
                        )
                        reason += f"; {summary}"
                target_bundle = name_for("split_prompt_bundle", current_bundle)
                new_bundle["splitPromptBundleRevision"] = target_bundle
                planned_revisions["split_prompt_bundle"].add(target_bundle)
                writes.append(
                    PlannedWrite(
                        path=data_dir
                        / KIND_DIRECTORIES["split_prompt_bundle"]
                        / f"{target_bundle}.json",
                        payload=_ordered_bundle(new_bundle),
                        kind="split_prompt_bundle",
                        revision=target_bundle,
                        reason=reason,
                    )
                )

            bundle_changes = target_bundle is not None and target_bundle != current_bundle
            if (
                not bundle_changes
                and opening is None
                and new_versions is None
                and not drop_axes
                and not asset_changes
                and not contexts_change
                and new_backgrounds is None
            ):
                continue

            new_chapter = copy.deepcopy(chapter_payload)
            new_chapter_revision = name_for("chapter_definition", chapter_revision)
            planned_revisions["chapter_definition"].add(new_chapter_revision)
            new_chapter["chapterRevision"] = new_chapter_revision
            reasons: list[str] = []
            if bundle_changes:
                new_chapter["splitPromptBundleRevision"] = target_bundle
                reasons.append(f"bundle {target_bundle}")
            if opening is not None:
                new_chapter["opening"] = {"text": opening["text"]}
                reasons.append("authored opening")
            if new_versions is not None:
                rule_set_version, metric_catalog_version = new_versions
                new_chapter["runtime"]["settlementRuleSetVersion"] = rule_set_version
                new_chapter["runtime"]["metricCatalogVersion"] = metric_catalog_version
                reasons.append(f"settlement versions {rule_set_version}/{metric_catalog_version}")
            if drop_axes:
                new_chapter["runtime"]["initialState"] = {}
                reasons.append("initialState axes dropped")
            if asset_changes:
                new_chapter["scene"]["chapterAssetRevision"] = target_asset
                reasons.append(f"asset {target_asset}")
            if contexts_change:
                new_chapter["scene"]["meetingContexts"] = dict(target_contexts)
                reasons.append("authored meeting contexts")
            if new_backgrounds is not None:
                new_chapter["scene"]["backgrounds"] = new_backgrounds
                reasons.append("authored backgrounds")
            writes.append(
                PlannedWrite(
                    path=data_dir
                    / KIND_DIRECTORIES["chapter_definition"]
                    / f"{new_chapter_revision}.json",
                    payload=new_chapter,
                    kind="chapter_definition",
                    revision=new_chapter_revision,
                    reason=f"{' + '.join(reasons)} for {chapter_id}",
                )
            )
            if new_quest is None:
                new_quest = copy.deepcopy(quest_payload)
            _require(new_quest, "chapters", quest_filename)[binding_index]["chapterRevision"] = (
                new_chapter_revision
            )

        character_slug = quest_payload.get("characterSlug")
        target_persona = personas.get(character_slug) if isinstance(character_slug, str) else None
        if target_persona is not None:
            matched_personas.add(character_slug)
            if quest_payload.get("personaRevision") != target_persona:
                if new_quest is None:
                    new_quest = copy.deepcopy(quest_payload)
                new_quest["personaRevision"] = target_persona

        if new_quest is not None:
            new_quest_revision = name_for("quest", quest_revision)
            planned_revisions["quest"].add(new_quest_revision)
            new_quest["questRevision"] = new_quest_revision
            quest_updates[character_id] = new_quest
            writes.append(
                PlannedWrite(
                    path=data_dir / KIND_DIRECTORIES["quest"] / f"{new_quest_revision}.json",
                    payload=new_quest,
                    kind="quest",
                    revision=new_quest_revision,
                    reason=f"chapter bindings for {character_id}",
                )
            )

    unknown_chapters = (
        set(bundles)
        | set(openings)
        | set(profiles)
        | set(assets)
        | set(meeting_contexts)
        | set(backgrounds)
    ) - matched_chapter_ids
    if unknown_chapters:
        raise ContentBumpError(
            f"chapters not bound by any active quest: {sorted(unknown_chapters)}"
        )
    unknown_personas = set(personas) - matched_personas
    if unknown_personas:
        raise ContentBumpError(f"characters without an active quest: {sorted(unknown_personas)}")

    pointer_updates = tuple(
        ("quest", character_id, payload["questRevision"])
        for character_id, payload in sorted(quest_updates.items())
    )
    pointer_retirements = ()
    if uid_canonical:
        manifest = json.loads(
            (data_dir / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
        )
        pointer_retirements = tuple(
            (item["kind"], item["key"])
            for item in manifest["pointers"]
            if item["kind"] == "chapter_asset" and item["state"] == "ACTIVE"
        )
    return BumpPlan(
        writes=tuple(writes),
        pointer_updates=pointer_updates,
        pointer_rekeys=tuple(pointer_rekeys),
        pointer_retirements=pointer_retirements,
        uid_canonical=uid_canonical,
        locale=locale,
    )


def _plan_neutral_speech(data_dir: Path, locale: str) -> BumpPlan:
    """기존 revision을 보존하며 선택한 언어의 말투 슬롯 체인을 재발급한다."""
    quest_pointers = _active_quest_pointers(data_dir, locale)
    if not quest_pointers:
        raise ContentBumpError(f"no active quest pointers for locale {locale}")
    writes: dict[tuple[str, str], PlannedWrite] = {}
    issued: dict[tuple[str, str], str] = {}
    updates: list[tuple[str, str, str]] = []

    def issue(kind: str, old: str, field: str, payload: dict[str, Any]) -> str:
        identity = (kind, old)
        if identity in issued:
            return issued[identity]
        revision = next_revision(old)
        while (data_dir / KIND_DIRECTORIES[kind] / f"{revision}.json").exists() or (
            kind,
            revision,
        ) in writes:
            revision = next_revision(revision)
        payload[field] = revision
        path = data_dir / KIND_DIRECTORIES[kind] / f"{revision}.json"
        writes[kind, revision] = PlannedWrite(path, payload, kind, revision, "neutral speech level")
        issued[identity] = revision
        return revision

    def neutral(value: Any) -> Any:
        if isinstance(value, str):
            return value.replace("POLITE_KOREAN", "POLITE").replace("CASUAL_KOREAN", "CASUAL")
        if isinstance(value, list):
            return [neutral(item) for item in value]
        if isinstance(value, dict):
            return {neutral(key): neutral(item) for key, item in value.items()}
        return value

    for key, revision in quest_pointers.items():
        quest = _read_definition(data_dir, "quest", revision)
        changed = False
        for binding in quest["chapters"]:
            profile_revision = binding["profileRevision"]
            profile = _read_definition(data_dir, "relationship_profile", profile_revision)
            definition_revision = binding["chapterRevision"]
            definition = _read_definition(data_dir, "chapter_definition", definition_revision)
            bundle_revision = definition["splitPromptBundleRevision"]
            bundle = _read_definition(data_dir, "split_prompt_bundle", bundle_revision)
            frame_revision = bundle["frameRevision"]
            frame = _read_definition(data_dir, "prompt_frame", frame_revision)
            next_frame = {k: (v if k == "assessment" else neutral(v)) for k, v in frame.items()}
            next_profile = {**profile, "speechLevel": neutral(profile["speechLevel"])}
            if next_profile == profile and next_frame == frame:
                continue
            changed = True
            if next_profile != profile:
                binding["profileRevision"] = issue(
                    "relationship_profile", profile_revision, "revision", next_profile
                )
            if next_frame != frame:
                bundle["frameRevision"] = issue(
                    "prompt_frame", frame_revision, "promptFrameRevision", next_frame
                )
                # assessor는 그대로 pin한다. writer 역할만 새 wire 이름을 가진다.
                for role in ("dialogue", "finalDialogue"):
                    if bundle.get(role) is not None:
                        bundle[role]["promptVersion"] = next_revision(bundle[role]["promptVersion"])
                definition["splitPromptBundleRevision"] = issue(
                    "split_prompt_bundle", bundle_revision, "splitPromptBundleRevision", bundle
                )
                binding["chapterRevision"] = issue(
                    "chapter_definition", definition_revision, "chapterRevision", definition
                )
        if changed:
            new_revision = issue("quest", revision, "questRevision", quest)
            updates.append(("quest", key, new_revision))
    return BumpPlan(tuple(writes.values()), tuple(updates), locale=locale)


def plan_localized_pack(data_dir: Path, pack: object, *, locale: str) -> BumpPlan:
    """저작된 locale 팩을 신규 immutable revision으로 배치하고 quest pointer를 연결한다.

    입력은 {definitions: [{kind, revision, payload}]}다. 일반 bump와 동일한 staged
    검증·덮어쓰기 금지·manifest 마지막 교체 경로를 사용한다.
    """
    if locale == DEFAULT_CONTENT_LOCALE or locale not in SUPPORTED_CONTENT_LOCALES:
        raise ContentBumpError("localized pack requires a supported non-ko locale")
    if not isinstance(pack, dict) or set(pack) != {"definitions"}:
        raise ContentBumpError("localized pack must contain exactly definitions")
    definitions = pack["definitions"]
    if not isinstance(definitions, list) or not definitions:
        raise ContentBumpError("localized pack definitions must be a non-empty list")
    allowed = {
        "quest",
        "chapter_definition",
        "persona",
        "relationship_profile",
        "split_prompt_bundle",
        "prompt_frame",
        "chapter_asset",
    }
    writes: list[PlannedWrite] = []
    updates: list[tuple[str, str, str]] = []
    identities: set[tuple[str, str]] = set()
    quest_keys: set[str] = set()
    for item in definitions:
        if not isinstance(item, dict) or set(item) != {"kind", "revision", "payload"}:
            raise ContentBumpError("pack definition must contain kind, revision, payload")
        kind, revision, payload = item["kind"], item["revision"], item["payload"]
        if not isinstance(kind, str) or kind not in allowed:
            raise ContentBumpError("unsupported localized asset kind")
        if not isinstance(revision, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_-]*", revision
        ):
            raise ContentBumpError("invalid localized revision name")
        if not isinstance(payload, dict) or payload.get("locale") != locale:
            raise ContentBumpError(f"localized payload must declare locale {locale}")
        if (kind, revision) in identities:
            raise ContentBumpError(f"duplicate localized asset: {kind}/{revision}")
        identities.add((kind, revision))
        path = data_dir / KIND_DIRECTORIES[kind] / f"{revision}.json"
        if path.exists():
            raise ContentBumpError(f"localized revision already exists: {revision}")
        writes.append(
            PlannedWrite(path, copy.deepcopy(payload), kind, revision, f"locale {locale} pack")
        )
        if kind == "quest":
            try:
                key = str(UUID(payload["characterUid"]))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise ContentBumpError("localized quest needs characterUid") from exc
            if key in quest_keys:
                raise ContentBumpError("localized pack repeats a character")
            quest_keys.add(key)
            updates.append((kind, key, revision))
    if not updates:
        raise ContentBumpError("localized pack must contain a quest")
    return BumpPlan(tuple(writes), tuple(updates), locale=locale, promote_manifest=True)


def _ordered_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the authored key order; `frameRevision` goes right after the revision line."""
    ordered: dict[str, Any] = {}
    for key, value in payload.items():
        ordered[key] = value
        if key == "splitPromptBundleRevision":
            ordered["frameRevision"] = payload["frameRevision"]
    return ordered


def _settlement_versions_change(
    chapter_payload: dict[str, Any], settlement_versions: tuple[str, str] | None
) -> tuple[str, str] | None:
    """공략도 게이트를 저작한 정의가 아직 옛 버전 쌍을 싣고 있을 때만 새 쌍을 돌려준다.

    게이트가 없는 계약은 None을 받아 재발급 대상에서 빠진다. 이미 새 쌍이면 None이라
    같은 bump를 두 번 돌려도 리비전이 더 늘지 않는다.
    """
    if settlement_versions is None:
        return None
    runtime = chapter_payload.get("runtime")
    if not isinstance(runtime, dict):
        return None
    gate = runtime.get("gate")
    if not isinstance(gate, dict) or gate.get("affinity") is None:
        return None
    rule_set_version, metric_catalog_version = settlement_versions
    if (
        runtime.get("settlementRuleSetVersion") == rule_set_version
        and runtime.get("metricCatalogVersion") == metric_catalog_version
    ):
        return None
    return rule_set_version, metric_catalog_version


def _carries_initial_state_axes(chapter_payload: dict[str, Any]) -> bool:
    """정의가 `runtime.initialState`에 아직 축을 싣고 있는가.

    자유 통화는 `initialState`가 null이라 False다. 이미 비운 정의도 False라 같은 bump를
    두 번 돌려도 리비전이 더 늘지 않는다.
    """
    runtime = chapter_payload.get("runtime")
    if not isinstance(runtime, dict):
        return False
    state = runtime.get("initialState")
    return isinstance(state, dict) and bool(state)


def apply_bump(plan: BumpPlan, data_dir: Path) -> None:
    if plan.uid_canonical:
        _legacy_uid_migration_quest_pointers(data_dir)
    else:
        try:
            validate_tree(load_data_tree(data_dir))
        except (ContentLoadError, ValueError) as exc:
            raise ContentBumpError(f"tree does not validate before bump: {exc}") from exc
    for write in plan.writes:
        if write.path.exists() and write.path.read_bytes() != _payload_bytes(write.payload):
            raise ContentBumpError(f"refusing to overwrite {write.path}")
    parent = data_dir.parent
    staged_root = Path(tempfile.mkdtemp(prefix=f".{data_dir.name}-staging-", dir=parent))
    shutil.rmtree(staged_root)
    shutil.copytree(data_dir, staged_root)
    try:
        _apply_plan_to_tree(plan, data_dir, staged_root)
        try:
            validate_tree(load_data_tree(staged_root))
        except (ContentLoadError, ValueError) as exc:
            label = "staged migrated tree" if plan.uid_canonical else "tree after bump"
            raise ContentBumpError(f"{label} does not validate: {exc}") from exc
        for write in plan.writes:
            if not write.path.exists():
                staged_path = staged_root / write.path.relative_to(data_dir)
                _atomic_replace_file(staged_path, write.path)
        old_manifest = existing_pointer_manifests(data_dir)[0]
        staged_manifest = existing_pointer_manifests(staged_root)[0]
        new_manifest = data_dir / "pointers" / staged_manifest.name
        _atomic_replace_file(staged_manifest, new_manifest)
        if old_manifest != new_manifest:
            old_manifest.unlink()

    finally:
        if staged_root.exists():
            shutil.rmtree(staged_root)


def _apply_plan_to_tree(plan: BumpPlan, source_root: Path, target_root: Path) -> None:
    for write in plan.writes:
        target_path = target_root / write.path.relative_to(source_root)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(_payload_bytes(write.payload))
    manifest = _read_manifest(target_root)
    manifest_path = existing_pointer_manifests(target_root)[0]
    if plan.promote_manifest and manifest["schemaVersion"] == "content-pointer-manifest-v1":
        manifest["schemaVersion"] = "content-pointer-manifest-v2"
        for entry in manifest["pointers"]:
            entry["locale"] = DEFAULT_CONTENT_LOCALE
        manifest_path.unlink()
        manifest_path = target_root / "pointers" / "content-pointers-v2.json"
    is_v2 = manifest["schemaVersion"] == "content-pointer-manifest-v2"
    if not is_v2 and plan.locale != DEFAULT_CONTENT_LOCALE:
        raise ContentBumpError("non-ko bump requires a v2 manifest")
    updates = {(kind, key): revision for kind, key, revision in plan.pointer_updates}
    rekeys = {
        (kind, old_key): (new_key, revision)
        for kind, old_key, new_key, revision in plan.pointer_rekeys
    }
    retirements = set(plan.pointer_retirements)
    additions: list[dict[str, Any]] = []
    matched_updates: set[tuple[str, str]] = set()
    for entry in manifest["pointers"]:
        if entry.get("locale", DEFAULT_CONTENT_LOCALE) != plan.locale:
            continue
        if (entry["kind"], entry["key"]) in retirements:
            entry["state"] = "RETIRED"
            entry["revision"] = None
            continue
        rekey = rekeys.get((entry["kind"], entry["key"]))
        if rekey is not None:
            new_key, revision = rekey
            entry["state"] = "RETIRED"
            entry["revision"] = None
            additions.append(
                {
                    "kind": entry["kind"],
                    "key": new_key,
                    "state": "ACTIVE",
                    "revision": revision,
                }
            )
            continue
        new_revision = updates.get((entry["kind"], entry["key"]))
        if new_revision is not None:
            entry["revision"] = new_revision
            entry["state"] = "ACTIVE"
            matched_updates.add((entry["kind"], entry["key"]))
    for (kind, key), revision in updates.items():
        if (kind, key) not in matched_updates:
            additions.append({"kind": kind, "key": key, "state": "ACTIVE", "revision": revision})
    if is_v2:
        for entry in additions:
            entry["locale"] = plan.locale
    existing_identities = {
        (entry["kind"], entry["key"])
        for entry in manifest["pointers"]
        if entry.get("locale", DEFAULT_CONTENT_LOCALE) == plan.locale
    }
    duplicate_additions = [
        (entry["kind"], entry["key"])
        for entry in additions
        if (entry["kind"], entry["key"]) in existing_identities
    ]
    if duplicate_additions:
        raise ContentBumpError(f"pointer keys already exist: {duplicate_additions}")
    manifest["pointers"].extend(additions)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _payload_bytes(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _atomic_replace_file(source: Path, target: Path) -> None:
    """Durably place one staged file without ever removing its destination first."""

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(source.read_bytes())
            if hasattr(os, "fchmod"):  # Windows 저작 환경에는 없다 — 모드 보존만 건너뛴다.
                os.fchmod(handle.fileno(), source.stat().st_mode & 0o777)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
        try:
            directory_fd = os.open(target.parent, os.O_RDONLY)
        except OSError:
            # 디렉터리 fd 를 열 수 없는 플랫폼(Windows)에서는 디렉터리 fsync 를 건너뛴다.
            return
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def describe(plan: BumpPlan, data_dir: Path) -> str:
    lines = [f"{w.kind:22} {w.revision:45} ← {w.reason}" for w in plan.writes]
    lines += [f"pointer {kind}/{key} → {revision}" for kind, key, revision in plan.pointer_updates]
    lines += [
        f"pointer {kind}/{old_key} → {new_key}/{revision}"
        for kind, old_key, new_key, revision in plan.pointer_rekeys
    ]
    lines += [f"retire pointer {kind}/{key}" for kind, key in plan.pointer_retirements]
    return "\n".join(lines) if lines else "nothing to bump"


__all__ = [
    "BumpPlan",
    "ContentBumpError",
    "PlannedWrite",
    "apply_bump",
    "describe",
    "next_revision",
    "plan_bump",
]
