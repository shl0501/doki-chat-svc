"""발행 콘텐츠의 assessor 어휘 승격 상태.

pointer가 가리키는 두 캐릭터 팩의 챕터 6장은 전부 13코드 번들(assessorVocabulary v3,
relationship-rules-v2, r5-v2 prompt version)을 pin해야 하고, 한서윤 번들 본문은 컴파일러
v3 렌더와 byte-동일해야 한다(v2 번들이 v2 렌더와 동일했던 규약의 연장). 왕다경 번들은
`[TOPIC_EVIDENCE]`와 장면 예시만 다르므로 어휘 13코드 전부 포함으로 고정한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
)
from relationship_quest_chat.domain.prompting.split import _r5_assessor_contract
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

DATA = Path(__file__).resolve().parents[1] / "data"
SOURCE = FileContentSource(DATA)

PACKS = {
    "han-seoyun": ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"),
    "wang-dagyeong": (
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ),
}
EXPECTED_BUNDLES = {
    "FIRST_MEETING_CAFE": "first-meeting-generic-r5-v5",
    "FIRST_DATE_MUSICAL": "first-date-musical-r5-v4",
    "SOME_DATE_YAJANG": "some-date-yajang-r5-v4",
    "WANG_FIRST_MEETING_NIGHT_STORE": "wang-first-meeting-night-store-r3",
    "WANG_FIRST_DATE_PHOTO_BOOTH": "wang-first-date-photo-booth-r3",
    "WANG_SOME_DATE_POJANG": "wang-some-date-pojang-r3",
}
V2_CODES = {rule.code for rule in RelationshipRuleSet.v2().reason_rules}


def _all_bindings():
    for character_id, chapter_ids in PACKS.items():
        quest = quest_for_character(SOURCE, character_id)
        for chapter_id in chapter_ids:
            yield character_id, chapter_id, resolve_quest_chapter(SOURCE, quest, chapter_id)


def test_pointer_quests_are_the_promoted_revisions() -> None:
    assert quest_for_character(SOURCE, "han-seoyun").quest_revision == "han-seoyun-quest-v4"
    assert quest_for_character(SOURCE, "wang-dagyeong").quest_revision == "wang-dagyeong-quest-v5"


@pytest.mark.parametrize("character_id,chapter_id,content", list(_all_bindings()))
def test_every_served_chapter_pins_a_thirteen_code_bundle(character_id, chapter_id, content):
    bundle = content.prompt_bundle
    assert bundle.revision == EXPECTED_BUNDLES[chapter_id]
    assert bundle.assessor_vocabulary == "v3"
    assert bundle.assessment.relationship_rule_set_version == (
        RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY["v3"]
    )
    assert bundle.assessment.prompt_version.endswith("-turn-assessor-r5-v2")
    assert bundle.assessment.response_schema_version == "turn-assessment-v1"
    missing = {code for code in V2_CODES if code not in bundle.assessment.contract}
    assert missing == set()


@pytest.mark.parametrize(
    "chapter_id,policy_id",
    [
        ("FIRST_MEETING_CAFE", "first-meeting-v1"),
        ("FIRST_DATE_MUSICAL", "first-date-v1"),
        ("SOME_DATE_YAJANG", "some-date-v1"),
    ],
)
def test_han_bundle_contract_is_the_compiler_v3_render(chapter_id, policy_id):
    quest = quest_for_character(SOURCE, "han-seoyun")
    content = resolve_quest_chapter(SOURCE, quest, chapter_id)
    rendered, _ = _r5_assessor_contract(policy_id, load_chapter_assets(chapter_id), vocabulary="v3")
    assert content.prompt_bundle.assessment.contract == rendered


def test_data_tree_still_validates() -> None:
    validate_tree(load_data_tree(DATA))
