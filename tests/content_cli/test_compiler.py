from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.content_cli.compiler import (
    AggregateCompileError,
    AggregateCompiler,
)
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import (
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
    canonical_hash,
    canonical_json,
)
from tests.support.active_content import (
    active_chapter_revisions,
    active_persona_revision,
    active_quest,
    active_quest_revision,
    active_quest_revisions,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
ACTIVE_QUEST_REVISION = active_quest_revision(ACTIVE_CHARACTER_UID)
ACTIVE_PERSONA_REVISION = active_persona_revision(ACTIVE_CHARACTER_UID)
ACTIVE_BUNDLE_REVISION = json.loads(
    (
        DATA / "chapter_definitions" / (active_chapter_revisions(ACTIVE_CHARACTER_UID)[0] + ".json")
    ).read_text()
)["splitPromptBundleRevision"]


def _compile(data_dir: Path):
    return AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir), GenerationModelConfigSelection.defaults()
    )


def _copy_data(tmp_path: Path) -> Path:
    destination = tmp_path / "data"
    shutil.copytree(DATA, destination)
    return destination


def _generation_for_chapter(compiled, chapter_uid: UUID):
    membership = next(
        item
        for item in compiled.memberships
        if isinstance(item, CompiledReleaseChapter) and item.chapter_uid == chapter_uid
    )
    return next(
        item
        for item in compiled.generation_profiles
        if item.revision == membership.generation_profile_revision
    )


def test_canonical_json_uses_the_storage_hash_encoding_contract() -> None:
    assert canonical_json({"z": 1, "a": "한글"}) == b'{"a":"\xed\x95\x9c\xea\xb8\x80","z":1}'


def test_compiles_the_active_v4_tree_into_aggregate_candidates() -> None:
    compiled = _compile(DATA)
    character = compiled.character(ACTIVE_CHARACTER_UID)
    chapter = compiled.chapter(ACTIVE_CH1_UID)

    # 기대 모양은 포인터 매니페스트에서 읽는다. 캐릭터·언어·챕터 수는 콘텐츠가 정한다.
    active = {
        (character_uid, locale): active_quest(character_uid, locale=locale)
        for locale in load_data_tree(DATA).locales
        for character_uid in active_quest_revisions(locale=locale)
    }
    character_members = {
        (str(item.character_uid), item.locale)
        for item in compiled.memberships
        if isinstance(item, CompiledReleaseCharacter)
    }
    chapter_members = [
        item for item in compiled.memberships if isinstance(item, CompiledReleaseChapter)
    ]
    assert character_members == set(active)
    assert len(chapter_members) == sum(len(quest["chapters"]) for quest in active.values())
    assert len(compiled.characters) == len(active)
    assert len(compiled.chapters) == len(compiled.generation_profiles) == len(chapter_members)
    assert character.character_uid == ACTIVE_CHARACTER_UID
    assert chapter.character_uid == ACTIVE_CHARACTER_UID
    assert chapter.number == 1
    assert chapter.required_predecessors == ()
    assert len(character.payload_hash) == 64
    assert compiled.manifest_hash == canonical_hash(compiled.manifest_material())


def test_generation_profile_materializes_chapter_prompt_role_contracts() -> None:
    compiled = _compile(DATA)
    profile = _generation_for_chapter(compiled, ACTIVE_CH1_UID)

    assert ("split_prompt_bundle", ACTIVE_BUNDLE_REVISION) in profile.sources
    assert set(profile.payload["promptRoles"]) == {
        "dialogue",
        "assessment",
        "finalDialogue",
        "compilerOptions",
        "replySuggestions",
    }
    assert profile.payload["promptRoles"]["dialogue"]["promptVersion"]
    assert profile.payload["promptRoles"]["dialogue"]["responseSchemaVersion"]
    assert profile.payload["promptRoles"]["dialogue"]["contract"]
    assert profile.payload["promptRoles"]["assessment"]["relationshipRuleSetVersion"]


def test_prompt_role_contract_change_changes_its_generation_payload_hash(
    tmp_path: Path,
) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    bundle_path = data_dir / "split_prompt_bundles" / f"{ACTIVE_BUNDLE_REVISION}.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["dialogue"]["contract"] += "\n계약 변경"
    bundle_path.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    changed = _compile(data_dir)
    baseline_profile = _generation_for_chapter(baseline, ACTIVE_CH1_UID)
    changed_profile = _generation_for_chapter(changed, ACTIVE_CH1_UID)

    assert changed_profile.revision == baseline_profile.revision
    assert changed_profile.payload_hash != baseline_profile.payload_hash


def test_json_formatting_does_not_change_aggregate_identity(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    baseline = _compile(data_dir)
    persona_path = data_dir / "personas" / f"{ACTIVE_PERSONA_REVISION}.json"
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
    persona_path = data_dir / "personas" / f"{ACTIVE_PERSONA_REVISION}.json"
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
    quest_path = data_dir / "quests" / f"{ACTIVE_QUEST_REVISION}.json"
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
    old_path = data_dir / "personas" / f"{ACTIVE_PERSONA_REVISION}.json"
    payload = json.loads(old_path.read_text(encoding="utf-8"))
    payload["revision"] = "lee-seoyeon-r999"
    new_path = old_path.with_name("lee-seoyeon-r999.json")
    new_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    quest_path = data_dir / "quests" / f"{ACTIVE_QUEST_REVISION}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["personaRevision"] = "lee-seoyeon-r999"
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    renamed = _compile(data_dir)

    assert renamed.character(ACTIVE_CHARACTER_UID).revision != (
        baseline.character(ACTIVE_CHARACTER_UID).revision
    )
    assert renamed.character(ACTIVE_CHARACTER_UID).payload_hash != (
        baseline.character(ACTIVE_CHARACTER_UID).payload_hash
    )


def test_rejects_a_historical_chapter_uid_reassigned_to_another_owner(
    tmp_path: Path,
) -> None:
    data_dir = _copy_data(tmp_path)
    quest_path = data_dir / "quests" / "lee-haeun-quest-v4.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["chapters"][0]["chapterUid"] = str(ACTIVE_CH1_UID)
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(AggregateCompileError, match="chapter owner changed"):
        _compile(data_dir)


def test_compiler_uses_the_validated_loaded_tree_snapshot(tmp_path: Path) -> None:
    data_dir = _copy_data(tmp_path)
    tree = load_data_tree(data_dir)
    compiler = AggregateCompiler(data_dir)
    baseline = compiler.compile(tree, GenerationModelConfigSelection.defaults())
    quest_path = data_dir / "quests" / f"{ACTIVE_QUEST_REVISION}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["characterSlug"] = "changed-after-tree-load"
    quest_path.write_text(json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    compiled_from_snapshot = compiler.compile(tree, GenerationModelConfigSelection.defaults())

    assert compiled_from_snapshot.manifest_hash == baseline.manifest_hash
    assert compiled_from_snapshot.character(ACTIVE_CHARACTER_UID).character_slug == (
        baseline.character(ACTIVE_CHARACTER_UID).character_slug
    )
