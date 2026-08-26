"""pointer-현행 챕터의 서빙 wire는 fixture와 byte-동일해야 한다.

불일치 = wire가 바뀌었다는 뜻이다. 의도한 변경이면
`uv run python scripts/freeze_served_wire.py`로 fixture를 다시 쓰고 diff를 PR에 포함한다.
"""

from __future__ import annotations

import json

import pytest

from tests.support.served_wire import (
    FIXTURE_PATH,
    served_chapters,
    served_wire_hashes,
)

_EXPECTED_WIRE_FIELDS = {
    "activeTextDialogueRequestCount",
    "activeTextRepairRequestCount",
    "assessment",
    "dialogue",
    "final",
    "legacyJsonRepair",
    "userFinalMessage",
}


def _fixture() -> dict[str, dict[str, str | int]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_fixture_covers_exactly_the_served_chapters() -> None:
    expected = {f"{c}/{ch}" for c, ch in served_chapters()}
    assert set(_fixture()) == expected


def test_fixture_distinguishes_active_text_no_repair_from_legacy_json_repair() -> None:
    for wire in _fixture().values():
        assert set(wire) == _EXPECTED_WIRE_FIELDS
        assert wire["activeTextDialogueRequestCount"] == 1
        assert wire["activeTextRepairRequestCount"] == 0
        legacy_json_repair = wire["legacyJsonRepair"]
        assert isinstance(legacy_json_repair, str)
        assert len(legacy_json_repair) == 64


@pytest.mark.parametrize("character_id,chapter_id", served_chapters())
def test_served_wire_matches_fixture(character_id: str, chapter_id: str) -> None:
    actual = served_wire_hashes(character_id, chapter_id)
    expected = _fixture()[f"{character_id}/{chapter_id}"]
    assert actual == expected, (
        "served wire changed; if intended run `uv run python scripts/freeze_served_wire.py`"
    )
