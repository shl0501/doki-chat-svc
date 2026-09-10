"""Compact append boundaries preserve the canonical domain transition checks."""

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.relationship.evidence import EvidenceAppendBoundary
from tests.support.free_chat_storage import free_chat_content, new_run


def test_evidence_boundary_matches_full_ledger_for_one_thousand_appends():
    repository = InMemoryChapterRunRepository()
    snapshot = new_run(repository, "boundary", free_chat_content(repository))
    runtime = ChapterRuntime()
    boundary = EvidenceAppendBoundary(run_id="boundary")
    for turn_no in range(1, 1001):
        snapshot = runtime.commit_dialogue(snapshot, user_message="hi", character_dialogue="hello")
        snapshot = runtime.submit_assessment(snapshot, turn_no=turn_no, assessment=TurnAssessment())
        record = snapshot.evidence_ledger.records[-1]
        boundary = boundary.append(record)
        assert boundary.record_count == len(snapshot.evidence_ledger.records)
        assert boundary.last_state_version == record.state_version_after
        assert boundary.rule_set_version == snapshot.evidence_ledger.rule_set_version
    with pytest.raises(ValueError, match="expected evidence turn"):
        boundary.append(record)


def test_topic_records_match_ledger_append():
    from relationship_quest_chat.domain.topic.engine import TopicEventEngine
    from relationship_quest_chat.domain.topic.models import TopicEventLedger
    from tests.support.run_scenarios import MUSICAL_LINE, musical_disclosure

    engine = TopicEventEngine()
    ledger = TopicEventLedger(run_id="topic")
    for turn_no in range(1, 11):
        kwargs = dict(
            run_id="topic",
            turn_no=turn_no,
            candidates=(musical_disclosure(),),
            character_dialogue=MUSICAL_LINE,
            user_message="hi",
        )
        records = engine.project_records(
            processed_turns=ledger.processed_turns,
            ledger_run_id=ledger.run_id,
            rule_set_version=ledger.rule_set_version,
            **kwargs,
        )
        after = engine.apply(ledger=ledger, **kwargs)
        assert after.records == (*ledger.records, *records)
        ledger = after


def test_objective_records_match_ledger_append():
    from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
    from relationship_quest_chat.domain.objective.models import (
        ObjectiveAct,
        ObjectiveActivity,
        ObjectiveActor,
        ObjectiveEventCandidate,
        ObjectiveEventLedger,
    )

    engine = ObjectiveEventEngine()
    ledger = ObjectiveEventLedger(run_id="objective")
    for turn_no in range(1, 11):
        candidate = ObjectiveEventCandidate(
            ObjectiveActivity.MUSICAL, ObjectiveAct.PROPOSE, ObjectiveActor.USER, "musical"
        )
        kwargs = dict(
            run_id="objective",
            turn_no=turn_no,
            candidates=(candidate,),
            character_dialogue="yes",
            user_message="musical",
        )
        records = engine.project_records(
            processed_turns=ledger.processed_turns,
            ledger_run_id=ledger.run_id,
            rule_set_version=ledger.rule_set_version,
            **kwargs,
        )
        after = engine.apply(ledger=ledger, **kwargs)
        assert after.records == (*ledger.records, *records)
        ledger = after


@pytest.mark.parametrize("turn_count", [1, 10, 100, 1000])
def test_compact_projection_matches_all_canonical_transition_records(turn_count):
    from relationship_quest_chat.domain.assessment_projection import (
        AssessmentProjectionState,
        project_assessed_turn,
    )
    from relationship_quest_chat.domain.relationship.models import Direction, RelationshipAxis
    from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
    from tests.support.proposals import impact
    from tests.support.run_scenarios import MUSICAL_LINE, musical_disclosure

    repository = InMemoryChapterRunRepository()
    runtime = ChapterRuntime()
    snapshot = new_run(repository, "projection_state", free_chat_content(repository))
    state = AssessmentProjectionState(
        snapshot.run_id,
        snapshot.state,
        EvidenceAppendBoundary(snapshot.run_id),
        0,
        0,
        0,
        frozenset(),
    )
    for turn_no in range(1, turn_count + 1):
        before = runtime.commit_dialogue(
            snapshot, user_message="hi", character_dialogue=MUSICAL_LINE
        )
        proposal = impact(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST")
        if turn_no % 3 == 0:
            from dataclasses import replace

            proposal = replace(
                proposal,
                axis=RelationshipAxis.TRUST,
                direction=Direction.DOWN,
                reason_code="PRESSURE_OR_HOSTILITY",
            )
        assessment = TurnAssessment(
            impacts=(proposal,), topic_event_candidates=(musical_disclosure(),), meaningful=True
        )
        delta = project_assessed_turn(
            state,
            turn=before.dialogue_turns[-1],
            assessment=assessment,
            relationship_rules=RelationshipRuleSet.bootstrap(),
            allowed_candidate_ids=frozenset(),
        )
        snapshot = runtime.submit_assessment(before, turn_no=turn_no, assessment=assessment)
        assert delta.state.relationship == snapshot.state
        assert delta.evidence == snapshot.evidence_ledger.records[-1]
        assert (
            delta.topic_records == snapshot.topic_ledger.records[len(before.topic_ledger.records) :]
        )
        assert delta.objective_records == ()
        state = delta.state
    assert state.assessed_through_turn == snapshot.assessed_through_turn
    assert state.meaningful_count == sum(
        record.meaningful for record in snapshot.evidence_ledger.records
    )
    assert state.distinct_positive_reasons == frozenset(
        reason
        for record in snapshot.evidence_ledger.records
        if record.positive
        for reason in record.reason_codes
    )
