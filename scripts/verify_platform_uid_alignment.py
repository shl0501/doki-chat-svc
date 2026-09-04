from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

EXPECTED_ACTIVE_QUESTS = 5
EXPECTED_CHAPTERS_PER_QUEST = 4
EXPECTED_ACTIVE_LEDGER_NUMBERS = tuple(range(1, EXPECTED_CHAPTERS_PER_QUEST + 1))
QUEST_SCHEMA_VERSION = "character-quest-v4"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as source:
        payload = json.load(source)
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def _uuid(value: Any, *, field: str) -> UUID:
    if not isinstance(value, str):
        raise ValueError(f"{field} is not a canonical UUID string: {value!r}")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ValueError(f"{field} is not a canonical UUID string: {value!r}") from exc
    if value != str(parsed):
        raise ValueError(f"{field} is not a canonical UUID string: {value!r}")
    return parsed


def _table_rows(seed: dict[str, Any], table_name: str) -> list[dict[str, Any]]:
    table = seed["tables"][table_name]
    columns = table["columns"]
    rows = table["rows"]
    if not isinstance(columns, list) or not isinstance(rows, list):
        raise ValueError(f"invalid seed table: {table_name}")
    mapped_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != len(columns):
            raise ValueError(f"invalid {table_name} row {index}: column count mismatch")
        mapped_rows.append(dict(zip(columns, row, strict=True)))
    return mapped_rows


def _active_quests(
    pointer_manifest: dict[str, Any], quest_dir: Path
) -> tuple[dict[UUID, tuple[UUID, ...]], list[str]]:
    quests: dict[UUID, tuple[UUID, ...]] = {}
    errors: list[str] = []
    active_pointers = [
        pointer
        for pointer in pointer_manifest.get("pointers", [])
        if pointer.get("kind") == "quest" and pointer.get("state") == "ACTIVE"
    ]
    if len(active_pointers) != EXPECTED_ACTIVE_QUESTS:
        errors.append(
            f"ACTIVE_QUEST_COUNT: expected {EXPECTED_ACTIVE_QUESTS}, got {len(active_pointers)}"
        )

    for pointer in active_pointers:
        key = pointer.get("key")
        try:
            pointer_uid = _uuid(key, field="active quest pointer key")
        except ValueError:
            errors.append(f"SLUG_KEY_ACTIVE_POINTER: {key!r}")
            continue

        revision = pointer.get("revision")
        try:
            quest = _load_json(quest_dir / f"{revision}.json")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"INVALID_ACTIVE_QUEST: {revision!r}: {exc}")
            continue

        schema_version = quest.get("schemaVersion")
        if schema_version != QUEST_SCHEMA_VERSION:
            errors.append(f"ACTIVE_QUEST_NOT_V4: {revision!r} uses {schema_version!r}")
            continue

        try:
            character_uid = _uuid(quest.get("characterUid"), field="Quest characterUid")
            chapter_uids = tuple(
                _uuid(chapter.get("chapterUid"), field="Quest chapterUid")
                for chapter in quest.get("chapters", [])
            )
        except (AttributeError, TypeError, ValueError) as exc:
            errors.append(f"INVALID_ACTIVE_QUEST: {revision!r}: {exc}")
            continue

        if character_uid != pointer_uid:
            errors.append(
                "POINTER_QUEST_UID_MISMATCH: "
                f"pointer {pointer_uid} != Quest {character_uid} ({revision})"
            )
            continue
        if len(chapter_uids) != EXPECTED_CHAPTERS_PER_QUEST:
            errors.append(
                "ACTIVE_QUEST_CHAPTER_COUNT: "
                f"character {character_uid}: expected {EXPECTED_CHAPTERS_PER_QUEST}, "
                f"got {len(chapter_uids)}"
            )
        if character_uid in quests:
            errors.append(f"DUPLICATE_ACTIVE_CHARACTER_UID: {character_uid}")
            continue
        quests[character_uid] = chapter_uids

    return quests, errors


