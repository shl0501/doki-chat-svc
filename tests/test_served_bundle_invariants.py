"""발행(pointer-현행) 번들의 불변식 — revision 이름을 박지 않고 pointer에서 파생한다.

번들 `assessment.contract`가 서빙 SSOT다. 파이썬 렌더와의 byte-일치는 더 이상 요구하지 않는다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.content_contracts import chapter_content
from tests.support.served_wire import served_chapters


@pytest.mark.parametrize("character_id,chapter_id", served_chapters())
def test_served_bundle_invariants(character_id: str, chapter_id: str) -> None:
    content = chapter_content(character_id, chapter_id)
    bundle = content.prompt_bundle
    assert bundle.schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2
    assert bundle.frame_revision == content.prompt_frame.revision
    assert bundle.assessor_vocabulary == "v3"
    expected_rule_set_version = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY["v3"]
    assert bundle.assessment.relationship_rule_set_version == expected_rule_set_version
    assert bundle.assessment.prompt_version.endswith("-turn-assessor-r5-v2")
    assert bundle.assessment.response_schema_version == "turn-assessment-v1"
    rules = RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)
    codes = {rule.code for rule in rules.reason_rules}
    assert {code for code in codes if code not in bundle.assessment.contract} == set()
