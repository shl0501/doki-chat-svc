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

    def hash_then_replace(source: object) -> str:
        actual = original_hash(source)  # type: ignore[arg-type]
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
