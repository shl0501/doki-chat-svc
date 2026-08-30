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
        contract=first_meeting_contract(),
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
            contract=first_date_contract(assets=assets),
            assets=assets,
        )


def test_split_runtime_aliases_are_gone() -> None:
    import importlib.util

    from relationship_quest_chat.application import chapter_runtime
    from relationship_quest_chat.domain.chapter import snapshot

    assert importlib.util.find_spec("relationship_quest_chat.application.split_runtime") is None
    for module, names in (
        (snapshot, ("SplitChapterSnapshot",)),
        (chapter_runtime, ("SplitChapterSnapshot", "SplitChapterRuntime", "SplitRuntimeViolation")),
    ):
        for name in names:
            assert not hasattr(module, name), name
            assert name not in module.__all__, name
