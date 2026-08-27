"""pointer-현행 챕터의 서빙 wire는 fixture와 byte-동일해야 한다.

불일치 = wire가 바뀌었다는 뜻이다. 의도한 변경이면
`uv run python scripts/freeze_served_wire.py`로 fixture를 다시 쓰고 diff를 PR에 포함한다.
"""

from __future__ import annotations

import json

import pytest

from tests.support.served_wire import (
    FIXTURE_PATH,
    legacy_json_probe_for_entry_stage,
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


def test_legacy_json_probe_is_defined_per_entry_stage_not_per_chapter() -> None:
    """활성 챕터에는 대응되는 과거 legacy JSON bundle이 없다.

    그러므로 probe는 챕터별 과거 revision이 아니라 entry stage별 호환성 경로로 정의되어야
    하고, 같은 entry stage를 공유하는 챕터들은 동일한 probe revision 쌍을 사용해야 한다.
    """

    probes_by_stage: dict[str, tuple[str, str]] = {}
    for character_id, chapter_id in served_chapters():
        stage, probe = legacy_json_probe_for_entry_stage(character_id, chapter_id)
        assert probe == probes_by_stage.setdefault(stage, probe)
    assert probes_by_stage == {
        "STRANGER": ("first-meeting-generic-r5-v7", "first-meeting-cafe-han-musical-v6"),
        "ACQUAINTANCE": ("first-date-musical-r5-v6", "first-date-musical-v6"),
        "FLIRTING": ("some-date-yajang-r5-v6", "some-date-yajang-v6"),
    }


@pytest.mark.parametrize("character_id,chapter_id", served_chapters())
def test_served_wire_matches_fixture(character_id: str, chapter_id: str) -> None:
    actual = served_wire_hashes(character_id, chapter_id)
    expected = _fixture()[f"{character_id}/{chapter_id}"]
    assert actual == expected, (
        "served wire changed; if intended run `uv run python scripts/freeze_served_wire.py`"
    )
