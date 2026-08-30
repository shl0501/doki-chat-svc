from __future__ import annotations

import hashlib
import io
import tarfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from tests.support.character_pack_template import (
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


__all__ = [
    "ArchiveMember",
    "CompleteCharacterArtifact",
    "TASK5_CHARACTER_IDS",
    "write_complete_character_artifact",
    "write_data_archive",
    "write_member_archive",
]
