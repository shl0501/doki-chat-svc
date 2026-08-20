from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import (
    BeatDefinition,
    ChapterContract,
    GateTable,
    PhaseGate,
    TerminalActionType,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterCompletionAction, ChapterOutcome
from relationship_quest_chat.domain.chapter.settlement import (
    FINAL_SETTLEMENT_METRIC_CATALOG_VERSION,
    FINAL_SETTLEMENT_RULE_SET_VERSION,
    ChapterSettlementJudge,
    FinalSettlementDecision,
    FinalSettlementJudge,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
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
from tests.content_contracts import chapter_contract


def test_first_meeting_contract_mirrors_legacy_judge_constants() -> None:
    contract = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE")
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


def test_first_date_contract_requires_assets() -> None:
    with pytest.raises(TypeError):
        first_date_contract()  # type: ignore[call-arg]


def test_first_date_contract_matches_prd_v0_18_ch2_contract() -> None:
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))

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
    assert gate.phase_gate == PhaseGate(
        max_proposal_turn=5, failure_reason_code="FAIL_BEFORE_SHOW"
    )
    assert gate.prerequisite_kind is TopicEventKind.AFFECTION_DISCLOSED
    assert gate.prerequisite_activity is None
    assert gate.fail_prerequisite_code == "FAIL_AFFECTION_NOT_DISCLOSED"
    assert gate.min_positive_meaningful == 4
    assert gate.min_distinct_reasons == 2
    assert gate.required_reason_code is None
    assert gate.readiness_failure_code == "FAIL_RELATIONSHIP_READINESS_UNMET"
    assert gate.no_proposal_failure_code == "FAIL_NO_USER_PROPOSAL"
    assert gate.pass_codes == (
        "PASS_USER_CONFIRMATION",
        "PASS_AFFECTION_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    assert gate.pass_act is ObjectiveAct.ACCEPT

    assert contract.target_stage is Stage.FLIRTING
    # Ch3's theme was re-authored on 2026-08-07 (야장 술자리 고백); the evening-walk
    # chapter id it used to point at no longer names any authored chapter.
    assert contract.next_chapter_id == "SOME_DATE_YAJANG"
    assert contract.completion_events == (
        "USER/CONFIRM_MUTUAL_INTEREST",
        "CHARACTER/ACCEPT",
        "MUTUAL_INTEREST_CONFIRMED",
    )
    assert contract.settlement_rule_set_version == "first-date-settlement-rules-v1"
    assert contract.metric_catalog_version == "first-date-success-metrics-v1"


def test_some_date_contract_matches_the_yajang_design() -> None:
    """Ch3 (`SOME_DATE_YAJANG`) — the 7-slot contract for the yajang drinking confession
    (design: docs/superpowers/specs/2026-08-07-chapter-3-yajang-golden-redesign-design.md).
    No beat and no phase gate: unlike ch2 there is no fixed scene event, so a confession
    is legitimate from turn 1 and the readiness gate alone decides."""
    contract = some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))

    assert contract.chapter_id == "SOME_DATE_YAJANG"
    assert contract.scene_key == "YAJANG_SOME_DATE"
    assert contract.entry_stage is Stage.FLIRTING
    assert contract.turn_limit == 15
    assert contract.dialogue_policy_id == "some-date-v1"
    assert contract.beats == ()
    assert contract.terminal_action is TerminalActionType.USER_CONFESS

    gate = contract.gate_table
    assert gate.terminal_blockers == frozenset(
        {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
    )
    assert gate.fail_blocker_code == "FAIL_TERMINAL_BLOCKER"
    assert gate.phase_gate is None
    assert gate.prerequisite_kind is TopicEventKind.VULNERABILITY_DISCLOSED
    assert gate.prerequisite_activity is None
    assert gate.fail_prerequisite_code == "FAIL_VULNERABILITY_NOT_DISCLOSED"
    assert gate.min_positive_meaningful == 5
    assert gate.min_distinct_reasons == 3
    assert gate.required_reason_code == "THOUGHTFUL_SELF_DISCLOSURE"
    assert gate.readiness_failure_code == "FAIL_RELATIONSHIP_READINESS_UNMET"
    assert gate.no_proposal_failure_code == "FAIL_NO_USER_PROPOSAL"
    assert gate.pass_codes == (
        "PASS_USER_CONFESSION",
        "PASS_VULNERABILITY_DISCLOSED",
        "PASS_RELATIONSHIP_READINESS_MET",
        "PASS_EVIDENCE_DIVERSITY_MET",
    )
    assert gate.pass_act is ObjectiveAct.ACCEPT

    assert contract.target_stage is Stage.DATING
    # Ch3 is the last authored chapter: a PASS advances the stage but names no successor.
    assert contract.next_chapter_id is None
    assert contract.completion_events == (
        "USER/CONFESS",
        "CHARACTER/ACCEPT",
        "RELATIONSHIP_CONFIRMED",
    )
    assert contract.settlement_rule_set_version == "some-date-settlement-rules-v1"
    assert contract.metric_catalog_version == "some-date-success-metrics-v1"
    # No activity is negotiated through `ObjectiveEventLedger`'s MUSICAL-only pacing.
    assert contract.objective_activity is None


def test_some_date_contract_canon_is_sourced_from_chapter_assets() -> None:
    assets = load_chapter_assets("SOME_DATE_YAJANG")
    contract = some_date_contract(assets=assets)
    assert contract.starting_relationship_canon == assets.relationship_canon
    assert contract.starting_relationship_canon != ()


def test_first_date_contract_canon_is_sourced_from_chapter_assets() -> None:
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
    assert contract.starting_relationship_canon == assets.relationship_canon
    assert contract.starting_relationship_canon != ()


def first_date_phase_failure_decision() -> FinalSettlementDecision:
    """Settle ch2 at cutoff turn 0, i.e. a proposal on turn 1, inside the phase gate."""

    return ChapterSettlementJudge().decide(
        contract=first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
        state_before_proposal=RelationshipState(stage=Stage.ACQUAINTANCE, version=0),
        evidence_ledger=EvidenceLedger(run_id="phase-failure"),
        topic_ledger=TopicEventLedger(run_id="phase-failure", processed_turns=0),
        assessed_through_turn=0,
        settlement_cutoff_turn=0,
        proposal_present=True,
    )


def test_chapter_result_enums_are_binary_and_retryable() -> None:
    assert tuple(ChapterOutcome) == (ChapterOutcome.PASS, ChapterOutcome.FAIL)
    assert tuple(ChapterCompletionAction) == (
        ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        ChapterCompletionAction.RETRY_CHAPTER,
    )


def test_phase_failure_defers_and_retries() -> None:
    """Carry-forward (A1 review, addressed in B1): exercise the phase_gate
    branch with a real contract (first_date_contract's FAIL_BEFORE_SHOW).

    proposal_turn = settlement_cutoff_turn + 1 = 1 <= max_proposal_turn (5).
    A too-early proposal fails the attempt while the character still defers,
    so the player may retry the same chapter.
    """

    decision = first_date_phase_failure_decision()

    assert decision.outcome is ChapterOutcome.FAIL
    assert decision.required_character_act is ObjectiveAct.DEFER
    assert decision.reason_codes == ("FAIL_BEFORE_SHOW",)
    assert decision.completion_action is ChapterCompletionAction.RETRY_CHAPTER
    assert decision.target_stage is None
    assert decision.next_chapter_id is None


def test_chapter_settlement_judge_fails_when_required_reason_code_missing() -> None:
    """Carry-forward (A1 review, addressed in B1): exercise the
    required_reason_code branch with a synthetic GateTable, since neither
    first_meeting_contract() nor first_date_contract() sets this field.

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
    first_date_contract()'s min_positive_meaningful=4 and min_distinct_reasons=2."""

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
    """Binding fix (B1 review, addressed in C1): first_date_contract()'s gate has
    prerequisite_activity=None (kind-only match). Before the fix,
    `_prerequisite_satisfied` returned True unconditionally whenever
    prerequisite_activity is None, so this gate was never actually enforced and
    FAIL_AFFECTION_NOT_DISCLOSED was unreachable. With no AFFECTION_DISCLOSED
    record in the topic ledger, and every other gate satisfied, settlement must
    still FAIL on the prerequisite gate."""

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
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

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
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


def _injected_assets() -> ChapterPromptAssets:
    """서빙 경로가 콘텐츠 source에서 해석해 넘길 자산의 대역."""

    return ChapterPromptAssets(
        chapter_asset_id="injected-context-v1",
        chapter_id="INJECTED_CHAPTER",
        scene_facts=("주입된 장면 사실",),
        relationship_canon=("주입된 관계 정본",),
        activity_candidates=(),
    )


def test_no_user_proposal_fails_without_a_character_act() -> None:
    """Turn limit reached with no terminal proposal: the attempt fails, the
    character performs no act, and the player may retry the chapter."""

    contract = first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))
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


def test_contract_builders_accept_an_injected_assets_keyword() -> None:
    """세 빌더가 같은 시그니처를 갖는다 — 모듈 registry의 `contract_factory`가 챕터를
    분기하지 않으려면 이것이 전제다(설계 §9.1·§9.2).

    ch1은 계약에 자산을 싣지 않으므로 주입값을 무시하고, ch2·ch3는 주입된
    `relationship_canon`을 그대로 싣는다.
    """

    injected = _injected_assets()

    assert first_meeting_contract(assets=injected) == first_meeting_contract()
    assert first_date_contract(assets=injected).starting_relationship_canon == (
        "주입된 관계 정본",
    )
    assert some_date_contract(assets=injected).starting_relationship_canon == (
        "주입된 관계 정본",
    )