def _platform_ledger(
    seed: dict[str, Any],
) -> tuple[set[UUID], dict[UUID, tuple[tuple[int, UUID], ...]]]:
    characters = _table_rows(seed, "character")
    chapters = _table_rows(seed, "character_chapter")
    character_uid_by_id = {
        row["id"]: _uuid(row["character_uid"], field="character.character_uid")
        for row in characters
    }
    ordered_chapters_by_character_id: defaultdict[Any, list[tuple[int, UUID]]] = defaultdict(list)
    for row in chapters:
        ordered_chapters_by_character_id[row["character_id"]].append(
            (
                int(row["number"]),
                _uuid(row["chapter_uid"], field="character_chapter.chapter_uid"),
            )
        )

    chapter_entries_by_character_uid = {
        character_uid: tuple(
            sorted(
                ordered_chapters_by_character_id.get(character_id, []),
                key=lambda item: item[0],
            )
        )
        for character_id, character_uid in character_uid_by_id.items()
    }
    return set(character_uid_by_id.values()), chapter_entries_by_character_uid


def _format_uid_counts(counts: Counter[UUID]) -> str:
    return ", ".join(f"{uid} x{counts[uid]}" for uid in sorted(counts, key=str))


def verify(pointer_manifest: Path, quest_dir: Path, platform_seed: Path) -> int:
    try:
        quests, errors = _active_quests(_load_json(pointer_manifest), quest_dir)
        platform_characters, platform_chapters = _platform_ledger(_load_json(platform_seed))
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"INVALID_INPUT: {exc}", file=sys.stderr)
        return 1

    for character_uid, quest_chapters in quests.items():
        if character_uid not in platform_characters:
            errors.append(f"MISSING_CHARACTER_UID: {character_uid}")
            continue

        ledger_entries = platform_chapters.get(character_uid, ())
        ledger_numbers = tuple(number for number, _ in ledger_entries)
        if ledger_numbers != EXPECTED_ACTIVE_LEDGER_NUMBERS:
            errors.append(
                f"INVALID_LEDGER_CHAPTER_NUMBERS: character {character_uid}: "
                f"expected {list(EXPECTED_ACTIVE_LEDGER_NUMBERS)}, got {list(ledger_numbers)}"
            )
        ledger_chapters = tuple(chapter_uid for _, chapter_uid in ledger_entries)
        if quest_chapters == ledger_chapters:
            continue

        quest_counts = Counter(quest_chapters)
        ledger_counts = Counter(ledger_chapters)
        if quest_counts != ledger_counts:
            missing = quest_counts - ledger_counts
            extra = ledger_counts - quest_counts
            if missing:
                errors.append(
                    f"MISSING_CHAPTER_UID: character {character_uid}: "
                    + _format_uid_counts(missing)
                )
            if extra:
                errors.append(
                    f"EXTRA_CHAPTER_UID: character {character_uid}: " + _format_uid_counts(extra)
                )
            continue

        if quest_chapters != ledger_chapters:
            errors.append(
                f"REORDERED_CHAPTER_UID: character {character_uid}: "
                f"Quest {[str(uid) for uid in quest_chapters]} != "
                f"platform {[str(uid) for uid in ledger_chapters]}"
            )

    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    for character_uid, chapter_uids in quests.items():
        print(f"character {character_uid}: " + ", ".join(str(uid) for uid in chapter_uids))

    ledger_only = sorted(platform_characters - set(quests), key=str)
    print(f"aligned characters: {len(quests)}")
    print(f"aligned chapters: {sum(len(chapters) for chapters in quests.values())}")
    print(f"ledger-only characters: {len(ledger_only)} (not chat-ready)")
    for character_uid in ledger_only:
        print(f"ledger-only character {character_uid}: not chat-ready")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Verify canonical character/chapter UID alignment across chat and platform data."
        )
    )
    parser.add_argument("--pointer-manifest", required=True, type=Path)
    parser.add_argument("--quest-dir", required=True, type=Path)
    parser.add_argument("--platform-seed", required=True, type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return verify(args.pointer_manifest, args.quest_dir, args.platform_seed)


if __name__ == "__main__":
    raise SystemExit(main())
