"""Ch2 `SHOW_BEGINS` beat-resolution boundary tests (C2 review carry #1 and #2).

These two moved out of `packages/relationship-quest-eval/tests/test_first_date_replay.py`
during the 2026-08-17 evaluation package split fix wave (F1c): they only exercise
`ChapterRuntime.resolve_beat` against a fixed `first_date_contract()` — no Golden
dataset, no evaluation package — so they belong in the deploy gate alongside the rest
of the serving-only chapter runtime tests.
"""

from dataclasses import replace

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.application.chapter_runtime import (
    BEAT_VARIANT_WITH_SELECTION,
    ChapterRuntime,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventRecord,
)

_ASSETS = load_chapter_assets("FIRST_DATE_MUSICAL")
_CONTRACT = first_date_contract(assets=_ASSETS)


def test_beat_boundary_turn_four_option_selected_is_included_in_selection_window() -> None:
    """C2 review carry #1 (window boundary inclusion): `selection_window_last_turn == 4`
    is inclusive. C2's own beat tests only cover an interior turn (2, WITH_SELECTION) and
    a turn outside the window (5, ignored) — this closes the boundary gap by projecting
    `OPTION_SELECTED` exactly at turn 4 and proving it still resolves WITH_SELECTION."""
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "replay-beat-boundary",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=RelationshipState(stage=_CONTRACT.entry_stage),
    )
    for turn_no in range(1, 5):
        if turn_no == 4:
            user_message = "저는 유리 도시가 더 끌려요"
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence="유리 도시가 더 끌려요",
                        candidate_id="glass-city",
                    ),
                ),
            )
        else:
            user_message = f"사용자 발화 {turn_no}"
            assessment = TurnAssessment()
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )

    resolved = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = resolved.beat_resolution("SHOW_BEGINS")

    assert resolution is not None
    assert resolution.variant == BEAT_VARIANT_WITH_SELECTION
    assert resolution.todays_activity.candidate_id == "glass-city"


def test_beat_resolution_ignores_new_option_selected_for_a_different_candidate() -> None:
    """C2 review carry #2 (소급 금지 강화): once `SHOW_BEGINS` is pinned to one candidate,
    a *new* `OPTION_SELECTED` for a *different* candidate appearing in the topic ledger
    afterward must not change the already-pinned resolution — not merely re-calling
    `resolve_beat` unchanged (C2's own idempotency assertion), but the ledger itself
    gaining a later, contradicting record."""
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "replay-beat-retro",
        contract=_CONTRACT,
        assets=_ASSETS,
        initial_state=RelationshipState(stage=_CONTRACT.entry_stage),
    )
    for turn_no in range(1, 5):
        if turn_no == 2:
            user_message = "달빛 도서관이 좋아요"
            assessment = TurnAssessment(
                topic_event_candidates=(
                    TopicEventCandidate(
                        activity=TopicActivity.MUSICAL,
                        kind=TopicEventKind.OPTION_SELECTED,
                        actor=TopicActor.USER,
                        evidence="달빛 도서관이 좋아요",
                        candidate_id="moonlight-library",
                    ),
                ),
            )
        else:
            user_message = f"사용자 발화 {turn_no}"
            assessment = TurnAssessment()
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=f"캐릭터 대사 {turn_no}",
        )
        snapshot = runtime.submit_assessment(
            snapshot, turn_no=turn_no, assessment=assessment
        )

    pinned = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    resolution = pinned.beat_resolution("SHOW_BEGINS")
    assert resolution is not None
    assert resolution.todays_activity.candidate_id == "moonlight-library"

    # A late-arriving, *different* selection appended to the topic ledger after the beat
    # was already pinned (turn 3, still inside the window).
    late_ledger = replace(
        pinned.topic_ledger,
        records=(
            *pinned.topic_ledger.records,
            TopicEventRecord(
                run_id=pinned.run_id,
                turn_no=3,
                rule_set_version=pinned.topic_ledger.rule_set_version,
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시로 바꿀래요",
                source_message_digest="late-digest",
                candidate_id="glass-city",
            ),
        ),
    )
    mutated = replace(pinned, topic_ledger=late_ledger)

    reresolved = runtime.resolve_beat(mutated, beat_id="SHOW_BEGINS")
    reresolution = reresolved.beat_resolution("SHOW_BEGINS")

    assert reresolved is mutated
    assert reresolution is not None
    assert reresolution.todays_activity.candidate_id == "moonlight-library"
    assert reresolution.variant == BEAT_VARIANT_WITH_SELECTION
