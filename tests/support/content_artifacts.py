from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.domain.quest.models import QUEST_SCHEMA_VERSION_V4
from tests.support.character_pack_template import (
    DATA,
)

REPOSITORY_CONTRACT_CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
REPOSITORY_CONTRACT_CHAPTER_UIDS = (
    UUID("21111111-1111-4111-8111-111111111111"),
    UUID("21111111-1111-4111-8111-222222222222"),
    UUID("21111111-1111-4111-8111-333333333333"),
)
REPOSITORY_CONTRACT_OTHER_CHARACTER_UID = UUID("31111111-1111-4111-8111-111111111111")
REPOSITORY_CONTRACT_OTHER_CHAPTER_UIDS = (
    UUID("41111111-1111-4111-8111-111111111111"),
    UUID("41111111-1111-4111-8111-222222222222"),
    UUID("41111111-1111-4111-8111-333333333333"),
)

_REPOSITORY_CONTRACT_QUESTS = (
    (
        "han-seoyun-quest-v6",
        "fixture-repository-contract-han-quest-v1",
        REPOSITORY_CONTRACT_CHARACTER_UID,
        REPOSITORY_CONTRACT_CHAPTER_UIDS,
    ),
    (
        "han-seoyun-quest-v6",
        "fixture-repository-contract-other-han-quest-v1",
        REPOSITORY_CONTRACT_OTHER_CHARACTER_UID,
        REPOSITORY_CONTRACT_OTHER_CHAPTER_UIDS,
    ),
)
_REPOSITORY_CONTRACT_FRAME_REVISION = "split-frame-r5-v12"


def materialize_repository_contract_content(root: Path) -> Path:
    """Publishable data tree for repository tests that open synthetic canonical UIDs.

    The synthetic quests bind those UIDs to immutable archived Han content. This
    keeps the repository suite's historical runtime snapshots while exercising the
    same UID pointer lookup and exact-revision rehydration as production.
    """

    data_dir = root / "data"
    shutil.copytree(DATA, data_dir)
    from tests.support.pointer_manifest import materialize_ko_v1

    materialize_ko_v1(data_dir)
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pointers"] = [
        pointer
        for pointer in manifest["pointers"]
        if pointer["kind"] != "quest" or pointer["state"] != "ACTIVE"
    ]

    for (
        source_revision,
        fixture_revision,
        character_uid,
        chapter_uids,
    ) in _REPOSITORY_CONTRACT_QUESTS:
        source_path = DATA / "quests" / f"{source_revision}.json"
        quest = json.loads(source_path.read_text(encoding="utf-8"))
        quest["schemaVersion"] = QUEST_SCHEMA_VERSION_V4
        quest["questRevision"] = fixture_revision
        quest["characterUid"] = str(character_uid)
        quest["characterSlug"] = quest.pop("characterId")
        for binding, chapter_uid in zip(quest["chapters"], chapter_uids, strict=True):
            source_chapter_revision = binding["chapterRevision"]
            source_chapter_path = DATA / "chapter_definitions" / f"{source_chapter_revision}.json"
            chapter = json.loads(source_chapter_path.read_text(encoding="utf-8"))
            source_bundle_revision = chapter["splitPromptBundleRevision"]
            source_bundle_path = DATA / "split_prompt_bundles" / f"{source_bundle_revision}.json"
            bundle = json.loads(source_bundle_path.read_text(encoding="utf-8"))

            fixture_bundle_revision = f"fixture-repository-contract-{source_bundle_revision}"
            bundle["splitPromptBundleRevision"] = fixture_bundle_revision
            bundle["frameRevision"] = _REPOSITORY_CONTRACT_FRAME_REVISION
            _write_json(
                data_dir / "split_prompt_bundles" / f"{fixture_bundle_revision}.json",
                bundle,
            )

            fixture_chapter_revision = f"fixture-repository-contract-{source_chapter_revision}"
            chapter["chapterRevision"] = fixture_chapter_revision
            chapter["splitPromptBundleRevision"] = fixture_bundle_revision
            _write_json(
                data_dir / "chapter_definitions" / f"{fixture_chapter_revision}.json",
                chapter,
            )

            binding["chapterUid"] = str(chapter_uid)
            binding["chapterSlug"] = binding.pop("chapterId")
            binding["chapterRevision"] = fixture_chapter_revision
        _write_json(data_dir / "quests" / f"{fixture_revision}.json", quest)
        manifest["pointers"].append(
            {
                "kind": "quest",
                "key": str(character_uid),
                "state": "ACTIVE",
                "revision": fixture_revision,
            }
        )

    _write_json(manifest_path, manifest)
    return data_dir


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


__all__ = [
    "REPOSITORY_CONTRACT_CHAPTER_UIDS",
    "REPOSITORY_CONTRACT_CHARACTER_UID",
    "REPOSITORY_CONTRACT_OTHER_CHAPTER_UIDS",
    "REPOSITORY_CONTRACT_OTHER_CHARACTER_UID",
    "materialize_repository_contract_content",
]
