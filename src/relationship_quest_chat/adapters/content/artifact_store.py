"""Read-only materialization of digest-pinned ``artifact://`` tar archives."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO

from relationship_quest_chat.ports.content_artifact import MaterializedArtifact

_DIGEST_CHUNK_SIZE = 1024 * 1024
_EXTRACTION_CHUNK_SIZE = 1024 * 1024
_MAX_RAW_ARCHIVE_SIZE = 256 * 1024 * 1024
_MAX_DECOMPRESSED_TAR_SIZE = 192 * 1024 * 1024
_MAX_ARCHIVE_MEMBERS = 10_000
_MAX_EXTRACTED_FILE_SIZE = 16 * 1024 * 1024
_MAX_TOTAL_EXTRACTED_SIZE = 128 * 1024 * 1024
_REGULAR_MEMBER_TYPES = frozenset({tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE})
_OPEN_SUPPORTS_DIR_FD = os.open in getattr(os, "supports_dir_fd", ())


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


class _BoundedTarReader:
    """Expose at most one bounded decompressed tar address space."""

    def __init__(self, stream: BinaryIO, *, max_bytes: int) -> None:
        self._stream = stream
        self._max_bytes = max_bytes

    def read(self, size: int = -1) -> bytes:
        position = self.tell()
        remaining = self._max_bytes - position
        if remaining < 0:
            raise _ArtifactArchiveInvalid()
        bounded_size = remaining + 1 if size < 0 or size > remaining + 1 else size
        data = self._stream.read(bounded_size)
        if len(data) > remaining:
            raise _ArtifactArchiveInvalid()
        return data

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence == os.SEEK_SET:
            target = offset
        elif whence == os.SEEK_CUR:
            target = self.tell() + offset
        else:
            raise _ArtifactArchiveInvalid()
        if target < 0 or target > self._max_bytes:
            raise _ArtifactArchiveInvalid()
        position = self._stream.seek(offset, whence)
        if position < 0 or position > self._max_bytes:
            raise _ArtifactArchiveInvalid()
        return position

    def tell(self) -> int:
        position = self._stream.tell()
        if position < 0 or position > self._max_bytes:
            raise _ArtifactArchiveInvalid()
        return position

    def close(self) -> None:
        self._stream.close()

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)


class _BoundedTarFile(tarfile.TarFile):
    """Install the decompressed-byte guard before TarFile parses its first member."""

    def __init__(
        self,
        name: str | os.PathLike[str] | None = None,
        mode: str = "r",
        fileobj: BinaryIO | None = None,
        **kwargs: object,
    ) -> None:
        if mode == "r":
            if fileobj is None:
                raise _ArtifactDependencyUnavailable()
            fileobj = _BoundedTarReader(
                fileobj,
                max_bytes=_MAX_DECOMPRESSED_TAR_SIZE,
            )
        super().__init__(name=name, mode=mode, fileobj=fileobj, **kwargs)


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
        parts = _reference_parts(reference)
        descriptor, archive_status = self._open_archive_descriptor(parts)
        if archive_status.st_size < 0 or archive_status.st_size > _MAX_RAW_ARCHIVE_SIZE:
            _close_descriptor(descriptor)
            raise _ArtifactArchiveInvalid()
        try:
            archive_stream = os.fdopen(descriptor, "rb")
        except BaseException:
            _close_descriptor(descriptor)
            raise
        with archive_stream, TemporaryDirectory(prefix="rqc-content-artifact-") as temporary:
            staging_root = Path(temporary).resolve()
            try:
                with TemporaryFile(
                    mode="w+b",
                    prefix=".digest-pinned-",
                    dir=staging_root,
                ) as pinned_archive:
                    current_sha256 = self._hash_archive(
                        archive_stream,
                        copy_to=pinned_archive,
                    )
                    archive_stream.close()
                    if current_sha256 != expected_sha256:
                        raise _ArtifactDigestMismatch(
                            expected_sha256=expected_sha256,
                            current_sha256=current_sha256,
                        )
                    pinned_archive.seek(0)
                    with _BoundedTarFile.open(
                        fileobj=pinned_archive,
                        mode="r:*",
                    ) as archive:
                        members = _scan_members(archive)
                        _extract_members(archive, members, staging_root)
            except (
                _ArtifactArchiveInvalid,
                _ArtifactDigestMismatch,
                _ArtifactDependencyUnavailable,
            ):
                raise
            except (tarfile.TarError, EOFError) as exc:
                raise _ArtifactArchiveInvalid() from exc
            except OSError as exc:
                raise _ArtifactDependencyUnavailable() from exc
            yield MaterializedArtifact(
                data_dir=(staging_root / "data").resolve(),
                artifact_sha256=current_sha256,
            )

    def _open_archive_descriptor(
        self,
        parts: tuple[str, ...],
    ) -> tuple[int, os.stat_result]:
        directory_flags, archive_flags = _secure_open_flags()
        try:
            root = self._root.resolve(strict=True)
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        parent_descriptors: list[int] = []
        archive_descriptor: int | None = None
        try:
            root_descriptor = os.open(root, directory_flags)
            parent_descriptors.append(root_descriptor)
            if not stat.S_ISDIR(os.fstat(root_descriptor).st_mode):
                raise _ArtifactDependencyUnavailable()

            for part in parts[:-1]:
                parent_descriptor = _open_below_directory(
                    part,
                    flags=directory_flags,
                    parent_descriptor=parent_descriptors[-1],
                )
                parent_descriptors.append(parent_descriptor)
                if not stat.S_ISDIR(os.fstat(parent_descriptor).st_mode):
                    raise _ArtifactReferenceInvalid()

            archive_descriptor = _open_below_directory(
                parts[-1],
                flags=archive_flags,
                parent_descriptor=parent_descriptors[-1],
            )
            archive_status = os.fstat(archive_descriptor)
            if not stat.S_ISREG(archive_status.st_mode):
                raise _ArtifactReferenceInvalid()
            if archive_status.st_nlink != 1:
                raise _ArtifactReferenceInvalid()
            result = archive_descriptor, archive_status
            archive_descriptor = None
            return result
        except (_ArtifactReferenceInvalid, _ArtifactDependencyUnavailable):
            raise
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        finally:
            if archive_descriptor is not None:
                _close_descriptor(archive_descriptor)
            for parent_descriptor in reversed(parent_descriptors):
                _close_descriptor(parent_descriptor)

    @staticmethod
    def _hash_archive(stream: BinaryIO, *, copy_to: BinaryIO | None = None) -> str:
        digest = hashlib.sha256()
        total_size = 0
        try:
            stream.seek(0)
            if copy_to is not None:
                copy_to.seek(0)
                copy_to.truncate(0)
            while chunk := stream.read(_DIGEST_CHUNK_SIZE):
                total_size += len(chunk)
                if total_size > _MAX_RAW_ARCHIVE_SIZE:
                    raise _ArtifactArchiveInvalid()
                digest.update(chunk)
                if copy_to is not None and copy_to.write(chunk) != len(chunk):
                    raise _ArtifactDependencyUnavailable()
            stream.seek(0)
            if copy_to is not None:
                copy_to.seek(0)
        except OSError as exc:
            raise _ArtifactDependencyUnavailable() from exc
        return digest.hexdigest()


def _reference_parts(reference: str) -> tuple[str, ...]:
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
    parts = tuple(key.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise _ArtifactReferenceInvalid()
    return parts


def _secure_open_flags() -> tuple[int, int]:
    try:
        directory_flag = os.O_DIRECTORY
        nofollow_flag = os.O_NOFOLLOW
        cloexec_flag = os.O_CLOEXEC
    except AttributeError as exc:
        raise _ArtifactDependencyUnavailable() from exc
    if not _OPEN_SUPPORTS_DIR_FD or not directory_flag or not nofollow_flag or not cloexec_flag:
        raise _ArtifactDependencyUnavailable()
    shared = os.O_RDONLY | nofollow_flag | cloexec_flag
    return shared | directory_flag, shared


def _open_below_directory(
    name: str,
    *,
    flags: int,
    parent_descriptor: int,
) -> int:
    try:
        return os.open(name, flags, dir_fd=parent_descriptor)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise _ArtifactReferenceInvalid() from exc
        raise _ArtifactDependencyUnavailable() from exc


def _close_descriptor(descriptor: int) -> None:
    try:
        os.close(descriptor)
    except OSError:
        pass


def _scan_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members: list[tarfile.TarInfo] = []
    paths: dict[PurePosixPath, bool] = {}
    total_size = 0
    while (member := archive.next()) is not None:
        if len(members) >= _MAX_ARCHIVE_MEMBERS:
            raise _ArtifactArchiveInvalid()
        if _is_sparse(member):
            raise _ArtifactArchiveInvalid()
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
        members.append(member)

    if not members:
        raise _ArtifactArchiveInvalid()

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
    return members


def _is_sparse(member: tarfile.TarInfo) -> bool:
    return (
        member.type == tarfile.GNUTYPE_SPARSE
        or member.issparse()
        or member.sparse is not None
        or any(key.startswith("GNU.sparse") for key in member.pax_headers)
    )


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
