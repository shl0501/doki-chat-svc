from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from tests.support.paths import REPO_ROOT

ROOT = REPO_ROOT
SCRIPT = ROOT / "scripts" / "verify_platform_uid_alignment.py"
CHARACTER_UIDS = tuple(str(UUID(int=index)) for index in range(1, 6))
CHAPTER_UIDS = {
    character_uid: tuple(
        str(UUID(int=100 + character_index * 10 + chapter_number))
        for chapter_number in range(1, 5)
    )
    for character_index, character_uid in enumerate(CHARACTER_UIDS, start=1)
}
ALPHA_CHARACTER_UID = "abcdefab-cdef-4abc-8def-abcdefabcdef"
NUMERIC_CHARACTER_UID = "12345678-1234-1234-1234-123456789012"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path, dict[str, Any]]:
    quest_dir = tmp_path / "quests"
    pointers = []
    character_rows = []
    chapter_rows = []
    chapter_row_id = 1

    for character_id, character_uid in enumerate(CHARACTER_UIDS, start=1):
        revision = f"character-{character_id}-quest-v4"
        pointers.append(
            {
                "kind": "quest",
                "key": character_uid,
                "state": "ACTIVE",
                "revision": revision,
            }
        )
        _write_json(
            quest_dir / f"{revision}.json",
            {
                "schemaVersion": "character-quest-v4",
                "questRevision": revision,
                "characterUid": character_uid,
                "characterSlug": f"character-{character_id}",
                "chapters": [
                    {
                        "chapterUid": chapter_uid,
                        "chapterSlug": f"chapter-{chapter_number}",
                    }
                    for chapter_number, chapter_uid in enumerate(
                        CHAPTER_UIDS[character_uid], start=1
                    )
                ],
            },
        )
        character_rows.append([character_id, f"character-{character_id}", character_uid])
        for chapter_number, chapter_uid in enumerate(CHAPTER_UIDS[character_uid], start=1):
            chapter_rows.append(
                [
                    chapter_row_id,
                    chapter_uid,
                    character_id,
                    chapter_number,
                    f"chapter-{chapter_number}",
                ]
            )
            chapter_row_id += 1

    pointer_manifest = tmp_path / "content-pointers-v1.json"
    _write_json(
        pointer_manifest,
        {"schemaVersion": "content-pointer-manifest-v1", "pointers": pointers},
    )
    seed = {
        "format": "test-seed-v1",
        "tables": {
            "character": {
                "columns": ["id", "handle", "character_uid"],
                "rows": character_rows,
            },
            "character_chapter": {
                "columns": [
                    "id",
                    "chapter_uid",
                    "character_id",
                    "number",
                    "chapter_slug",
                ],
                "rows": chapter_rows,
            },
        },
    }
    platform_seed = tmp_path / "content.json"
    _write_json(platform_seed, seed)
    return pointer_manifest, quest_dir, platform_seed, seed


