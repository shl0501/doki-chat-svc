"""발행(pointer-현행) 번들의 불변식 — revision 이름을 박지 않고 pointer에서 파생한다.

번들 `assessment.contract`가 서빙 SSOT다. 파이썬 렌더와의 byte-일치는 더 이상 요구하지 않는다.
"""

from __future__ import annotations

import re

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2,
)
from relationship_quest_chat.domain.prompting.split import reason_axis_matrix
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
    # r5-v2 승격 이후로는 값이 고정이 아니다 — `bump --frame`이 assessor promptVersion을
    # 다음 revision으로 밀 수 있으므로(한 이름 = 한 wire), "r5-v2 이상으로 승격됐다"는
    # 의도만 고정한다.
    assert re.fullmatch(r".*-turn-assessor-r5-v\d+", bundle.assessment.prompt_version)
    assert bundle.assessment.response_schema_version == "turn-assessment-v1"
    rules = RelationshipRuleSet.for_version(bundle.assessment.relationship_rule_set_version)
    matrix = reason_axis_matrix(
        rules, intro=content.prompt_frame.assessment.reason_axis_matrix_intro
    )
    missing = {rule.code for rule in rules.reason_rules if rule.code not in matrix}
    assert missing == set()
