from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.character_pack import (
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)

TEMPLATE_ROOT = Path(__file__).parents[1] / "docs" / "character-authoring" / "r5-templates"


def test_complete_pack_template_inventory_is_fixed() -> None:
    expected = {
        "personas/authoring-template-r1.json",
        "relationship-profiles/authoring-template-chapter-1-r1.json",
        "relationship-profiles/authoring-template-chapter-2-r1.json",
        "relationship-profiles/authoring-template-chapter-3-r1.json",
        "chapters/authoring-template-chapter-1-r1.json",
        "chapters/authoring-template-chapter-2-r1.json",
        "chapters/authoring-template-chapter-3-r1.json",
        "chapter-definitions/authoring-template-chapter-1-r1.json",
        "chapter-definitions/authoring-template-chapter-2-r1.json",
        "chapter-definitions/authoring-template-chapter-3-r1.json",
        "quests/authoring-template-r1.json",
    }
    assert expected == {
        str(path.relative_to(TEMPLATE_ROOT)) for path in TEMPLATE_ROOT.rglob("*.json")
    }


def test_pack_template_contains_no_copied_shared_definitions() -> None:
    copied_shared_definitions = {
        str(path.relative_to(TEMPLATE_ROOT))
        for directory in ("split_prompt_bundles", "prompt_frames", "models")
        for path in (TEMPLATE_ROOT / directory).rglob("*.json")
    }

    assert copied_shared_definitions == set()


def test_materialized_pack_is_marker_free_and_resolves_shared_frame(tmp_path: Path) -> None:
    from tests.support.character_pack_template import (
        TemplateCharacterIds,
        materialize_character_pack_template,
    )

    ids = TemplateCharacterIds(
        character_id="template-test-character",
        persona_revision="template-test-persona-r1",
        quest_revision="template-test-quest-r1",
        chapter_ids=(
            "TEMPLATE_TEST_CHAPTER_ONE",
            "TEMPLATE_TEST_CHAPTER_TWO",
            "TEMPLATE_TEST_CHAPTER_THREE",
        ),
        profile_revisions=(
            "template-test-profile-one-r1",
            "template-test-profile-two-r1",
            "template-test-profile-three-r1",
        ),
        chapter_definition_revisions=(
            "template-test-definition-one-r1",
            "template-test-definition-two-r1",
            "template-test-definition-three-r1",
        ),
        chapter_asset_revisions=(
            "template-test-asset-one-r1",
            "template-test-asset-two-r1",
            "template-test-asset-three-r1",
        ),
    )

    data_root = materialize_character_pack_template(tmp_path, ids=ids)
    rendered = "\n".join(
        path.read_text(encoding="utf-8")
        for path in data_root.rglob("*.json")
        if "template-test" in path.name
    )
    assert "[교체 필수]" not in rendered
    assert "replace_" not in rendered
    assert "authoring-template" not in rendered

    tree = load_data_tree(data_root)
    validate_tree(tree)
    source = FileContentSource(data_root)
    frame_revision = active_shared_prompt_frame_revision(source)

    closure = resolve_character_pack(source, ids.quest_revision, frame_revision)

    assert closure.character_id == ids.character_id
    assert closure.chapter_ids == ids.chapter_ids
    assert closure.prompt_frame_revision == "split-frame-r5-v8"
