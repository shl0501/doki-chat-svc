from __future__ import annotations

import os
import tarfile
from pathlib import Path

import pytest

import relationship_quest_chat.adapters.content.artifact_store as artifact_store_module
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from tests.support.content_artifacts import (
    ArchiveMember,
    write_data_archive,
    write_member_archive,
)


@pytest.mark.parametrize(
    ("name", "mode"),
    (("pack.tar", "w"), ("pack.tar.gz", "w:gz")),
)
def test_materializes_a_digest_pinned_data_tree_and_cleans_up(
    tmp_path: Path,
    name: str,
    mode: str,
) -> None:
    root = tmp_path / "artifacts"
    authored = tmp_path / "authored" / "data"
    authored.mkdir(parents=True)
    (authored / "proof.json").write_text('{"proof": true}\n', encoding="utf-8")
    digest = write_data_archive(root / name, authored, mode=mode)
    store = FileContentArtifactStore(root)

    with store.materialize(f"artifact://{name}", expected_sha256=digest) as artifact:
        staging = artifact.data_dir.parent
        assert artifact.data_dir.is_absolute()
        assert artifact.data_dir.name == "data"
        assert artifact.artifact_sha256 == digest
        assert (artifact.data_dir / "proof.json").read_text(encoding="utf-8") == (
            '{"proof": true}\n'
        )

    assert not staging.exists()


def test_wrong_raw_archive_digest_is_rejected_before_materialization(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "pack.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )
    assert digest != "0" * 64

    with pytest.raises(ValueError, match="artifact digest"):
        with FileContentArtifactStore(root).materialize(
            "artifact://pack.tar",
            expected_sha256="0" * 64,
        ):
            raise AssertionError("digest mismatch must fail before yielding")


def test_extracts_from_the_same_open_file_that_was_hashed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    archive_path = root / "pack.tar"
    replacement_path = root / "replacement.tar"
    digest = write_member_archive(
        archive_path,
        (ArchiveMember("data/proof.txt", b"digest-pinned"),),
    )
    write_member_archive(
        replacement_path,
        (ArchiveMember("data/proof.txt", b"replaced-after-hash"),),
    )
    original_hash = FileContentArtifactStore._hash_archive

    def hash_then_replace(source: object, **kwargs: object) -> str:
        actual = original_hash(source, **kwargs)  # type: ignore[arg-type]
        os.replace(replacement_path, archive_path)
        return actual

    monkeypatch.setattr(
        FileContentArtifactStore,
        "_hash_archive",
        staticmethod(hash_then_replace),
    )

    with FileContentArtifactStore(root).materialize(
        "artifact://pack.tar",
        expected_sha256=digest,
    ) as artifact:
        assert (artifact.data_dir / "proof.txt").read_bytes() == b"digest-pinned"


def test_extracts_from_a_private_copy_when_the_open_inode_is_rewritten_after_hash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    archive_path = root / "pack.tar"
    replacement_path = root / "replacement.tar"
    digest = write_member_archive(
        archive_path,
        (ArchiveMember("data/proof.txt", b"digest-pinned"),),
    )
    write_member_archive(
        replacement_path,
        (ArchiveMember("data/proof.txt", b"rewritten-same-inode"),),
    )
    replacement_bytes = replacement_path.read_bytes()
    original_hash = FileContentArtifactStore._hash_archive

    def hash_then_rewrite_inode(source: object, **kwargs: object) -> str:
        actual = original_hash(source, **kwargs)  # type: ignore[arg-type]
        with archive_path.open("r+b") as mutable_archive:
            mutable_archive.seek(0)
            mutable_archive.write(replacement_bytes)
            mutable_archive.truncate()
        return actual

    monkeypatch.setattr(
        FileContentArtifactStore,
        "_hash_archive",
        staticmethod(hash_then_rewrite_inode),
    )

    with FileContentArtifactStore(root).materialize(
        "artifact://pack.tar",
        expected_sha256=digest,
    ) as artifact:
        assert (artifact.data_dir / "proof.txt").read_bytes() == b"digest-pinned"


@pytest.mark.parametrize(
    "extension_kind",
    ("pax-member", "pax-global", "gnu-longname"),
)
def test_rejects_compressed_tar_extension_metadata_over_the_decompressed_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extension_kind: str,
) -> None:
    monkeypatch.setattr(
        artifact_store_module,
        "_MAX_DECOMPRESSED_TAR_SIZE",
        4 * 1024,
        raising=False,
    )
    root = tmp_path / "artifacts"
    archive_path = root / f"{extension_kind}.tar.gz"
    large_value = "x" * (16 * 1024)
    if extension_kind == "pax-member":
        digest = write_member_archive(
            archive_path,
            (
                ArchiveMember(
                    "data/proof.txt",
                    b"proof",
                    pax_headers=(("comment", large_value),),
                ),
            ),
            mode="w:gz",
        )
    elif extension_kind == "pax-global":
        digest = write_member_archive(
            archive_path,
            (ArchiveMember("data/proof.txt", b"proof"),),
            mode="w:gz",
            global_pax_headers=(("comment", large_value),),
        )
    else:
        digest = write_member_archive(
            archive_path,
            (ArchiveMember(f"data/{large_value}", b"proof"),),
            mode="w:gz",
            archive_format=tarfile.GNU_FORMAT,
        )

    assert archive_path.stat().st_size < 4 * 1024
    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            f"artifact://{archive_path.name}",
            expected_sha256=digest,
        ):
            raise AssertionError("oversized decompressed metadata must not be parsed")


