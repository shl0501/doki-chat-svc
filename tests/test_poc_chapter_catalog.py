import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.poc_api.chapters import CHAPTERS, chapter_spec

REPO = Path(__file__).resolve().parents[1]


def _pinned_initial(dataset_dir: str) -> dict:
    line = (REPO / "data" / "evaluation" / dataset_dir / "scenarios.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()[0]
    return json.loads(line)["initialRelationshipState"]


def test_catalog_has_three_chapters_with_contracts():
    assert set(CHAPTERS) == {
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    }
    for chapter_id, spec in CHAPTERS.items():
        assert spec.contract_factory().chapter_id == chapter_id


def test_ch2_initial_state_matches_pinned_golden():
    pinned = _pinned_initial("core-first-date-golden-v0.2.0")
    state = chapter_spec("FIRST_DATE_MUSICAL").initial_state
    assert state.stage is Stage.ACQUAINTANCE
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"], pinned["trust"], pinned["comfort"], pinned["attraction"]
    )


def test_ch3_initial_state_matches_pinned_golden():
    pinned = _pinned_initial("core-some-date-golden-v0.2.0")
    state = chapter_spec("SOME_DATE_YAJANG").initial_state
    assert state.stage is Stage.FLIRTING
    assert (state.familiarity, state.trust, state.comfort, state.attraction) == (
        pinned["familiarity"], pinned["trust"], pinned["comfort"], pinned["attraction"]
    )


def test_unknown_chapter_rejected():
    with pytest.raises(ValueError):
        chapter_spec("UNKNOWN")
