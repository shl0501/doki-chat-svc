"""`relationship-quest-content bump` — 재발급 체인 자동화 (스펙 §6).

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

`apply_bump`는 쓰기 전에 **기존** 트리를 `load_data_tree` + `validate_tree`로 검증해
(`ContentBumpError`로 실패), 무효한 출발점 위에 계획을 얹지 않는다. 그 다음 계획된 파일을
쓰고 pointer manifest를 옮긴 뒤, 결과 트리를 다시 같은 방식으로 검증한다. 두 검증 중 하나라도
실패하면 예외만 던질 뿐 되돌리지 않는다 — 새로 쓴 파일의 복구는 `git checkout`/`git clean`으로
호출자가 한다.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import KIND_DIRECTORIES
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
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


def next_revision(current: str) -> str:
    match = _TRAILING.match(current)
    if match is None:
        raise ContentBumpError(f"cannot derive the next revision from {current!r}")
    return f"{match['stem']}{match['tag']}{int(match['number']) + 1}"


def _active_quest_pointers(data_dir: Path) -> dict[str, str]:
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    if not manifest_path.is_file():
        raise ContentBumpError(f"pointer manifest not found: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContentBumpError(f"pointer manifest is not valid JSON: {manifest_path}") from exc
    result: dict[str, str] = {}
    for item in manifest.get("pointers", []):
        if item.get("kind") == "quest" and item.get("state") == "ACTIVE":
            key = item.get("key")
            revision = item.get("revision")
            if isinstance(key, str) and isinstance(revision, str):
                result[key] = revision
    return result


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


_BUNDLE_ROLES = ("dialogue", "assessment", "finalDialogue")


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
    names: dict[tuple[str, str], str] | None = None,
    keep_prompt_versions: bool = False,
    uid_canonical: bool = False,
) -> BumpPlan:
    bundles = dict(bundles or {})
    names = dict(names or {})

    # Fail fast on an unknown authored bundle/frame before touching anything else.
    for revision in bundles.values():
        _read_definition(data_dir, "split_prompt_bundle", revision)
    if frame is not None:
        _read_definition(data_dir, "prompt_frame", frame)

    quest_pointers = _active_quest_pointers(data_dir)
    planned_revisions: dict[str, set[str]] = {kind: set() for kind in KIND_DIRECTORIES}
    writes: list[PlannedWrite] = []
    quest_updates: dict[str, dict[str, Any]] = {}
    pointer_rekeys: list[tuple[str, str, str, str]] = []
    matched_chapter_ids: set[str] = set()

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
            pointer_rekeys.append(
                ("quest", character_id, str(character_uid), new_quest_revision)
            )
            continue
        new_quest: dict[str, Any] | None = None
        quest_filename = f"{quest_revision}.json"
        chapters = _require(quest_payload, "chapters", quest_filename)
        for binding in chapters:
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

            if frame is not None and bundle_payload.get("frameRevision") != frame:
                if target_bundle is not None:
                    raise ContentBumpError(
                        f"chapter {chapter_id}: --bundle and --frame both given"
                    )
                new_bundle = copy.deepcopy(bundle_payload)
                new_bundle["schemaVersion"] = "split-prompt-bundle-v2"
                new_bundle["frameRevision"] = frame
                reason = f"frame {frame} for {chapter_id}"
                if keep_prompt_versions:
                    reason += " (--keep-prompt-versions: promptVersion unchanged)"
                else:
                    bumped = _bump_prompt_versions(new_bundle)
                    if bumped:
                        summary = ", ".join(
                            f"{role}.promptVersion {old} -> {new}"
                            for role, old, new in bumped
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

            if target_bundle is None or target_bundle == current_bundle:
                continue

            new_chapter = copy.deepcopy(chapter_payload)
            new_chapter_revision = name_for("chapter_definition", chapter_revision)
            planned_revisions["chapter_definition"].add(new_chapter_revision)
            new_chapter["chapterRevision"] = new_chapter_revision
            new_chapter["splitPromptBundleRevision"] = target_bundle
            writes.append(
                PlannedWrite(
                    path=data_dir
                    / KIND_DIRECTORIES["chapter_definition"]
                    / f"{new_chapter_revision}.json",
                    payload=new_chapter,
                    kind="chapter_definition",
                    revision=new_chapter_revision,
                    reason=f"bundle {target_bundle} for {chapter_id}",
                )
            )
            if new_quest is None:
                new_quest = copy.deepcopy(quest_payload)
            for new_binding in _require(new_quest, "chapters", quest_filename):
                if new_binding.get("chapterRevision") == chapter_revision:
                    new_binding["chapterRevision"] = new_chapter_revision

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

    unknown_chapters = set(bundles) - matched_chapter_ids
    if unknown_chapters:
        raise ContentBumpError(
            f"chapters not bound by any active quest: {sorted(unknown_chapters)}"
        )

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
    )


def _ordered_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the authored key order; `frameRevision` goes right after the revision line."""
    ordered: dict[str, Any] = {}
    for key, value in payload.items():
        ordered[key] = value
        if key == "splitPromptBundleRevision":
            ordered["frameRevision"] = payload["frameRevision"]
    return ordered


def apply_bump(plan: BumpPlan, data_dir: Path) -> None:
    try:
        validate_tree(
            load_data_tree(data_dir),
            allow_legacy_active_quests=plan.uid_canonical,
        )
    except ContentLoadError as exc:
        raise ContentBumpError(f"tree does not validate before bump: {exc}") from exc
    for write in plan.writes:
        if write.path.exists():
            raise ContentBumpError(f"refusing to overwrite {write.path}")
    for write in plan.writes:
        write.path.parent.mkdir(parents=True, exist_ok=True)
        write.path.write_text(
            json.dumps(write.payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    updates = {(kind, key): revision for kind, key, revision in plan.pointer_updates}
    rekeys = {
        (kind, old_key): (new_key, revision)
        for kind, old_key, new_key, revision in plan.pointer_rekeys
    }
    retirements = set(plan.pointer_retirements)
    additions: list[dict[str, Any]] = []
    for entry in manifest["pointers"]:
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
    existing_identities = {(entry["kind"], entry["key"]) for entry in manifest["pointers"]}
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
    try:
        validate_tree(load_data_tree(data_dir))
    except ContentLoadError as exc:
        raise ContentBumpError(f"tree does not validate after bump: {exc}") from exc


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