def _run(
    pointer_manifest: Path, quest_dir: Path, platform_seed: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--pointer-manifest",
            str(pointer_manifest),
            "--quest-dir",
            str(quest_dir),
            "--platform-seed",
            str(platform_seed),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def _rewrite_seed(platform_seed: Path, seed: dict[str, Any]) -> None:
    _write_json(platform_seed, seed)


def _replace_first_character_uid(
    pointer_manifest: Path,
    quest_dir: Path,
    seed: dict[str, Any],
    character_uid: str,
) -> tuple[dict[str, Any], Path, dict[str, Any]]:
    manifest = json.loads(pointer_manifest.read_text(encoding="utf-8"))
    manifest["pointers"][0]["key"] = character_uid
    _write_json(pointer_manifest, manifest)
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["characterUid"] = character_uid
    _write_json(quest_path, quest)
    seed["tables"]["character"]["rows"][0][2] = character_uid
    return manifest, quest_path, quest


def _set_first_character_chapter_uids(
    quest_dir: Path,
    seed: dict[str, Any],
    *,
    quest_uids: list[str],
    ledger_uids: list[str],
) -> None:
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    for chapter, chapter_uid in zip(quest["chapters"], quest_uids, strict=True):
        chapter["chapterUid"] = chapter_uid
    _write_json(quest_path, quest)
    for row, chapter_uid in zip(
        seed["tables"]["character_chapter"]["rows"][:4], ledger_uids, strict=True
    ):
        row[1] = chapter_uid


def test_five_aligned_quests_succeed_with_twenty_chapters(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, _ = _fixture(tmp_path)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode == 0, result.stderr
    assert "aligned characters: 5" in result.stdout
    assert "aligned chapters: 20" in result.stdout
    for character_uid, chapter_uids in CHAPTER_UIDS.items():
        assert f"character {character_uid}" in result.stdout
        assert all(chapter_uid in result.stdout for chapter_uid in chapter_uids)


def test_missing_platform_character_uid_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    seed["tables"]["character"]["rows"].pop()
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "MISSING_CHARACTER_UID" in result.stderr
    assert CHARACTER_UIDS[-1] in result.stderr


def test_missing_platform_chapter_uid_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    missing_uid = CHAPTER_UIDS[CHARACTER_UIDS[0]][-1]
    seed["tables"]["character_chapter"]["rows"] = [
        row for row in seed["tables"]["character_chapter"]["rows"] if row[1] != missing_uid
    ]
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "MISSING_CHAPTER_UID" in result.stderr
    assert missing_uid in result.stderr


def test_extra_platform_chapter_uid_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    extra_uid = str(UUID(int=999))
    seed["tables"]["character_chapter"]["rows"].append([99, extra_uid, 1, 5, "alias"])
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "EXTRA_CHAPTER_UID" in result.stderr
    assert extra_uid in result.stderr


def test_reordered_platform_chapter_uids_are_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    first_character_rows = seed["tables"]["character_chapter"]["rows"][:4]
    first_character_rows[2][1], first_character_rows[3][1] = (
        first_character_rows[3][1],
        first_character_rows[2][1],
    )
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "REORDERED_CHAPTER_UID" in result.stderr
    assert CHARACTER_UIDS[0] in result.stderr


@pytest.mark.parametrize(
    ("fourth_number", "actual_numbers"),
    [(5, "[1, 2, 3, 5]"), (3, "[1, 2, 3, 3]")],
    ids=["gap", "duplicate"],
)
def test_active_ledger_requires_exact_chapter_numbers_one_through_four(
    tmp_path: Path,
    fourth_number: int,
    actual_numbers: str,
) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    seed["tables"]["character_chapter"]["rows"][3][3] = fourth_number
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "INVALID_LEDGER_CHAPTER_NUMBERS" in result.stderr
    assert CHARACTER_UIDS[0] in result.stderr
    assert actual_numbers in result.stderr


@pytest.mark.parametrize(
    ("quest_uids", "ledger_uids", "missing_count", "extra_count"),
    [
        ((0, 0, 1, 3), (0, 1, 1, 3), 1, 1),
        ((0, 0, 0, 3), (0, 1, 1, 3), 2, 2),
    ],
    ids=["one-occurrence-delta", "two-occurrence-delta"],
)
def test_chapter_uid_multiplicity_mismatch_is_missing_and_extra_not_reordered(
    tmp_path: Path,
    quest_uids: tuple[int, ...],
    ledger_uids: tuple[int, ...],
    missing_count: int,
    extra_count: int,
) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    first_uids = CHAPTER_UIDS[CHARACTER_UIDS[0]]
    _set_first_character_chapter_uids(
        quest_dir,
        seed,
        quest_uids=[first_uids[index] for index in quest_uids],
        ledger_uids=[first_uids[index] for index in ledger_uids],
    )
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "MISSING_CHAPTER_UID" in result.stderr
    assert f"{first_uids[0]} x{missing_count}" in result.stderr
    assert "EXTRA_CHAPTER_UID" in result.stderr
    assert f"{first_uids[1]} x{extra_count}" in result.stderr
    assert "REORDERED_CHAPTER_UID" not in result.stderr


def test_slug_key_active_pointer_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, _ = _fixture(tmp_path)
    manifest = json.loads(pointer_manifest.read_text(encoding="utf-8"))
    manifest["pointers"][0]["key"] = "character-1"
    _write_json(pointer_manifest, manifest)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "SLUG_KEY_ACTIVE_POINTER" in result.stderr
    assert "character-1" in result.stderr


@pytest.mark.parametrize(
    "noncanonical_key",
    [
        ALPHA_CHARACTER_UID.upper(),
        ALPHA_CHARACTER_UID.replace("-", ""),
        f"{{{ALPHA_CHARACTER_UID}}}",
    ],
    ids=["uppercase", "unhyphenated", "braced"],
)
def test_noncanonical_active_pointer_uuid_spelling_is_rejected(
    tmp_path: Path, noncanonical_key: str
) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    manifest, _, _ = _replace_first_character_uid(
        pointer_manifest, quest_dir, seed, ALPHA_CHARACTER_UID
    )
    manifest["pointers"][0]["key"] = noncanonical_key
    _write_json(pointer_manifest, manifest)
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "SLUG_KEY_ACTIVE_POINTER" in result.stderr
    assert repr(noncanonical_key) in result.stderr


def test_non_string_active_pointer_uuid_is_rejected(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    manifest, _, _ = _replace_first_character_uid(
        pointer_manifest, quest_dir, seed, NUMERIC_CHARACTER_UID
    )
    non_string_key = 12345678123412341234123456789012
    manifest["pointers"][0]["key"] = non_string_key
    _write_json(pointer_manifest, manifest)
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "SLUG_KEY_ACTIVE_POINTER" in result.stderr
    assert repr(non_string_key) in result.stderr


@pytest.mark.parametrize(
    ("identity_input", "noncanonical_spelling", "diagnostic"),
    [
        ("quest-character", ALPHA_CHARACTER_UID.upper(), "INVALID_ACTIVE_QUEST"),
        (
            "quest-chapter",
            CHAPTER_UIDS[CHARACTER_UIDS[0]][0].replace("-", ""),
            "INVALID_ACTIVE_QUEST",
        ),
        ("ledger-character", f"{{{CHARACTER_UIDS[0]}}}", "INVALID_INPUT"),
        ("ledger-chapter", CHAPTER_UIDS[CHARACTER_UIDS[0]][0].replace("-", ""), "INVALID_INPUT"),
    ],
)
def test_noncanonical_uuid_spelling_is_rejected_at_each_identity_input(
    tmp_path: Path,
    identity_input: str,
    noncanonical_spelling: str,
    diagnostic: str,
) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    if identity_input == "quest-character":
        _, quest_path, quest = _replace_first_character_uid(
            pointer_manifest, quest_dir, seed, ALPHA_CHARACTER_UID
        )
        quest["characterUid"] = noncanonical_spelling
        _write_json(quest_path, quest)
    elif identity_input == "quest-chapter":
        quest["chapters"][0]["chapterUid"] = noncanonical_spelling
        _write_json(quest_path, quest)
    elif identity_input == "ledger-character":
        seed["tables"]["character"]["rows"][0][2] = noncanonical_spelling
    else:
        seed["tables"]["character_chapter"]["rows"][0][1] = noncanonical_spelling
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert diagnostic in result.stderr
    assert "canonical UUID string" in result.stderr


def test_non_v4_active_quest_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, _ = _fixture(tmp_path)
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["schemaVersion"] = "character-quest-v3"
    _write_json(quest_path, quest)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "ACTIVE_QUEST_NOT_V4" in result.stderr
    assert "character-quest-v3" in result.stderr


def test_active_quest_with_only_three_chapters_is_rejected(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    removed_uid = quest["chapters"].pop()["chapterUid"]
    _write_json(quest_path, quest)
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "ACTIVE_QUEST_CHAPTER_COUNT" in result.stderr
    assert CHARACTER_UIDS[0] in result.stderr
    assert removed_uid in result.stderr


def test_extra_ledger_only_character_is_allowed_but_not_chat_ready(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    extra_character_uid = str(UUID(int=1000))
    seed["tables"]["character"]["rows"].append([99, "ledger-only", extra_character_uid])
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode == 0, result.stderr
    assert "ledger-only characters: 1 (not chat-ready)" in result.stdout
    assert extra_character_uid in result.stdout


@pytest.mark.parametrize("slug", [None, "shared-alias", "renamed-alias"])
def test_slug_metadata_does_not_affect_alignment(tmp_path: Path, slug: str | None) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    seed["tables"]["character"]["rows"][0][1] = slug
    for row in seed["tables"]["character_chapter"]["rows"][:4]:
        row[4] = slug
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["characterSlug"] = slug
    for chapter in quest["chapters"]:
        chapter["chapterSlug"] = slug
    _write_json(quest_path, quest)
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode == 0, result.stderr
