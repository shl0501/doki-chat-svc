from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_platform_uid_alignment.py"
CHARACTER_UIDS = tuple(str(UUID(int=index)) for index in range(1, 6))
CHAPTER_UIDS = {
    character_uid: tuple(
        str(UUID(int=100 + character_index * 10 + chapter_number)) for chapter_number in range(1, 4)
    )
    for character_index, character_uid in enumerate(CHARACTER_UIDS, start=1)
}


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


def test_five_aligned_quests_succeed_with_fifteen_chapters(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, _ = _fixture(tmp_path)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode == 0, result.stderr
    assert "aligned characters: 5" in result.stdout
    assert "aligned chapters: 15" in result.stdout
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
    seed["tables"]["character_chapter"]["rows"].append([99, extra_uid, 1, 4, "alias"])
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "EXTRA_CHAPTER_UID" in result.stderr
    assert extra_uid in result.stderr


def test_reordered_platform_chapter_uids_are_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    first_character_rows = seed["tables"]["character_chapter"]["rows"][:3]
    first_character_rows[0][1], first_character_rows[1][1] = (
        first_character_rows[1][1],
        first_character_rows[0][1],
    )
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "REORDERED_CHAPTER_UID" in result.stderr
    assert CHARACTER_UIDS[0] in result.stderr


def test_slug_key_active_pointer_is_distinguished(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, _ = _fixture(tmp_path)
    manifest = json.loads(pointer_manifest.read_text(encoding="utf-8"))
    manifest["pointers"][0]["key"] = "character-1"
    _write_json(pointer_manifest, manifest)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "SLUG_KEY_ACTIVE_POINTER" in result.stderr
    assert "character-1" in result.stderr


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


def test_active_quest_must_have_exactly_three_chapters(tmp_path: Path) -> None:
    pointer_manifest, quest_dir, platform_seed, seed = _fixture(tmp_path)
    quest_path = quest_dir / "character-1-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    removed_uid = quest["chapters"].pop()["chapterUid"]
    _write_json(quest_path, quest)
    seed["tables"]["character_chapter"]["rows"] = [
        row for row in seed["tables"]["character_chapter"]["rows"] if row[1] != removed_uid
    ]
    _rewrite_seed(platform_seed, seed)

    result = _run(pointer_manifest, quest_dir, platform_seed)

    assert result.returncode != 0
    assert "ACTIVE_QUEST_CHAPTER_COUNT" in result.stderr
    assert CHARACTER_UIDS[0] in result.stderr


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
    for row in seed["tables"]["character_chapter"]["rows"][:3]:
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
