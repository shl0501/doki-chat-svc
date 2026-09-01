from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
    canonical_hash,
    canonical_json,
)

DATA = Path(__file__).parents[1] / "data"
ACTIVE_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
ACTIVE_CH1_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")


def _compile(data_dir: Path):
    return AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir), GenerationModelConfigSelection.defaults()
    )


def _copy_data(tmp_path: Path) -> Path:
    destination = tmp_path / "data"
    shutil.copytree(DATA, destination)
    return destination


def test_canonical_json_uses_the_storage_hash_encoding_contract() -> None:
    assert canonical_json({"z": 1, "a": "한글"}) == b'{"a":"\xed\x95\x9c\xea\xb8\x80","z":1}'


def test_compiles_the_active_v4_tree_into_aggregate_candidates() -> None:
    compiled = _compile(DATA)
    character = compiled.character(ACTIVE_CHARACTER_UID)
    chapter = compiled.chapter(ACTIVE_CH1_UID)

    assert len(compiled.characters) == 5
    assert len(compiled.chapters) == 15
    assert len(compiled.generation_profiles) == 1
    assert len(compiled.memberships) == 20
    assert character.character_uid == ACTIVE_CHARACTER_UID
    assert chapter.character_uid == ACTIVE_CHARACTER_UID
    assert chapter.number == 1
    assert chapter.required_predecessors == ()
    assert len(character.payload_hash) == 64
    assert compiled.manifest_hash == canonical_hash(compiled.manifest_material())


def test_json_formatting_does_not_change_aggregate_identity(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    persona_path = data_dir / "personas" / "lee-seoyeon-r6.json"
    payload = json.loads(persona_path.read_text(encoding="utf-8"))
    persona_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=7, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    reformatted = _compile(data_dir)

    assert reformatted.character(ACTIVE_CHARACTER_UID).revision == (
        baseline.character(ACTIVE_CHARACTER_UID).revision
    )
    assert reformatted.character(ACTIVE_CHARACTER_UID).payload_hash == (
        baseline.character(ACTIVE_CHARACTER_UID).payload_hash
    )
    assert reformatted.manifest_hash == baseline.manifest_hash


def test_persona_text_changes_only_its_character_payload_hash(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    persona_path = data_dir / "personas" / "lee-seoyeon-r6.json"
    payload = json.loads(persona_path.read_text(encoding="utf-8"))
    payload["identity"]["occupation"] += " 문장 변경"
    persona_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    changed = _compile(data_dir)

    assert changed.character(ACTIVE_CHARACTER_UID).revision == (
        baseline.character(ACTIVE_CHARACTER_UID).revision
    )
    assert changed.character(ACTIVE_CHARACTER_UID).payload_hash != (
        baseline.character(ACTIVE_CHARACTER_UID).payload_hash
    )
    assert tuple(item.payload_hash for item in changed.chapters) == tuple(
        item.payload_hash for item in baseline.chapters
    )
    assert tuple(item.payload_hash for item in changed.generation_profiles) == tuple(
        item.payload_hash for item in baseline.generation_profiles
    )


def test_relational_character_projection_is_part_of_the_payload_hash(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    quest_path = data_dir / "quests" / "lee-seoyeon-quest-v5.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["characterSlug"] = "renamed-display-alias"
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    changed = _compile(data_dir)

    assert changed.character(ACTIVE_CHARACTER_UID).revision == (
        baseline.character(ACTIVE_CHARACTER_UID).revision
    )
    assert changed.character(ACTIVE_CHARACTER_UID).payload_hash != (
        baseline.character(ACTIVE_CHARACTER_UID).payload_hash
    )


def test_source_revision_rename_changes_aggregate_revision(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    old_path = data_dir / "personas" / "lee-seoyeon-r6.json"
    payload = json.loads(old_path.read_text(encoding="utf-8"))
    payload["revision"] = "lee-seoyeon-r7"
    new_path = old_path.with_name("lee-seoyeon-r7.json")
    new_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    quest_path = data_dir / "quests" / "lee-seoyeon-quest-v5.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["personaRevision"] = "lee-seoyeon-r7"
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    renamed = _compile(data_dir)

    assert renamed.character(ACTIVE_CHARACTER_UID).revision != (
        baseline.character(ACTIVE_CHARACTER_UID).revision
    )
    assert renamed.character(ACTIVE_CHARACTER_UID).payload_hash != (
        baseline.character(ACTIVE_CHARACTER_UID).payload_hash
    )
