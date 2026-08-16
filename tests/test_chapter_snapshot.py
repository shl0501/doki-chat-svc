import pytest

from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.snapshot import (
    ChapterSnapshotError,
    initial_snapshot,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets


def _empty_assets(chapter_id: str = "FIRST_MEETING_CAFE") -> ChapterPromptAssets:
    return ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_id=chapter_id,
        scene_facts=(),
        relationship_canon=(),
        activity_candidates=(),
    )


def test_initial_snapshot_allows_implicit_stranger_for_first_meeting() -> None:
    snap = initial_snapshot(
        "run_1",
        contract=first_meeting_contract(),
        assets=_empty_assets(),
    )
    assert snap.run_id == "run_1"
    assert snap.assessed_through_turn == 0
    assert snap.dialogue_turns == ()


def test_initial_snapshot_rejects_missing_state_when_entry_is_not_stranger() -> None:
    assets = ChapterPromptAssets(
        chapter_asset_id="test",
        chapter_id="FIRST_DATE_MUSICAL",
        scene_facts=(),
        relationship_canon=("x",),
        activity_candidates=(),
    )
    with pytest.raises(ChapterSnapshotError, match="explicit initial_state"):
        initial_snapshot(
            "run_2",
            contract=first_date_contract(assets=assets),
            assets=assets,
        )


def test_chapter_snapshot_alias() -> None:
    from relationship_quest_chat.domain.chapter.snapshot import (
        ChapterSnapshot,
        SplitChapterSnapshot,
    )

    assert SplitChapterSnapshot is ChapterSnapshot


def test_chapter_runtime_alias() -> None:
    from relationship_quest_chat.application.chapter_runtime import (
        ChapterRuntime,
        ChapterRuntimeViolation,
    )
    from relationship_quest_chat.application.split_runtime import (
        SplitChapterRuntime,
        SplitRuntimeViolation,
    )

    assert SplitChapterRuntime is ChapterRuntime
    assert SplitRuntimeViolation is ChapterRuntimeViolation
