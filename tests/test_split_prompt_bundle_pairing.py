"""번들 파서는 assessorVocabulary와 relationshipRuleSetVersion의 짝을 강제한다.

v2 ⇔ relationship-rules-v1, v3 ⇔ relationship-rules-v2. 짝이 어긋난 번들은 파일 로드와
publish 양쪽에서 거절돼야 13코드 프롬프트가 8코드 validator와 조용히 짝지어지는 일이 없다.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY,
    SplitPromptBundleError,
    parse_split_prompt_bundle,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "split_prompt_bundles"
BASE_REVISION = "first-meeting-generic-r5-v3"


def _payload() -> dict:
    return json.loads((DATA / f"{BASE_REVISION}.json").read_text(encoding="utf-8"))


def test_pairing_table_is_the_documented_one() -> None:
    assert RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY == {
        "v2": "relationship-rules-v1",
        "v3": "relationship-rules-v2",
    }


def test_published_v2_bundle_still_parses() -> None:
    bundle = parse_split_prompt_bundle(BASE_REVISION, _payload(), "digest")
    assert bundle.assessor_vocabulary == "v2"
    assert bundle.assessment.relationship_rule_set_version == "relationship-rules-v1"


def test_v3_vocabulary_with_rules_v1_is_rejected() -> None:
    payload = copy.deepcopy(_payload())
    payload["compilerOptions"]["assessorVocabulary"] = "v3"
    with pytest.raises(SplitPromptBundleError, match="does not pair"):
        parse_split_prompt_bundle(BASE_REVISION, payload, "digest")


def test_v2_vocabulary_with_rules_v2_is_rejected() -> None:
    payload = copy.deepcopy(_payload())
    payload["assessment"]["relationshipRuleSetVersion"] = "relationship-rules-v2"
    with pytest.raises(SplitPromptBundleError, match="does not pair"):
        parse_split_prompt_bundle(BASE_REVISION, payload, "digest")


def test_v3_vocabulary_with_rules_v2_parses() -> None:
    payload = copy.deepcopy(_payload())
    payload["compilerOptions"]["assessorVocabulary"] = "v3"
    payload["assessment"]["relationshipRuleSetVersion"] = "relationship-rules-v2"
    bundle = parse_split_prompt_bundle(BASE_REVISION, payload, "digest")
    assert bundle.assessor_vocabulary == "v3"
    assert bundle.assessment.relationship_rule_set_version == "relationship-rules-v2"