def test_rejects_compressed_gnu_longlink_over_bound_before_member_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        artifact_store_module,
        "_MAX_DECOMPRESSED_TAR_SIZE",
        4 * 1024,
    )
    root = tmp_path / "artifacts"
    archive_path = root / "gnu-longlink.tar.gz"
    digest = write_member_archive(
        archive_path,
        (
            ArchiveMember(
                "data/link",
                type=tarfile.SYMTYPE,
                linkname="x" * (16 * 1024),
            ),
        ),
        mode="w:gz",
        archive_format=tarfile.GNU_FORMAT,
    )

    def member_validation_bomb(*_args: object) -> list[tarfile.TarInfo]:
        raise AssertionError("longlink data must be bounded before member validation")

    monkeypatch.setattr(artifact_store_module, "_scan_members", member_validation_bomb)

    assert archive_path.stat().st_size < 4 * 1024
    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://gnu-longlink.tar.gz",
            expected_sha256=digest,
        ):
            raise AssertionError("oversized GNU longlink metadata must not be parsed")


@pytest.mark.parametrize(
    "reference",
    (
        "artifact://../secret.tar",
        "artifact:///absolute.tar",
        "/absolute.tar",
        "https://example.invalid/pack.tar",
        "file:///tmp/pack.tar",
        "artifact://folder\\pack.tar",
        "artifact://pack.tar?credential=secret",
        "artifact://pack.tar#fragment",
        "artifact://",
    ),
)
def test_rejects_non_logical_or_ambiguous_artifact_references(
    tmp_path: Path,
    reference: str,
) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()

    with pytest.raises(ValueError, match="artifact reference"):
        with FileContentArtifactStore(root).materialize(
            reference,
            expected_sha256="0" * 64,
        ):
            raise AssertionError("invalid reference must fail before yielding")


