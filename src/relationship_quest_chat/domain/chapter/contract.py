from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActivity
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.domain.topic.models import TopicActivity, TopicEventKind


class TerminalActionType(StrEnum):
    USER_PROPOSE_ACTIVITY = "USER_PROPOSE_ACTIVITY"
    USER_CONFIRM_MUTUAL_INTEREST = "USER_CONFIRM_MUTUAL_INTEREST"
    USER_CONFESS = "USER_CONFESS"


@dataclass(frozen=True, slots=True)
class BeatDefinition:
    beat_id: str
    trigger_response_no: int
    selection_window_last_turn: int


@dataclass(frozen=True, slots=True)
class PhaseGate:
    max_proposal_turn: int
    hold_reason_code: str


@dataclass(frozen=True, slots=True)
class GateTable:
    terminal_blockers: frozenset[str]
    fail_blocker_code: str
    phase_gate: PhaseGate | None
    prerequisite_kind: TopicEventKind
    prerequisite_activity: TopicActivity | None
    fail_prerequisite_code: str
    min_positive_meaningful: int
    min_distinct_reasons: int
    required_reason_code: str | None
    hold_readiness_code: str
    hold_no_proposal_code: str
    pass_codes: tuple[str, ...]
    pass_act: ObjectiveAct


@dataclass(frozen=True, slots=True)
class ChapterContract:
    chapter_id: str
    scene_key: str
    entry_stage: Stage
    turn_limit: int
    starting_relationship_canon: tuple[str, ...]
    dialogue_policy_id: str
    beats: tuple[BeatDefinition, ...]
    terminal_action: TerminalActionType
    gate_table: GateTable
    target_stage: Stage | None
    next_chapter_id: str | None
    completion_events: tuple[str, ...]
    settlement_rule_set_version: str
    metric_catalog_version: str
    # Which `ObjectiveActivity` (if any) this chapter's terminal action negotiates via
    # `ObjectiveEventLedger` (e.g. ch1's musical-outing proposal/accept pacing). `None`
    # means the chapter's terminal action (e.g. ch2's mutual-interest confirmation) has
    # no activity-scoped objective to record — `SplitChapterRuntime.complete()` reads
    # this field instead of hardcoding `ObjectiveActivity.MUSICAL`. Defaulted so this
    # addition does not require updating pre-existing direct `ChapterContract(...)`
    # constructions.
    objective_activity: ObjectiveActivity | None = None


def first_meeting_contract() -> ChapterContract:
    return ChapterContract(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        entry_stage=Stage.STRANGER,
        turn_limit=15,
        starting_relationship_canon=(),
        dialogue_policy_id="first-meeting-v1",
        beats=(),
        terminal_action=TerminalActionType.USER_PROPOSE_ACTIVITY,
        gate_table=GateTable(
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=None,
            prerequisite_kind=TopicEventKind.PREFERENCE_DISCLOSED,
            prerequisite_activity=TopicActivity.MUSICAL,
            fail_prerequisite_code="FAIL_MUSICAL_PREFERENCE_NOT_DISCLOSED",
            min_positive_meaningful=4,
            min_distinct_reasons=2,
            required_reason_code=None,
            hold_readiness_code="HOLD_RELATIONSHIP_READINESS_UNMET",
            hold_no_proposal_code="HOLD_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_PROPOSAL",
                "PASS_MUSICAL_PREFERENCE_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ),
            pass_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        target_stage=Stage.ACQUAINTANCE,
        next_chapter_id="FIRST_DATE_MUSICAL",
        completion_events=(
            "USER/PROPOSE:MUSICAL",
            "CHARACTER/ACCEPT_WITH_CONDITION:MUSICAL",
            "NEXT_DATE_CONFIRMED:MUSICAL",
        ),
        settlement_rule_set_version="first-meeting-settlement-rules-v2",
        metric_catalog_version="first-meeting-success-metrics-v5",
        objective_activity=ObjectiveActivity.MUSICAL,
    )


def first_date_contract() -> ChapterContract:
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")
    return ChapterContract(
        chapter_id="FIRST_DATE_MUSICAL",
        scene_key="MUSICAL_VENUE_FIRST_DATE",
        entry_stage=Stage.ACQUAINTANCE,
        turn_limit=15,
        starting_relationship_canon=assets.relationship_canon,
        dialogue_policy_id="first-date-v1",
        beats=(
            BeatDefinition(
                "SHOW_BEGINS", trigger_response_no=5, selection_window_last_turn=4
            ),
        ),
        terminal_action=TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST,
        gate_table=GateTable(
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=PhaseGate(max_proposal_turn=5, hold_reason_code="HOLD_BEFORE_SHOW"),
            prerequisite_kind=TopicEventKind.AFFECTION_DISCLOSED,
            prerequisite_activity=None,
            fail_prerequisite_code="FAIL_AFFECTION_NOT_DISCLOSED",
            min_positive_meaningful=4,
            min_distinct_reasons=2,
            required_reason_code=None,
            hold_readiness_code="HOLD_RELATIONSHIP_READINESS_UNMET",
            hold_no_proposal_code="HOLD_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_CONFIRMATION",
                "PASS_AFFECTION_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ),
            pass_act=ObjectiveAct.ACCEPT,
        ),
        target_stage=Stage.FLIRTING,
        next_chapter_id="SOME_DATE_EVENING_WALK",
        completion_events=(
            "USER/CONFIRM_MUTUAL_INTEREST",
            "CHARACTER/ACCEPT",
            "MUTUAL_INTEREST_CONFIRMED",
        ),
        settlement_rule_set_version="first-date-settlement-rules-v1",
        metric_catalog_version="first-date-success-metrics-v1",
        # No activity-scoped objective for a mutual-interest confirmation: unlike ch1's
        # musical-outing proposal, there is nothing here to track through
        # `ObjectiveEventLedger`'s MUSICAL-only pacing model.
        objective_activity=None,
    )
