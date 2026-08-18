"""`relationship-quest-content bump` — 재발급 체인 자동화 (스펙 §6).

leaf(새 번들 revision 또는 새 frame revision) 위의 chapter_definition·quest를 다음 revision으로
복사 재발급하고 pointer manifest를 옮긴다. 같은 quest는 여러 챕터가 바뀌어도 한 번만 재발급한다.
기본은 dry-run(계획만), `apply_bump`가 실제로 쓴다.

계획 단계(`plan_bump`)는 pointer manifest에서 시작해 ACTIVE quest → chapter_definition →
split_prompt_bundle로 이어지는 **활성 체인만** targeted로 읽는다 — `data/` 트리에 있는 무관한
과거 revision 파일이 불완전해도 계획을 막지 않는다. 실제로 파일을 쓰기 전과 쓴 뒤에는
`apply_bump`가 트리 전체를 다시 로드·검증해 결과가 항상 발행 가능한 상태임을 보증한다.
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


def plan_bump(
    data_dir: Path,
    *,
    bundles: dict[str, str] | None = None,
    frame: str | None = None,
    names: dict[tuple[str, str], str] | None = None,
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
        new_quest: dict[str, Any] | None = None
        for binding in quest_payload["chapters"]:
            chapter_id = binding["chapterId"]
            chapter_revision = binding.get("chapterRevision")
            if chapter_revision is None:
                continue
            chapter_payload = _read_definition(data_dir, "chapter_definition", chapter_revision)
            current_bundle = chapter_payload["splitPromptBundleRevision"]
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
                        reason=f"frame {frame} for {chapter_id}",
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
            for new_binding in new_quest["chapters"]:
                if new_binding["chapterId"] == chapter_id:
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
    return BumpPlan(writes=tuple(writes), pointer_updates=pointer_updates)


def _ordered_bundle(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the authored key order; `frameRevision` goes right after the revision line."""
    ordered: dict[str, Any] = {}
    for key, value in payload.items():
        ordered[key] = value
        if key == "splitPromptBundleRevision":
            ordered["frameRevision"] = payload["frameRevision"]
    return ordered


def apply_bump(plan: BumpPlan, data_dir: Path) -> None:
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
    for entry in manifest["pointers"]:
        new_revision = updates.get((entry["kind"], entry["key"]))
        if new_revision is not None:
            entry["revision"] = new_revision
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
