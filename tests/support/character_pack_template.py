from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.quest.models import QUEST_SCHEMA_VERSION_V4
from tests.support.paths import REPO_ROOT

ROOT = REPO_ROOT
DATA = ROOT / "data"
TEMPLATE_ROOT = ROOT / "docs" / "character-authoring" / "r5-templates"
_MARKERS = ("[교체 필수]", "replace_", "authoring-template")


@dataclass(frozen=True, slots=True)
class TemplateCharacterIds:
    character_id: str
    persona_revision: str
    quest_revision: str
    chapter_ids: tuple[str, str, str]
    profile_revisions: tuple[str, str, str]
    chapter_definition_revisions: tuple[str, str, str]
    chapter_asset_revisions: tuple[str, str, str]
    character_uid: UUID
    chapter_uids: tuple[UUID, UUID, UUID]


def materialize_character_pack_template(
    target: Path,
    *,
    ids: TemplateCharacterIds,
    include_slugs: bool = True,
) -> Path:
    data_root = target / "data"
    shutil.copytree(
        DATA,
        data_root,
        ignore=shutil.ignore_patterns("evaluation", "evaluators"),
    )

    rendered: list[tuple[Path, dict[str, Any]]] = []
    active_frame_revision, active_writer_register = _active_writer_contract()

    persona = _read_template("personas/authoring-template-r1.json")
    persona["personaId"] = ids.character_id
    persona["revision"] = ids.persona_revision
    rendered.append((data_root / "personas" / f"{ids.persona_revision}.json", persona))

    profile_templates = (
        "relationship-profiles/authoring-template-chapter-1-r1.json",
        "relationship-profiles/authoring-template-chapter-2-r1.json",
        "relationship-profiles/authoring-template-chapter-3-r1.json",
    )
    asset_templates = (
        "chapters/authoring-template-chapter-1-r1.json",
        "chapters/authoring-template-chapter-2-r1.json",
        "chapters/authoring-template-chapter-3-r1.json",
    )
    definition_templates = (
        "chapter-definitions/authoring-template-chapter-1-r1.json",
        "chapter-definitions/authoring-template-chapter-2-r1.json",
        "chapter-definitions/authoring-template-chapter-3-r1.json",
    )

    for index in range(3):
        profile = _read_template(profile_templates[index])
        profile["profileId"] = ids.profile_revisions[index]
        profile["revision"] = ids.profile_revisions[index]
        profile["personaId"] = ids.character_id
        profile["chapterId"] = ids.chapter_ids[index]
        rendered.append(
            (
                data_root
                / "relationship_profiles"
                / f"{ids.profile_revisions[index]}.json",
                profile,
            )
        )

        asset = _read_template(asset_templates[index])
        asset["chapterAssetId"] = ids.chapter_asset_revisions[index]
        asset["chapterId"] = ids.chapter_ids[index]
        rendered.append(
            (
                data_root / "chapters" / f"{ids.chapter_asset_revisions[index]}.json",
                asset,
            )
        )

        definition = _read_template(definition_templates[index])
        definition["chapterRevision"] = ids.chapter_definition_revisions[index]
        definition["chapterId"] = ids.chapter_ids[index]
        definition["scene"]["sceneKey"] = f"{ids.chapter_ids[index]}_SCENE"
        definition["scene"]["chapterAssetRevision"] = ids.chapter_asset_revisions[index]
        source_bundle_revision = definition["splitPromptBundleRevision"]
        bundle = json.loads(
            (DATA / "split_prompt_bundles" / f"{source_bundle_revision}.json").read_text(
                encoding="utf-8"
            )
        )
        fixture_bundle_revision = f"{ids.chapter_definition_revisions[index]}-bundle"
        bundle["splitPromptBundleRevision"] = fixture_bundle_revision
        bundle["frameRevision"] = active_frame_revision
        bundle["compilerOptions"]["writerRegister"] = active_writer_register
        definition["splitPromptBundleRevision"] = fixture_bundle_revision
        rendered.append(
            (
                data_root / "split_prompt_bundles" / f"{fixture_bundle_revision}.json",
                bundle,
            )
        )
        rendered.append(
            (
                data_root
                / "chapter_definitions"
                / f"{ids.chapter_definition_revisions[index]}.json",
                definition,
            )
        )

    quest = _read_template("quests/authoring-template-r1.json")
    quest["schemaVersion"] = QUEST_SCHEMA_VERSION_V4
    quest["questRevision"] = ids.quest_revision
    quest.pop("characterId")
    quest["characterUid"] = str(ids.character_uid)
    if include_slugs:
        quest["characterSlug"] = ids.character_id
    quest["personaRevision"] = ids.persona_revision
    for index, binding in enumerate(quest["chapters"]):
        binding.pop("chapterId")
        binding["chapterUid"] = str(ids.chapter_uids[index])
        if include_slugs:
            binding["chapterSlug"] = ids.chapter_ids[index]
        binding["chapterRevision"] = ids.chapter_definition_revisions[index]
        binding["profileRevision"] = ids.profile_revisions[index]
    rendered.append((data_root / "quests" / f"{ids.quest_revision}.json", quest))

    for path, payload in rendered:
        rendered_payload = _replace_known_markers(payload)
        _require_marker_free(rendered_payload, path)
        _write_json(path, rendered_payload)

    manifest_path = data_root / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pointers"].append(
        {
            "kind": "quest",
            "key": str(ids.character_uid),
            "state": "ACTIVE",
            "revision": ids.quest_revision,
        }
    )
    _write_json(manifest_path, manifest)
    return data_root


def _active_writer_contract() -> tuple[str, str]:
    manifest = json.loads(
        (DATA / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    quest_revision = next(
        pointer["revision"]
        for pointer in manifest["pointers"]
        if pointer["kind"] == "quest" and pointer["state"] == "ACTIVE"
    )
    quest = json.loads((DATA / "quests" / f"{quest_revision}.json").read_text(encoding="utf-8"))
    chapter_revision = quest["chapters"][0]["chapterRevision"]
    chapter = json.loads(
        (DATA / "chapter_definitions" / f"{chapter_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    bundle_revision = chapter["splitPromptBundleRevision"]
    bundle = json.loads(
        (DATA / "split_prompt_bundles" / f"{bundle_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    return bundle["frameRevision"], bundle["compilerOptions"]["writerRegister"]


def _read_template(relative_path: str) -> dict[str, Any]:
    payload = json.loads((TEMPLATE_ROOT / relative_path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"template root must be an object: {relative_path}")
    return payload


def _replace_known_markers(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _replace_known_markers(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_replace_known_markers(child) for child in value]
    if isinstance(value, str):
        return value.replace("[교체 필수]", "테스트 값").replace("replace_", "test_")
    return value


def _require_marker_free(value: Any, path: Path) -> None:
    encoded = json.dumps(value, ensure_ascii=False)
    remaining = [marker for marker in _MARKERS if marker in encoded]
    if remaining:
        raise ValueError(f"rendered template contains markers {remaining}: {path.name}")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


__all__ = ["TemplateCharacterIds", "materialize_character_pack_template"]
