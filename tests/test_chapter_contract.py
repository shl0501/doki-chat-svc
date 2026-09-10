from __future__ import annotations

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    GateTable,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.chapter.models import ChapterCompletionAction, ChapterOutcome
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    ChapterSettlementJudge,
    FinalSettlementJudge,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    RelationshipState,
    Stage,
    TurnEvidenceRecord,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventKind,
    TopicEventLedger,
    TopicEventRecord,
)
from tests.support.content import ARCHIVED_HAN_QUEST_REVISION, chapter_contract


def test_serving_turn_limit_is_fixed_at_ten() -> None:
    assert CHAPTER_TURN_LIMIT == 10


def test_first_meeting_contract_mirrors_legacy_judge_constants() -> None:
    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    judge = FinalSettlementJudge(contract)
    assert contract.gate_table.terminal_blockers == judge.terminal_blockers
    assert (
        contract.gate_table.min_positive_meaningful
        == judge.minimum_positive_meaningful_turns
    )
    assert (
        contract.gate_table.min_distinct_reasons
        == judge.minimum_distinct_positive_reasons
    )
    assert contract.settlement_rule_set_version == FINAL_SETTLEMENT_RULE_SET_VERSION
    assert contract.metric_catalog_version == FINAL_SETTLEMENT_METRIC_CATALOG_VERSION
    assert contract.terminal_action is TerminalActionType.USER_PROPOSE_ACTIVITY


def test_chapter_result_enums_are_binary_and_retryable() -> None:
    assert tuple(ChapterOutcome) == (ChapterOutcome.PASS, ChapterOutcome.FAIL)
    assert tuple(ChapterCompletionAction) == (
        ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        ChapterCompletionAction.RETRY_CHAPTER,
    )


