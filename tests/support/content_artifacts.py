from __future__ import annotations

import hashlib
import io
import json
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.domain.quest.models import QUEST_SCHEMA_VERSION_V4
from tests.support.character_pack_template import (
    DATA,
    TemplateCharacterIds,
    materialize_character_pack_template,
)


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    name: str
    data: bytes = b""
    type: bytes = tarfile.REGTYPE
    linkname: str = ""
    pax_headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class CompleteCharacterArtifact:
    archive_path: Path
    artifact_sha256: str
    data_dir: Path
    ids: TemplateCharacterIds


TASK5_CHARACTER_IDS = TemplateCharacterIds(
    character_id="task5-character",
    persona_revision="task5-character-persona-r1",
    quest_revision="task5-character-quest-r1",
    chapter_ids=(
        "TASK5_FIRST_MEETING",
        "TASK5_FIRST_DATE",
        "TASK5_SOME_DATE",
    ),
    profile_revisions=(
        "task5-first-meeting-profile-r1",
        "task5-first-date-profile-r1",
        "task5-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "task5-first-meeting-chapter-r1",
        "task5-first-date-chapter-r1",
        "task5-some-date-chapter-r1",
    ),
    chapter_asset_revisions=(
        "task5-first-meeting-asset-r1",
        "task5-first-date-asset-r1",
        "task5-some-date-asset-r1",
    ),
    character_uid=UUID("10000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("10000000-0000-4000-8000-000000000101"),
        UUID("10000000-0000-4000-8000-000000000102"),
        UUID("10000000-0000-4000-8000-000000000103"),
    ),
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


def write_data_archive(
    path: Path,
    data_dir: Path,
    *,
    mode: str = "w",
) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, mode=mode) as archive:
        archive.add(data_dir, arcname="data", recursive=True)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_member_archive(
    path: Path,
    members: tuple[ArchiveMember, ...],
    *,
    mode: str = "w",
    archive_format: int | None = None,
    global_pax_headers: tuple[tuple[str, str], ...] = (),
) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    selected_format = (
        archive_format
        if archive_format is not None
        else (
            tarfile.PAX_FORMAT
            if global_pax_headers or any(member.pax_headers for member in members)
            else tarfile.DEFAULT_FORMAT
        )
    )
    with tarfile.open(
        path,
        mode=mode,
        format=selected_format,
        pax_headers=dict(global_pax_headers),
    ) as archive:
        for member in members:
            info = tarfile.TarInfo(member.name)
            info.type = member.type
            info.linkname = member.linkname
            info.pax_headers = dict(member.pax_headers)
            if member.type in {tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE}:
                info.size = len(member.data)
                archive.addfile(info, io.BytesIO(member.data))
            else:
                archive.addfile(info)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_complete_character_artifact(root: Path) -> CompleteCharacterArtifact:
    data_dir = materialize_character_pack_template(
        root / "authored",
        ids=TASK5_CHARACTER_IDS,
    )
    archive_path = root / "artifacts" / "complete.tar"
    digest = write_data_archive(archive_path, data_dir)
    return CompleteCharacterArtifact(
        archive_path=archive_path,
        artifact_sha256=digest,
        data_dir=data_dir,
        ids=TASK5_CHARACTER_IDS,
    )


def materialize_repository_contract_content(root: Path) -> Path:
    """Publishable data tree for repository tests that open synthetic canonical UIDs.

    The synthetic quests bind those UIDs to immutable archived Han content. This
    keeps the repository suite's historical runtime snapshots while exercising the
    same UID pointer lookup and exact-revision rehydration as production.
    """

    data_dir = root / "data"
    shutil.copytree(DATA, data_dir)
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["pointers"] = [
        pointer
        for pointer in manifest["pointers"]
        if pointer["kind"] != "quest" or pointer["state"] != "ACTIVE"
    ]

    for source_revision, fixture_revision, character_uid, chapter_uids in (
        _REPOSITORY_CONTRACT_QUESTS
    ):
        source_path = DATA / "quests" / f"{source_revision}.json"
        quest = json.loads(source_path.read_text(encoding="utf-8"))
        quest["schemaVersion"] = QUEST_SCHEMA_VERSION_V4
        quest["questRevision"] = fixture_revision
        quest["characterUid"] = str(character_uid)
        quest["characterSlug"] = quest.pop("characterId")
        for binding, chapter_uid in zip(quest["chapters"], chapter_uids, strict=True):
            source_chapter_revision = binding["chapterRevision"]
            source_chapter_path = (
                DATA / "chapter_definitions" / f"{source_chapter_revision}.json"
            )
            chapter = json.loads(source_chapter_path.read_text(encoding="utf-8"))
            source_bundle_revision = chapter["splitPromptBundleRevision"]
            source_bundle_path = (
                DATA / "split_prompt_bundles" / f"{source_bundle_revision}.json"
            )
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
    "ArchiveMember",
    "CompleteCharacterArtifact",
    "TASK5_CHARACTER_IDS",
    "materialize_repository_contract_content",
    "write_complete_character_artifact",
    "write_data_archive",
    "write_member_archive",
]
