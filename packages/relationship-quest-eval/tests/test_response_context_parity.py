from __future__ import annotations

import pytest
from relationship_quest_chat.application.run_support import response_context
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FinalSettlementDecision,
    FinalSettlementMetrics,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct


def _fake_settlement(required_character_act: ObjectiveAct) -> FinalSettlementDecision:
    outcome = {
        ObjectiveAct.ACCEPT: ChapterOutcome.PASS,
        ObjectiveAct.ACCEPT_WITH_CONDITION: ChapterOutcome.PASS,
        ObjectiveAct.DEFER: ChapterOutcome.HOLD,
        ObjectiveAct.DECLINE: ChapterOutcome.FAIL,
    }[required_character_act]
    metrics = FinalSettlementMetrics(
        positive_meaningful_turns=4,
        distinct_positive_reasons=("RESPECTFUL_CURIOSITY", "THOUGHTFUL_SELF_DISCLOSURE"),
        prerequisite_disclosed=True,
        terminal_blockers=(),
        proposal_present=True,
        assessed_through_turn=4,
        settlement_cutoff_turn=4,
        evidence_ledger_digest="digest",
        topic_ledger_digest="digest",
    )
    return FinalSettlementDecision(
        outcome=outcome,
        required_character_act=required_character_act,
        reason_codes=("SOME_REASON_CODE",),
        metrics=metrics,
        completion_action=ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        target_stage=None,
        next_chapter_id=None,
        rule_set_version="test-rule-set",
        metric_catalog_version="test-metric-catalog",
        digest="digest",
    )


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT_WITH_CONDITION, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch1(act: ObjectiveAct) -> None:
    """`response_context("FIRST_MEETING_CAFE", ...)` must be byte-identical to
    `evaluation.split_chapter_live._response_context` — the evaluation module is
    imported here, in a test, only; `poc_api` runtime code must never import it."""
    from relationship_quest_eval.split_chapter_live import (
        _response_context as ch1_evaluation_response_context,
    )

    settlement = _fake_settlement(act)

    assert response_context(
        "FIRST_MEETING_CAFE", settlement
    ) == ch1_evaluation_response_context(settlement)


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch2(act: ObjectiveAct) -> None:
    """`response_context("FIRST_DATE_MUSICAL", ...)` must be byte-identical to
    ch2's own evaluation dict `_FIRST_DATE_RESPONSE_CONTEXTS`
    (`evaluation/first_date_chapter_live.py:61-73`), keyed ACCEPT/DEFER/DECLINE — not
    ch1's ACCEPT_WITH_CONDITION/DEFER/DECLINE dict, which has no ACCEPT entry even
    though ACCEPT is ch2's `pass_act` (`domain/chapter/contract.py:154`)."""
    from relationship_quest_eval.first_date_chapter_live import (
        _FIRST_DATE_RESPONSE_CONTEXTS,
    )

    settlement = _fake_settlement(act)

    assert response_context("FIRST_DATE_MUSICAL", settlement) == (
        _FIRST_DATE_RESPONSE_CONTEXTS[act]
    )


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch3(act: ObjectiveAct) -> None:
    """`response_context("SOME_DATE_YAJANG", ...)` must be byte-identical to
    ch3's own evaluation dict `_SOME_DATE_RESPONSE_CONTEXTS`
    (`evaluation/some_date_chapter_live.py:53-65`) — ch3 does NOT share ch2's dict;
    it has its own genuine (differently worded) source, confirmed by reading both
    modules directly."""
    from relationship_quest_eval.some_date_chapter_live import (
        _SOME_DATE_RESPONSE_CONTEXTS,
    )

    settlement = _fake_settlement(act)

    assert response_context("SOME_DATE_YAJANG", settlement) == (
        _SOME_DATE_RESPONSE_CONTEXTS[act]
    )
