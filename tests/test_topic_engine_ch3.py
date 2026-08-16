"""Ch3 (`SOME_DATE_YAJANG`) topic event: `CHARACTER/VULNERABILITY_DISCLOSED`.

Ch3's settlement prerequisite is the character actually showing a weak side — a fear, a
tiredness she does not usually admit, a night she fell apart. It is modeled as one more
`TopicEventKind`, exactly like ch2's `AFFECTION_DISCLOSED`: the engine's existing
non-`OPTION_SELECTED` branch (CHARACTER-only actor, evidence grounded in
`character_dialogue`) applies with no engine change.

Side effect recorded deliberately: `TURN_ASSESSMENT_JSON_SCHEMA` and
`FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA` build their `kind` enum from `TopicEventKind`,
so ch1's and ch2's provider schemas each gain this one extra allowed value. That is the
same permissive widening `AFFECTION_DISCLOSED` caused when ch2 landed — neither chapter's
prompt mentions the kind, so neither can produce it in practice.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import some_date_contract
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.topic.engine import (
    TopicEventEngine,
    TopicEventRuleViolation,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventLedger,
)


def test_vulnerability_disclosed_is_character_only() -> None:
    """The user opening up about themselves is a relationship *impact*
    (`THOUGHTFUL_SELF_DISCLOSURE`), never this topic event — the chapter prerequisite is
    specifically the character's own disclosure."""
    engine = TopicEventEngine()

    with pytest.raises(TopicEventRuleViolation):
        engine.apply(
            run_id="run-ch3",
            turn_no=1,
            ledger=TopicEventLedger(run_id="run-ch3"),
            candidates=(
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                    actor=TopicActor.USER,
                    evidence="약한 얘기",
                ),
            ),
            character_dialogue="저도 무너지는 날이 있어요. 약한 얘기지만요.",
            user_message="괜찮아요?",
        )


def test_vulnerability_disclosed_requires_character_dialogue_grounding() -> None:
    engine = TopicEventEngine()

    with pytest.raises(TopicEventRuleViolation, match="substring"):
        engine.apply(
            run_id="run-ch3",
            turn_no=1,
            ledger=TopicEventLedger(run_id="run-ch3"),
            candidates=(
                TopicEventCandidate(
                    activity=TopicActivity.MUSICAL,
                    kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                    actor=TopicActor.CHARACTER,
                    evidence="한 번도 말한 적 없는 얘기인데",
                ),
            ),
            character_dialogue="오늘 밤공기가 좋네요.",
            user_message="그러게요.",
        )


def test_vulnerability_disclosed_is_recorded_from_character_dialogue() -> None:
    engine = TopicEventEngine()

    result = engine.apply(
        run_id="run-ch3",
        turn_no=1,
        ledger=TopicEventLedger(run_id="run-ch3"),
        candidates=(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                actor=TopicActor.CHARACTER,
                evidence="사실 요즘은 자는 게 제일 무서워요",
            ),
        ),
        character_dialogue=(
            "사실 요즘은 자는 게 제일 무서워요. 눈 감으면 마감 생각만 나서요."
        ),
        user_message="요즘 진짜로는 어때요?",
    )

    assert result.processed_turns == 1
    assert len(result.records) == 1
    record = result.records[0]
    assert record.kind is TopicEventKind.VULNERABILITY_DISCLOSED
    assert record.actor is TopicActor.CHARACTER
    assert record.candidate_id is None

    # Ch2's `AFFECTION_DISCLOSED` companion assertion, retargeted at ch3's gate: the
    # kind-only prerequisite (`prerequisite_activity is None`) is satisfied by it.
    gate = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")).gate_table
    assert gate.prerequisite_kind is TopicEventKind.VULNERABILITY_DISCLOSED
    assert gate.prerequisite_activity is None
    assert ChapterSettlementJudge._prerequisite_satisfied(gate, result) is True


def test_ch3_prerequisite_is_unsatisfied_without_a_vulnerability_record() -> None:
    """Isolation companion: neither an empty ledger nor a ch1/ch2 disclosure of a
    *different* kind clears ch3's gate."""
    gate = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")).gate_table
    empty = TopicEventLedger(run_id="run-ch3", processed_turns=3, records=())
    assert ChapterSettlementJudge._prerequisite_satisfied(gate, empty) is False

    other_kind = TopicEventEngine().apply(
        run_id="run-ch3",
        turn_no=1,
        ledger=TopicEventLedger(run_id="run-ch3"),
        candidates=(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.AFFECTION_DISCLOSED,
                actor=TopicActor.CHARACTER,
                evidence="같이 있으면 좋아요",
            ),
        ),
        character_dialogue="이렇게 같이 있으면 좋아요.",
        user_message="오늘 좋네요.",
    )
    assert ChapterSettlementJudge._prerequisite_satisfied(gate, other_kind) is False
