"""Read-only materialization of digest-pinned ``artifact://`` tar archives."""

from __future__ import annotations

import hashlib
import os
import stat
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import BinaryIO

from relationship_quest_chat.ports.content_artifact import MaterializedArtifact

_DIGEST_CHUNK_SIZE = 1024 * 1024
_EXTRACTION_CHUNK_SIZE = 1024 * 1024
_MAX_ARCHIVE_MEMBERS = 10_000
_MAX_EXTRACTED_FILE_SIZE = 16 * 1024 * 1024
_MAX_TOTAL_EXTRACTED_SIZE = 128 * 1024 * 1024
_REGULAR_MEMBER_TYPES = frozenset({tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE})


class _ArtifactReferenceInvalid(ValueError):
    def __init__(self) -> None:
        super().__init__("artifact reference is invalid")


class _ArtifactArchiveInvalid(ValueError):
    def __init__(self) -> None:
        super().__init__("artifact archive is invalid")


class _ArtifactDigestMismatch(ValueError):
    def __init__(self, *, expected_sha256: str, current_sha256: str) -> None:
        self.expected_sha256 = expected_sha256
        self.current_sha256 = current_sha256
        super().__init__("artifact digest does not match")


class _ArtifactDependencyUnavailable(OSError):
    def __init__(self) -> None:
        super().__init__("artifact dependency is unavailable")


class FileContentArtifactStore:
    """Materialize archives located strictly below one configured filesystem root."""

    def __init__(self, root: Path) -> None:
        if not isinstance(root, Path):
            raise TypeError("artifact root must be a Path")
        self._root = root

    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Iterator[MaterializedArtifact]:
        archive_path = self._resolve_reference(reference)
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(archive_path, flags)
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        with os.fdopen(descriptor, "rb") as archive_stream:
            if not stat.S_ISREG(os.fstat(archive_stream.fileno()).st_mode):
                raise _ArtifactReferenceInvalid()
            current_sha256 = self._hash_archive(archive_stream)
            if current_sha256 != expected_sha256:
                raise _ArtifactDigestMismatch(
                    expected_sha256=expected_sha256,
                    current_sha256=current_sha256,
                )

            with TemporaryDirectory(prefix="rqc-content-artifact-") as temporary:
                staging_root = Path(temporary).resolve()
                try:
                    archive_stream.seek(0)
                    with tarfile.open(fileobj=archive_stream, mode="r:*") as archive:
                        members = archive.getmembers()
                        _validate_members(members)
                        _extract_members(archive, members, staging_root)
                except _ArtifactArchiveInvalid:
                    raise
                except (tarfile.TarError, EOFError) as exc:
                    raise _ArtifactArchiveInvalid() from exc
                except OSError as exc:
                    raise _ArtifactDependencyUnavailable() from exc
                yield MaterializedArtifact(
                    data_dir=(staging_root / "data").resolve(),
                    artifact_sha256=current_sha256,
                )

    def _resolve_reference(self, reference: str) -> Path:
        if not isinstance(reference, str) or not reference.startswith("artifact://"):
            raise _ArtifactReferenceInvalid()
        key = reference.removeprefix("artifact://")
        if (
            not key
            or key.startswith("/")
            or "\\" in key
            or "?" in key
            or "#" in key
            or "\x00" in key
            or ":" in key
        ):
            raise _ArtifactReferenceInvalid()
        parts = key.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise _ArtifactReferenceInvalid()

        try:
            root = self._root.resolve(strict=True)
            root_status = root.stat()
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        if not stat.S_ISDIR(root_status.st_mode):
            raise _ArtifactDependencyUnavailable()

        candidate = root
        try:
            for index, part in enumerate(parts):
                candidate = candidate / part
                status = candidate.lstat()
                if stat.S_ISLNK(status.st_mode):
                    raise _ArtifactReferenceInvalid()
                if index < len(parts) - 1 and not stat.S_ISDIR(status.st_mode):
                    raise _ArtifactReferenceInvalid()
            if not stat.S_ISREG(status.st_mode):
                raise _ArtifactReferenceInvalid()
        except _ArtifactReferenceInvalid:
            raise
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc

        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise _ArtifactReferenceInvalid() from exc
        return candidate

    @staticmethod
    def _hash_archive(stream: BinaryIO) -> str:
        digest = hashlib.sha256()
        try:
            stream.seek(0)
            while chunk := stream.read(_DIGEST_CHUNK_SIZE):
                digest.update(chunk)
            stream.seek(0)
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        return digest.hexdigest()


def _validate_members(members: list[tarfile.TarInfo]) -> None:
    if not members or len(members) > _MAX_ARCHIVE_MEMBERS:
        raise _ArtifactArchiveInvalid()

    paths: dict[PurePosixPath, bool] = {}
    total_size = 0
    for member in members:
        path = _safe_member_path(member)
        if path in paths:
            raise _ArtifactArchiveInvalid()
        if member.isdir():
            if member.size != 0:
                raise _ArtifactArchiveInvalid()
            is_file = False
        elif member.type in _REGULAR_MEMBER_TYPES:
            if member.size < 0 or member.size > _MAX_EXTRACTED_FILE_SIZE:
                raise _ArtifactArchiveInvalid()
            total_size += member.size
            if total_size > _MAX_TOTAL_EXTRACTED_SIZE:
                raise _ArtifactArchiveInvalid()
            is_file = True
        else:
            raise _ArtifactArchiveInvalid()
        paths[path] = is_file

    for path in paths:
        for ancestor in path.parents:
            if ancestor == PurePosixPath("."):
                continue
            if paths.get(ancestor) is True:
                raise _ArtifactArchiveInvalid()

    data_root = PurePosixPath("data")
    if data_root in paths and paths[data_root]:
        raise _ArtifactArchiveInvalid()
    if any(path.parts[0] != "data" for path in paths):
        raise _ArtifactArchiveInvalid()


def _safe_member_path(member: tarfile.TarInfo) -> PurePosixPath:
    name = member.name
    if not name or name.startswith("/") or "\\" in name or "\x00" in name or ":" in name:
        raise _ArtifactArchiveInvalid()
    parts = name.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise _ArtifactArchiveInvalid()
    path = PurePosixPath(*parts)
    if path.is_absolute() or path.parts[0] != "data" or str(path) != name:
        raise _ArtifactArchiveInvalid()
    return path


def _extract_members(
    archive: tarfile.TarFile,
    members: list[tarfile.TarInfo],
    staging_root: Path,
) -> None:
    for member in members:
        relative = _safe_member_path(member)
        destination = staging_root.joinpath(*relative.parts)
        if member.isdir():
            destination.mkdir(parents=True, exist_ok=True)
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = archive.extractfile(member)
        if source is None:
            raise _ArtifactArchiveInvalid()
        written = 0
        with source, destination.open("xb") as target:
            while chunk := source.read(_EXTRACTION_CHUNK_SIZE):
                written += len(chunk)
                if written > member.size:
                    raise _ArtifactArchiveInvalid()
                target.write(chunk)
        if written != member.size:
            raise _ArtifactArchiveInvalid()
        os.chmod(destination, 0o600)


__all__ = ["FileContentArtifactStore"]
