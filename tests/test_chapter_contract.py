from __future__ import annotations

from relationship_quest_chat.domain.chapter.contract import (
    BeatDefinition,
    ChapterContract,
    GateTable,
    PhaseGate,
    TerminalActionType,
    first_date_contract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterCompletionAction, ChapterOutcome
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    ChapterSettlementJudge,
    FinalSettlementJudge,
)
from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import (
    RelationshipState,
    Stage,
    TurnEvidenceRecord,
)
from relationship_quest_chat.domain.topic.models import TopicEventKind, TopicEventLedger


def test_first_meeting_contract_mirrors_legacy_judge_constants() -> None:
    contract = first_meeting_contract()
    judge = FinalSettlementJudge()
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


def test_first_date_contract_matches_prd_v0_18_ch2_contract() -> None:
    contract = first_date_contract()

    assert contract.chapter_id == "FIRST_DATE_MUSICAL"
    assert contract.scene_key == "MUSICAL_VENUE_FIRST_DATE"
    assert contract.entry_stage is Stage.ACQUAINTANCE
    assert contract.turn_limit == 15
    assert contract.dialogue_policy_id == "first-date-v1"
    assert contract.beats == (
        BeatDefinition("SHOW_BEGINS", trigger_response_no=5, selection_window_last_turn=4),
    )
    assert contract.terminal_action is TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST

    gate = contract.gate_table
    assert gate.terminal_blockers == frozenset(
        {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
    )
    assert gate.fail_blocker_code == "FAIL_TERMINAL_BLOCKER"
    assert gate.phase_gate == PhaseGate(max_proposal_turn=5, hold_reason_code="HOLD_BEFORE_SHOW")
    assert gate.prerequisite_kind is TopicEventKind.AFFECTION_DISCLOSED
    assert gate.prerequisite_activity is None
    assert gate.fail_prerequisite_code == "FAIL_AFFECTION_NOT_DISCLOSED"
    assert gate.min_positive_meaningful == 4
    assert gate.min_distinct_reasons == 2
    assert gate.required_reason_code is None
    assert gate.hold_readiness_code == "HOLD_RELATIONSHIP_READINESS_UNMET"
    assert gate.hold_no_proposal_code == "HOLD_NO_USER_PROPOSAL"
    assert gate.pass_codes == (
        "PASS_USER_CONFIRMATION",
        "PASS_AFFECTION_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    assert gate.pass_act is ObjectiveAct.ACCEPT

    assert contract.target_stage is Stage.FLIRTING
    assert contract.next_chapter_id == "SOME_DATE_EVENING_WALK"
    assert contract.completion_events == (
        "USER/CONFIRM_MUTUAL_INTEREST",
        "CHARACTER/ACCEPT",
        "MUTUAL_INTEREST_CONFIRMED",
    )
    assert contract.settlement_rule_set_version == "first-date-settlement-rules-v1"
    assert contract.metric_catalog_version == "first-date-success-metrics-v1"


def test_first_date_contract_canon_is_sourced_from_chapter_assets() -> None:
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    contract = first_date_contract()
    assert contract.starting_relationship_canon == assets.relationship_canon
    assert contract.starting_relationship_canon != ()


def test_chapter_settlement_judge_applies_phase_gate_before_max_proposal_turn() -> None:
    """Carry-forward (A1 review, addressed in B1): exercise the phase_gate
    branch with a real contract (first_date_contract's HOLD_BEFORE_SHOW)."""

    contract = first_date_contract()
    judge = ChapterSettlementJudge()
    state = RelationshipState(stage=Stage.ACQUAINTANCE, version=0)
    evidence_ledger = EvidenceLedger(run_id="phase-gate-run")
    topic_ledger = TopicEventLedger(run_id="phase-gate-run", processed_turns=0)

    decision = judge.decide(
        contract=contract,
        state_before_proposal=state,
        evidence_ledger=evidence_ledger,
        topic_ledger=topic_ledger,
        assessed_through_turn=0,
        settlement_cutoff_turn=0,
        proposal_present=True,
    )

    # proposal_turn = settlement_cutoff_turn + 1 = 1 <= max_proposal_turn (5)
    assert decision.outcome is ChapterOutcome.HOLD
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.reason_codes == ("HOLD_BEFORE_SHOW",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER


def test_chapter_settlement_judge_holds_when_required_reason_code_missing() -> None:
    """Carry-forward (A1 review, addressed in B1): exercise the
    required_reason_code branch with a synthetic GateTable, since neither
    first_meeting_contract() nor first_date_contract() sets this field."""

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
        hold_readiness_code="HOLD_RELATIONSHIP_READINESS_UNMET",
        hold_no_proposal_code="HOLD_NO_USER_PROPOSAL",
        pass_codes=("PASS_SYNTHETIC",),
        pass_act=ObjectiveAct.ACCEPT,
    )
    contract = ChapterContract(
        chapter_id="SYNTHETIC_CHAPTER",
        scene_key="SYNTHETIC_SCENE",
        entry_stage=Stage.STRANGER,
        turn_limit=15,
        starting_relationship_canon=(),
        dialogue_policy_id="synthetic-v1",
        beats=(),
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
    topic_ledger = TopicEventLedger(run_id="required-reason-run", processed_turns=1)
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

    assert decision.outcome is ChapterOutcome.HOLD
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.reason_codes == ("HOLD_RELATIONSHIP_READINESS_UNMET",)
    assert "REQUIRED_REASON" not in decision.metrics.distinct_positive_reasons
