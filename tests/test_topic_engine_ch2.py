from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.topic.engine import TopicEventEngine, TopicEventRuleViolation
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventLedger,
)

_ALLOWED_CANDIDATE_IDS = frozenset({"moonlight-library", "glass-city"})


def test_option_selected_with_valid_candidate_id_is_recorded() -> None:
    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="ch2-run")
    candidate = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.OPTION_SELECTED,
        actor=TopicActor.USER,
        evidence="달빛 도서관 볼래요",
        candidate_id="moonlight-library",
    )

    result = engine.apply(
        run_id="ch2-run",
        turn_no=1,
        ledger=ledger,
        candidates=(candidate,),
        character_dialogue="달빛 도서관이랑 유리 도시 중에 어떤 걸 볼까요?",
        user_message="음, 저는 달빛 도서관 볼래요",
        allowed_candidate_ids=_ALLOWED_CANDIDATE_IDS,
    )

    assert result.processed_turns == 1
    assert len(result.records) == 1
    record = result.records[0]
    assert record.kind is TopicEventKind.OPTION_SELECTED
    assert record.actor is TopicActor.USER
    assert record.candidate_id == "moonlight-library"
    assert record.evidence == "달빛 도서관 볼래요"


def test_option_selected_with_candidate_id_outside_allowlist_is_not_recorded() -> None:
    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="ch2-run")
    candidate = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.OPTION_SELECTED,
        actor=TopicActor.USER,
        evidence="다른 공연 볼래요",
        candidate_id="off-menu-show",
    )

    result = engine.apply(
        run_id="ch2-run",
        turn_no=1,
        ledger=ledger,
        candidates=(candidate,),
        character_dialogue="달빛 도서관이랑 유리 도시 중에 어떤 걸 볼까요?",
        user_message="저는 다른 공연 볼래요",
        allowed_candidate_ids=_ALLOWED_CANDIDATE_IDS,
    )

    # The turn is still processed contiguously; the unresolved event is simply
    # dropped, not raised as an error.
    assert result.processed_turns == 1
    assert result.records == ()


def test_affection_disclosed_is_recorded_and_discovered_by_settlement_prerequisite() -> None:
    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="ch2-run")
    candidate = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.AFFECTION_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence="너랑 있으면 편안해",
    )

    result = engine.apply(
        run_id="ch2-run",
        turn_no=1,
        ledger=ledger,
        candidates=(candidate,),
        character_dialogue="사실 너랑 있으면 편안해서 좋아.",
    )

    assert len(result.records) == 1
    assert result.records[0].kind is TopicEventKind.AFFECTION_DISCLOSED

    gate = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")).gate_table
    assert ChapterSettlementJudge._prerequisite_satisfied(gate, result) is True


def test_option_selected_accepts_user_actor_but_preference_disclosed_still_rejects_it() -> None:
    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="ch2-run")

    accepted = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.OPTION_SELECTED,
        actor=TopicActor.USER,
        evidence="유리 도시 볼래요",
        candidate_id="glass-city",
    )
    accepted_result = engine.apply(
        run_id="ch2-run",
        turn_no=1,
        ledger=ledger,
        candidates=(accepted,),
        character_dialogue="달빛 도서관이랑 유리 도시 중에 어떤 걸 볼까요?",
        user_message="저는 유리 도시 볼래요",
        allowed_candidate_ids=_ALLOWED_CANDIDATE_IDS,
    )
    assert len(accepted_result.records) == 1
    assert accepted_result.records[0].actor is TopicActor.USER

    rejected = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.PREFERENCE_DISCLOSED,
        actor=TopicActor.USER,
        evidence="나도 뮤지컬 좋아해요",
    )
    with pytest.raises(TopicEventRuleViolation):
        engine.apply(
            run_id="ch2-run",
            turn_no=1,
            ledger=ledger,
            candidates=(rejected,),
            character_dialogue="나도 뮤지컬 좋아해",
            user_message="나도 뮤지컬 좋아해요",
        )


def test_affection_disclosed_rejects_user_actor() -> None:
    """C1 → C2 carry-forward: `AFFECTION_DISCLOSED` is CHARACTER-only, same as
    `PREFERENCE_DISCLOSED` — the user cannot author the prerequisite disclosure event."""
    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="ch2-run")
    candidate = TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.AFFECTION_DISCLOSED,
        actor=TopicActor.USER,
        evidence="저는 서윤씨가 좋아요",
    )

    with pytest.raises(TopicEventRuleViolation):
        engine.apply(
            run_id="ch2-run",
            turn_no=1,
            ledger=ledger,
            candidates=(candidate,),
            character_dialogue="오늘 즐거웠어요.",
            user_message="저는 서윤씨가 좋아요",
        )