@pytest.mark.parametrize("link_archive", (False, True))
def test_rejects_symlink_components_in_the_artifact_key(
    tmp_path: Path,
    link_archive: bool,
) -> None:
    root = tmp_path / "artifacts"
    outside = tmp_path / "outside"
    digest = write_member_archive(
        outside / "pack.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )
    root.mkdir()
    if link_archive:
        (root / "pack.tar").symlink_to(outside / "pack.tar")
        reference = "artifact://pack.tar"
    else:
        (root / "linked").symlink_to(outside, target_is_directory=True)
        reference = "artifact://linked/pack.tar"

    with pytest.raises(ValueError, match="artifact reference"):
        with FileContentArtifactStore(root).materialize(
            reference,
            expected_sha256=digest,
        ):
            raise AssertionError("symlinked artifact key must fail before yielding")


def test_rejects_outside_root_hard_link_before_hashing_and_closes_descriptors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    outside = tmp_path / "outside"
    digest = write_member_archive(
        outside / "pack.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )
    root.mkdir()
    os.link(outside / "pack.tar", root / "pack.tar")
    assert (outside / "pack.tar").stat().st_nlink == 2

    original_open = os.open
    opened_descriptors: list[int] = []

    def recording_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        descriptor = (
            original_open(path, flags, mode)
            if dir_fd is None
            else original_open(path, flags, mode, dir_fd=dir_fd)
        )
        opened_descriptors.append(descriptor)
        return descriptor

    def hashing_bomb(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("a multiply linked source archive must not be hashed")

    monkeypatch.setattr(artifact_store_module.os, "open", recording_open)
    monkeypatch.setattr(
        FileContentArtifactStore,
        "_hash_archive",
        staticmethod(hashing_bomb),
    )

    with pytest.raises(ValueError) as raised:
        with FileContentArtifactStore(root).materialize(
            "artifact://pack.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("an outside-root hard link must never be materialized")

    assert str(raised.value) == "artifact reference is invalid"
    assert opened_descriptors
    for descriptor in opened_descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_rejects_intermediate_directory_swapped_to_outside_symlink_before_open(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    inside = root / "nested"
    outside = tmp_path / "outside"
    write_member_archive(
        inside / "pack.tar",
        (ArchiveMember("data/proof.txt", b"inside"),),
    )
    outside_digest = write_member_archive(
        outside / "pack.tar",
        (ArchiveMember("data/proof.txt", b"outside-root"),),
    )
    parked = root / "nested-before-swap"
    original_open = os.open
    swapped = False
    opened_descriptors: list[int] = []

    def swap_then_open(
        path: os.PathLike[str] | str,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        nonlocal swapped
        opens_final_path = dir_fd is None and Path(path) == inside / "pack.tar"
        walks_intermediate = dir_fd is not None and os.fspath(path) == "nested"
        if not swapped and (opens_final_path or walks_intermediate):
            inside.rename(parked)
            inside.symlink_to(outside, target_is_directory=True)
            swapped = True
        if dir_fd is None:
            descriptor = original_open(path, flags, mode)
        else:
            descriptor = original_open(path, flags, mode, dir_fd=dir_fd)
        opened_descriptors.append(descriptor)
        return descriptor

    monkeypatch.setattr(artifact_store_module.os, "open", swap_then_open)

    with pytest.raises(ValueError, match="artifact reference"):
        with FileContentArtifactStore(root).materialize(
            "artifact://nested/pack.tar",
            expected_sha256=outside_digest,
        ):
            raise AssertionError("an outside-root archive must never be materialized")

    assert swapped
    for descriptor in opened_descriptors:
        with pytest.raises(OSError):
            os.fstat(descriptor)


def test_fails_closed_without_required_descriptor_open_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "pack.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )
    monkeypatch.delattr(artifact_store_module.os, "O_NOFOLLOW")

    with pytest.raises(OSError, match="artifact dependency"):
        with FileContentArtifactStore(root).materialize(
            "artifact://pack.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("missing secure-open support must fail closed")


@pytest.mark.parametrize(
    ("member_type", "linkname"),
    (
        (tarfile.SYMTYPE, "proof.json"),
        (tarfile.LNKTYPE, "data/proof.json"),
        (tarfile.CHRTYPE, ""),
        (tarfile.BLKTYPE, ""),
        (tarfile.FIFOTYPE, ""),
        (tarfile.GNUTYPE_SPARSE, ""),
    ),
)
def test_rejects_links_devices_fifo_and_sparse_members_before_extraction(
    tmp_path: Path,
    member_type: bytes,
    linkname: str,
) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "unsafe.tar",
        (
            ArchiveMember("data/proof.json", b"{}\n"),
            ArchiveMember("data/unsafe", type=member_type, linkname=linkname),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://unsafe.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("unsafe member must fail before yielding")


def test_rejects_real_pax_sparse_metadata_before_extraction(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "pax-sparse.tar",
        (
            ArchiveMember("data/proof.json", b"{}\n"),
            ArchiveMember(
                "data/sparse.bin",
                b"x",
                pax_headers=(
                    ("GNU.sparse.map", "0,1"),
                    ("GNU.sparse.size", "1"),
                ),
            ),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://pax-sparse.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("PAX sparse metadata must fail before yielding")


def test_rejects_any_gnu_sparse_pax_header_before_extraction(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "pax-sparse-marker.tar",
        (
            ArchiveMember("data/proof.json", b"{}\n"),
            ArchiveMember(
                "data/sparse-marker.bin",
                b"not-sparse-data",
                pax_headers=(("GNU.sparse.unrecognized", "marker"),),
            ),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://pax-sparse-marker.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("every GNU sparse PAX marker must be rejected")


@pytest.mark.parametrize(
    "member_name",
    (
        "../escape",
        "data/../../escape",
        "/absolute",
        "data\\ambiguous.json",
        "data/./ambiguous.json",
    ),
)
def test_rejects_traversal_absolute_and_ambiguous_member_names(
    tmp_path: Path,
    member_name: str,
) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "unsafe.tar",
        (
            ArchiveMember("data/proof.json", b"{}\n"),
            ArchiveMember(member_name, b"secret"),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://unsafe.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("unsafe member name must fail before yielding")
    assert not (tmp_path / "escape").exists()


@pytest.mark.parametrize(
    "members",
    (
        (ArchiveMember("other/proof.json", b"{}\n"),),
        (
            ArchiveMember("data/proof.json", b"{}\n"),
            ArchiveMember("other/proof.json", b"{}\n"),
        ),
        (ArchiveMember("data", b"not a directory"),),
    ),
)
def test_requires_exactly_one_top_level_data_directory(
    tmp_path: Path,
    members: tuple[ArchiveMember, ...],
) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(root / "bad-tree.tar", members)

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://bad-tree.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("bad archive tree must fail before yielding")


@pytest.mark.parametrize(
    "members",
    (
        (
            ArchiveMember("data/proof.json", b"first"),
            ArchiveMember("data/proof.json", b"second"),
        ),
        (
            ArchiveMember("data", type=tarfile.DIRTYPE),
            ArchiveMember("data", type=tarfile.DIRTYPE),
        ),
        (
            ArchiveMember("data/parent", b"file"),
            ArchiveMember("data/parent/child", b"child"),
        ),
    ),
)
def test_rejects_duplicate_and_file_parent_member_collisions(
    tmp_path: Path,
    members: tuple[ArchiveMember, ...],
) -> None:
    root = tmp_path / "artifacts"
    digest = write_member_archive(root / "duplicate.tar", members)

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://duplicate.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("ambiguous archive must fail before yielding")


def test_rejects_archive_member_count_over_the_explicit_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_store_module, "_MAX_ARCHIVE_MEMBERS", 2)
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "many.tar",
        (
            ArchiveMember("data", type=tarfile.DIRTYPE),
            ArchiveMember("data/a", b"a"),
            ArchiveMember("data/b", b"b"),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://many.tar", expected_sha256=digest
        ):
            raise AssertionError("member count must be bounded")


def test_member_scan_stops_at_limit_plus_one_before_extraction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_store_module, "_MAX_ARCHIVE_MEMBERS", 2)
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "observed.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )
    members = [
        tarfile.TarInfo("data"),
        tarfile.TarInfo("data/a"),
        tarfile.TarInfo("data/b"),
        tarfile.TarInfo("data/uninspected-one"),
        tarfile.TarInfo("data/uninspected-two"),
    ]
    members[0].type = tarfile.DIRTYPE

    class ObservedArchive:
        def __init__(self) -> None:
            self.inspected = 0

        def __enter__(self) -> ObservedArchive:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def getmembers(self) -> list[tarfile.TarInfo]:
            self.inspected = len(members)
            return members

        def next(self) -> tarfile.TarInfo | None:
            if self.inspected == len(members):
                return None
            member = members[self.inspected]
            self.inspected += 1
            return member

    observed = ObservedArchive()

    def extraction_bomb(*_args: object) -> None:
        raise AssertionError("extraction must not start before the scan is accepted")

    monkeypatch.setattr(
        artifact_store_module._BoundedTarFile,
        "open",
        staticmethod(lambda **_kwargs: observed),
    )
    monkeypatch.setattr(artifact_store_module, "_extract_members", extraction_bomb)

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://observed.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("over-limit archive must fail before yielding")

    assert observed.inspected == 3


def test_rejects_raw_archive_bytes_over_the_explicit_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_store_module, "_MAX_RAW_ARCHIVE_SIZE", 1, raising=False)
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "raw-too-large.tar",
        (ArchiveMember("data/proof.json", b"{}\n"),),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://raw-too-large.tar",
            expected_sha256=digest,
        ):
            raise AssertionError("raw archive bytes must be bounded")


def test_rejects_a_file_over_the_explicit_extracted_size_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_store_module, "_MAX_EXTRACTED_FILE_SIZE", 3)
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "large-file.tar",
        (ArchiveMember("data/proof.json", b"1234"),),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://large-file.tar", expected_sha256=digest
        ):
            raise AssertionError("per-file size must be bounded")


def test_rejects_total_extracted_bytes_over_the_explicit_bound(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_store_module, "_MAX_TOTAL_EXTRACTED_SIZE", 5)
    root = tmp_path / "artifacts"
    digest = write_member_archive(
        root / "large-total.tar",
        (
            ArchiveMember("data/a", b"123"),
            ArchiveMember("data/b", b"456"),
        ),
    )

    with pytest.raises(ValueError, match="artifact archive"):
        with FileContentArtifactStore(root).materialize(
            "artifact://large-total.tar", expected_sha256=digest
        ):
            raise AssertionError("total extracted size must be bounded")
