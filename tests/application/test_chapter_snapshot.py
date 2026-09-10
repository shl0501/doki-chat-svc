import pytest

from relationship_quest_chat.domain.chapter.snapshot import (
    ChapterSnapshotError,
    initial_snapshot,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from tests.support.content import ARCHIVED_HAN_QUEST_REVISION, chapter_contract


def _empty_assets(chapter_key: str = "FIRST_MEETING_CAFE") -> ChapterPromptAssets:
    return ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_key=chapter_key,
        scene_facts=(),
        relationship_canon=(),
        activity_candidates=(),
    )


def test_initial_snapshot_allows_implicit_stranger_for_first_meeting() -> None:
    snap = initial_snapshot(
        "run_1",
        contract=chapter_contract(),
        assets=_empty_assets(),
    )
    assert snap.run_id == "run_1"
    assert snap.template.chapter_key == "FIRST_MEETING_CAFE"
    assert snap.assessed_through_turn == 0
    assert snap.dialogue_turns == ()


def test_initial_snapshot_rejects_missing_state_when_entry_is_not_stranger() -> None:
    assets = ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_key="FIRST_DATE_MUSICAL",
        scene_facts=(),
        relationship_canon=("x",),
        activity_candidates=(),
    )
    with pytest.raises(ChapterSnapshotError, match="explicit initial_state"):
        initial_snapshot(
            "run_2",
            contract=chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL"),
            assets=assets,
        )


