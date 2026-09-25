from __future__ import annotations

from pathlib import Path
from uuid import UUID

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.character_pack import (
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from tests.support.content import active_frame_revision
from tests.support.paths import DOCS_DIR

TEMPLATE_ROOT = DOCS_DIR / "character-authoring" / "r5-templates"


def test_complete_pack_template_inventory_is_fixed() -> None:
    expected = {
        "personas/authoring-template-r1.json",
        "relationship-profiles/authoring-template-chapter-1-r1.json",
        "relationship-profiles/authoring-template-chapter-2-r1.json",
        "relationship-profiles/authoring-template-chapter-3-r1.json",
        "relationship-profiles/authoring-template-chapter-1-r2.json",
        "relationship-profiles/authoring-template-chapter-2-r2.json",
        "relationship-profiles/authoring-template-chapter-3-r2.json",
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


def test_generation_contract_card_preserves_live_authoring_guardrails() -> None:
    card = (TEMPLATE_ROOT / "generation-contract-card-template.md").read_text(encoding="utf-8")

    required_rules = (
        "1~2문장",
        "설명이 필요하면 3문장",
        "4문장",
        "400자",
        "하한을 채우지 않는다",
        "관계 단계가 올랐다는 이유만으로",
        "다음 데이트를 먼저 제안하거나 확정하지 않는다",
        "원형 캐릭터 이름",
        "생성 계약 위반",
        "정산 증거 부족",
        "선행 챕터 실패",
    )

    assert all(rule in card for rule in required_rules)


def test_persona_and_profiles_carry_generation_contract_hints() -> None:
    rendered = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            TEMPLATE_ROOT / "personas" / "authoring-template-r1.json",
            TEMPLATE_ROOT / "relationship-profiles" / "authoring-template-chapter-1-r1.json",
            TEMPLATE_ROOT / "relationship-profiles" / "authoring-template-chapter-2-r1.json",
            TEMPLATE_ROOT / "relationship-profiles" / "authoring-template-chapter-3-r1.json",
        )
    )

    assert "기본 1~3문장" in rendered
    assert "관계 단계 상승만으로 말높임을 바꾸지 않는다" in rendered
    assert "다음 만남은 사용자가 제안해야" in rendered
    assert "다음 데이트나 상호 호감은 사용자가 먼저 확인해야" in rendered
    assert "사용자보다 먼저 고백의 수락·거절" in rendered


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
        character_uid=UUID("60000000-0000-4000-8000-000000000001"),
        chapter_uids=(
            UUID("60000000-0000-4000-8000-000000000101"),
            UUID("60000000-0000-4000-8000-000000000102"),
            UUID("60000000-0000-4000-8000-000000000103"),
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

    assert closure.character_uid == ids.character_uid
    assert closure.chapter_uids == ids.chapter_uids
    assert closure.prompt_frame_revision == active_frame_revision()
