"""챕터 정의의 공략도 게이트 슬롯 파서 (SDD 09 §5).

runtime.gate.affinity는 선택 필드다. 없으면 None이고, 있으면 다섯 카테고리 전부·범위 안의
가중치·아는 rulesVersion이어야 한다. 위반은 다른 gate 필드와 같은 ChapterDefinitionError다.
"""

from __future__ import annotations

import json
from dataclasses import fields as dataclass_fields
from typing import Any

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinitionError,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.relationship.affinity import AFFINITY_RULES_V1, AffinityCategory
from tests.support.paths import DATA_DIR

_REVISION = "park-sera-date-hotel-lounge-v11"


def _payload() -> dict[str, Any]:
    return json.loads(
        (DATA_DIR / "chapter_definitions" / f"{_REVISION}.json").read_text(encoding="utf-8")
    )


def _affinity(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "target": 50,
        "categoryWeights": {
            "INTEREST": 12_000,
            "CARE": 10_000,
            "CHARM": 10_000,
            "SINCERITY": 10_000,
            "CERTAINTY": 8_000,
        },
        "rulesVersion": AFFINITY_RULES_V1,
    }
    payload.update(overrides)
    return payload


def _parse_with_affinity(affinity: dict[str, Any]):
    payload = _payload()
    payload["runtime"]["gate"]["affinity"] = affinity
    return parse_chapter_definition(_REVISION, payload, "digest")


def test_gate_without_affinity_parses_to_none() -> None:
    """발행된 정의에는 아직 affinity가 없다 — 슬롯은 비고 계약도 비어 있어야 한다."""
    definition = parse_chapter_definition(_REVISION, _payload(), "digest")

    assert definition.gate is not None
    assert definition.gate.affinity is None
    assert definition.to_contract(starting_relationship_canon=()).gate_table.affinity is None


def test_gate_affinity_parses_into_the_contract() -> None:
    """가중치는 카테고리 enum으로 들어가고, 레거시 4/2 필드가 함께 있어도 거절하지 않는다."""
    definition = _parse_with_affinity(_affinity())

    gate = definition.to_contract(starting_relationship_canon=()).gate_table
    assert gate.affinity is not None
    assert gate.affinity.target == 50
    assert gate.affinity.rules_version == AFFINITY_RULES_V1
    assert gate.affinity.category_weights[AffinityCategory.INTEREST] == 12_000
    assert gate.affinity.category_weights[AffinityCategory.CERTAINTY] == 8_000
    # affinity가 판정을 대신해도 진단용 레거시 임계값은 정의에 남을 수 있다(§5).
    assert gate.min_positive_meaningful == 4
    assert gate.min_distinct_reasons == 2


def test_affinity_missing_category_is_a_definition_error() -> None:
    weights = _affinity()["categoryWeights"]
    del weights["CERTAINTY"]

    with pytest.raises(ChapterDefinitionError, match="runtime.gate.affinity.categoryWeights"):
        _parse_with_affinity(_affinity(categoryWeights=weights))


def test_affinity_weight_out_of_range_is_a_definition_error() -> None:
    weights = _affinity()["categoryWeights"] | {"CHARM": 20_000}

    with pytest.raises(ChapterDefinitionError, match="runtime.gate.affinity"):
        _parse_with_affinity(_affinity(categoryWeights=weights))


def test_affinity_unknown_rules_version_is_a_definition_error() -> None:
    with pytest.raises(ChapterDefinitionError, match="runtime.gate.affinity.rulesVersion"):
        _parse_with_affinity(_affinity(rulesVersion="affinity-rules-v9"))


def test_affinity_with_required_reason_code_is_a_definition_error() -> None:
    """공략도 점수가 흡수하는 것은 개수 임계값 둘뿐이다 — 필수 코드는 아니다(SDD 09 §5).

    점수 판정은 requiredReasonCode를 읽지 않으므로 둘을 함께 저작하면 필수 코드가 조용히
    사라진다. 정산에서 무시하는 대신 저작 시점에 거절해서 그 조합 자체를 없앤다.
    """
    payload = _payload()
    payload["runtime"]["gate"]["requiredReasonCode"] = "THOUGHTFUL_SELF_DISCLOSURE"
    payload["runtime"]["gate"]["affinity"] = _affinity()

    with pytest.raises(ChapterDefinitionError, match="requiredReasonCode"):
        parse_chapter_definition(_REVISION, payload, "digest")


def test_empty_initial_state_parses_and_carries_no_axes() -> None:
    """활성 정의의 새 모양. 축 없는 initialState는 빈 객체다."""

    payload = _payload()
    payload["runtime"]["initialState"] = {}

    definition = parse_chapter_definition(_REVISION, payload, "digest")

    state = definition.initial_state
    assert state.stage is definition.entry_stage
    assert not any(
        field.name in {"familiarity", "trust", "comfort", "attraction"}
        for field in dataclass_fields(state)
    )


def test_archive_initial_state_with_all_four_axes_still_parses() -> None:
    """아카이브 정의는 바이트 동일하게 남는다 — 네 축이 온전히 있으면 그대로 읽는다."""

    definition = parse_chapter_definition(_REVISION, _payload(), "digest")

    # 값은 버린다. 상태에 들어갈 자리가 없다 — 파서가 거부하지 않는 이유는 아카이브
    # 정의를 다시 발행하지 않기 위해서다.
    assert definition.initial_state.stage is definition.entry_stage


def test_partial_initial_state_axes_are_a_definition_error() -> None:
    """넷 다 있거나 하나도 없거나다. 부분 집합은 오타로만 태어난다."""

    payload = _payload()
    payload["runtime"]["initialState"] = {"familiarity": 55, "trust": 50}

    with pytest.raises(ChapterDefinitionError, match="runtime.initialState"):
        parse_chapter_definition(_REVISION, payload, "digest")


def test_unknown_initial_state_field_is_a_definition_error() -> None:
    """축이 빠진 자리에 다른 키가 들어오면 여전히 거절한다."""

    payload = _payload()
    payload["runtime"]["initialState"] = {"warmth": 55}

    with pytest.raises(ChapterDefinitionError, match="runtime.initialState"):
        parse_chapter_definition(_REVISION, payload, "digest")
