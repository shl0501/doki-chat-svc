from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.objective.models import ObjectiveAct, ObjectiveActivity
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.domain.topic.models import TopicActivity, TopicEventKind


class TerminalActionType(StrEnum):
    USER_PROPOSE_ACTIVITY = "USER_PROPOSE_ACTIVITY"
    USER_CONFIRM_MUTUAL_INTEREST = "USER_CONFIRM_MUTUAL_INTEREST"
    USER_CONFESS = "USER_CONFESS"


class ChapterMode(StrEnum):
    """어떤 값 조합의 부재가 허용되는지 정하는 저작 모드. 런타임은 읽지 않는다."""

    CHAPTER = "CHAPTER"
    FREE_CHAT = "FREE_CHAT"


@dataclass(frozen=True, slots=True)
class PhaseGate:
    max_proposal_turn: int
    failure_reason_code: str


@dataclass(frozen=True, slots=True)
class GateTable:
    terminal_blockers: frozenset[str]
    fail_blocker_code: str
    phase_gate: PhaseGate | None
    # `None` means this chapter has no topic-ledger prerequisite. This is required for
    # character-specific chapter definitions such as Wang Dagyeong's first meeting:
    # the terminal activity can be a musical without pretending it is her disclosed
    # personal preference.
    prerequisite_kind: TopicEventKind | None
    prerequisite_activity: TopicActivity | None
    fail_prerequisite_code: str
    min_positive_meaningful: int
    min_distinct_reasons: int
    required_reason_code: str | None
    readiness_failure_code: str
    no_proposal_failure_code: str
    pass_codes: tuple[str, ...]
    pass_act: ObjectiveAct


@dataclass(frozen=True, slots=True)
class ChapterContract:
    chapter_key: str
    scene_key: str
    entry_stage: Stage
    turn_limit: int | None
    starting_relationship_canon: tuple[str, ...]
    dialogue_policy_id: str
    terminal_action: TerminalActionType | None
    gate_table: GateTable | None
    target_stage: Stage | None
    next_chapter_id: str | None
    completion_events: tuple[str, ...]
    settlement_rule_set_version: str | None
    metric_catalog_version: str | None
    # Which `ObjectiveActivity` (if any) this chapter's terminal action negotiates via
    # `ObjectiveEventLedger` (e.g. ch1's musical-outing proposal/accept pacing). `None`
    # means the chapter's terminal action (e.g. ch2's mutual-interest confirmation) has
    # no activity-scoped objective to record — `ChapterRuntime.complete()` reads
    # this field instead of hardcoding `ObjectiveActivity.MUSICAL`. Defaulted so this
    # addition does not require updating pre-existing direct `ChapterContract(...)`
    # constructions.
    objective_activity: ObjectiveActivity | None = None
    # Authoring mode that determined which fields above are allowed to be `None`.
    # Runtime code never branches on this — it branches on the absent values
    # themselves (`turn_limit is None`, `terminal_action is None`, `gate_table is
    # None`). Defaulted to `CHAPTER` so pre-existing direct `ChapterContract(...)`
    # constructions keep working.
    mode: ChapterMode = ChapterMode.CHAPTER