def test_chapter_settlement_judge_fails_when_required_reason_code_missing() -> None:
    """Carry-forward (A1 review, addressed in B1): exercise the
    required_reason_code branch with a synthetic GateTable, since neither
    the ch1 nor the ch2 chapter definition sets this field.

    The topic ledger below carries a matching PREFERENCE_DISCLOSED record so the
    prerequisite gate (kind-only match, since prerequisite_activity=None) is
    satisfied and settlement proceeds to the required_reason_code branch under
    test. Before the C1 binding fix, `_prerequisite_satisfied` returned True
    unconditionally whenever prerequisite_activity is None, so this fixture
    previously reached the same branch with an empty topic ledger; that bypass
    was the bug this fixture must no longer rely on."""

    gate_table = GateTable(
        terminal_blockers=frozenset(),
        fail_blocker_code="FAIL_TERMINAL_BLOCKER",
        phase_gate=None,
        prerequisite_kind=TopicEventKind.PREFERENCE_DISCLOSED,
        prerequisite_activity=None,
        fail_prerequisite_code="FAIL_PREREQUISITE_NOT_DISCLOSED",
        min_positive_meaningful=1,
        min_distinct_reasons=1,
        required_reason_code="REQUIRED_REASON",
        readiness_failure_code="FAIL_RELATIONSHIP_READINESS_UNMET",
        no_proposal_failure_code="FAIL_NO_USER_PROPOSAL",
        pass_codes=("PASS_SYNTHETIC",),
        pass_act=ObjectiveAct.ACCEPT,
    )
    contract = ChapterContract(
        chapter_key="SYNTHETIC_CHAPTER",
        scene_key="SYNTHETIC_SCENE",
        entry_stage=Stage.STRANGER,
        turn_limit=15,
        starting_relationship_canon=(),
        dialogue_policy_id="synthetic-v1",
        terminal_action=TerminalActionType.USER_CONFESS,
        gate_table=gate_table,
        target_stage=None,
        next_chapter_id=None,
        completion_events=(),
        settlement_rule_set_version="synthetic-settlement-rules-v1",
        metric_catalog_version="synthetic-success-metrics-v1",
    )
    judge = ChapterSettlementJudge()
    record = TurnEvidenceRecord(
        run_id="required-reason-run",
        turn_no=1,
        rule_set_version="synthetic-relationship-rules-v1",
        proposal_digest="digest-1",
        applied_impacts=(),
        reason_codes=frozenset({"OTHER_POSITIVE_REASON"}),
        flags_added=frozenset(),
        blockers_added=frozenset(),
        meaningful=True,
        positive=True,
        state_version_before=0,
        state_version_after=1,
    )
    evidence_ledger = EvidenceLedger(run_id="required-reason-run").append(record)
    topic_record = TopicEventRecord(
        run_id="required-reason-run",
        turn_no=1,
        rule_set_version=TopicEventLedger(run_id="required-reason-run").rule_set_version,
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.PREFERENCE_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence="뮤지컬을 좋아해요",
        source_message_digest="digest",
    )
    topic_ledger = TopicEventLedger(
        run_id="required-reason-run", processed_turns=1, records=(topic_record,)
    )
    state = RelationshipState(stage=Stage.STRANGER, version=1)

    decision = judge.decide(
        contract=contract,
        state_before_proposal=state,
        evidence_ledger=evidence_ledger,
        topic_ledger=topic_ledger,
        assessed_through_turn=1,
        settlement_cutoff_turn=1,
        proposal_present=True,
    )

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.reason_codes == ("FAIL_RELATIONSHIP_READINESS_UNMET",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    assert "REQUIRED_REASON" not in decision.metrics.distinct_positive_reasons


def _readiness_evidence_ledger(run_id: str) -> EvidenceLedger:
    """Five positive/meaningful turns across two distinct reason codes, satisfying
    the ch2 gate's min_positive_meaningful=4 and min_distinct_reasons=2."""

    ledger = EvidenceLedger(run_id=run_id)
    for turn_no in range(1, 6):
        reason = "REASON_ONE" if turn_no < 5 else "REASON_TWO"
        record = TurnEvidenceRecord(
            run_id=run_id,
            turn_no=turn_no,
            rule_set_version="synthetic-relationship-rules-v1",
            proposal_digest=f"digest-{turn_no}",
            applied_impacts=(),
            reason_codes=frozenset({reason}),
            flags_added=frozenset(),
            blockers_added=frozenset(),
            meaningful=True,
            positive=True,
            state_version_before=turn_no - 1,
            state_version_after=turn_no,
        )
        ledger = ledger.append(record)
    return ledger


def test_chapter_settlement_judge_fails_ch2_when_affection_not_disclosed() -> None:
    """Binding fix (B1 review, addressed in C1): the ch2 gate has
    prerequisite_activity=None (kind-only match). Before the fix,
    `_prerequisite_satisfied` returned True unconditionally whenever
    prerequisite_activity is None, so this gate was never actually enforced and
    FAIL_AFFECTION_NOT_DISCLOSED was unreachable. With no AFFECTION_DISCLOSED
    record in the topic ledger, and every other gate satisfied, settlement must
    still FAIL on the prerequisite gate."""

    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    judge = ChapterSettlementJudge()
    run_id = "affection-not-disclosed-run"
    evidence_ledger = _readiness_evidence_ledger(run_id)
    topic_ledger = TopicEventLedger(run_id=run_id, processed_turns=5, records=())
    state = RelationshipState(stage=Stage.ACQUAINTANCE, version=5)

    decision = judge.decide(
        contract=contract,
        state_before_proposal=state,
        evidence_ledger=evidence_ledger,
        topic_ledger=topic_ledger,
        assessed_through_turn=5,
        settlement_cutoff_turn=5,
        proposal_present=True,
    )

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is ObjectiveAct.DECLINE
    assert decision.reason_codes == ("FAIL_AFFECTION_NOT_DISCLOSED",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    # Chapter-neutral field name: this metric is "the chapter's topic prerequisite was
    # satisfied", which for ch2 is AFFECTION_DISCLOSED, not a musical preference.
    assert decision.metrics.prerequisite_disclosed is False


def test_chapter_settlement_judge_passes_ch2_gate_when_affection_disclosed() -> None:
    """Binding fix companion: with an AFFECTION_DISCLOSED record present in the
    topic ledger, the prerequisite gate must be satisfied (kind-only match, since
    prerequisite_activity is None) and settlement proceeds past it to PASS."""

    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    judge = ChapterSettlementJudge()
    run_id = "affection-disclosed-run"
    evidence_ledger = _readiness_evidence_ledger(run_id)
    topic_record = TopicEventRecord(
        run_id=run_id,
        turn_no=3,
        rule_set_version=TopicEventLedger(run_id=run_id).rule_set_version,
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.AFFECTION_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence="너랑 있으면 편안해",
        source_message_digest="digest",
    )
    topic_ledger = TopicEventLedger(
        run_id=run_id, processed_turns=5, records=(topic_record,)
    )
    state = RelationshipState(stage=Stage.ACQUAINTANCE, version=5)

    decision = judge.decide(
        contract=contract,
        state_before_proposal=state,
        evidence_ledger=evidence_ledger,
        topic_ledger=topic_ledger,
        assessed_through_turn=5,
        settlement_cutoff_turn=5,
        proposal_present=True,
    )

    assert decision.reason_codes != ("FAIL_AFFECTION_NOT_DISCLOSED",)
    assert decision.metrics.prerequisite_disclosed is True
    assert decision.outcome is ChapterOutcome.PASS
    assert decision.required_character_act is ObjectiveAct.ACCEPT
    assert decision.reason_codes == contract.gate_table.pass_codes


def test_no_user_proposal_fails_without_a_character_act() -> None:
    """Turn limit reached with no terminal proposal: the attempt fails, the
    character performs no act, and the player may retry the chapter."""

    contract = chapter_contract(ARCHIVED_HAN_QUEST_REVISION, "FIRST_DATE_MUSICAL")
    run_id = "no-proposal-run"
    decision = ChapterSettlementJudge().decide(
        contract=contract,
        state_before_proposal=RelationshipState(stage=Stage.ACQUAINTANCE, version=5),
        evidence_ledger=_readiness_evidence_ledger(run_id),
        topic_ledger=TopicEventLedger(run_id=run_id, processed_turns=5, records=()),
        assessed_through_turn=5,
        settlement_cutoff_turn=5,
        proposal_present=False,
    )

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is None
    assert decision.reason_codes == ("FAIL_NO_USER_PROPOSAL",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
