from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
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


def first_meeting_contract(*, assets: ChapterPromptAssets | None = None) -> ChapterContract:
    """Chapter 1 — `FIRST_MEETING_CAFE`.

    `assets`는 서빙 경로가 콘텐츠 source에서 해석한 자산을 주입하는 seam이다(설계 §9.2).
    이 챕터의 계약은 자산에서 아무 값도 읽지 않으므로 인자를 받기만 하고 쓰지 않는다 —
    세 빌더의 시그니처를 같게 두어 `ChapterModule.contract_factory`가 챕터를 분기하지
    않게 하려는 것이다.
    """
    return ChapterContract(
        chapter_key="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        entry_stage=Stage.STRANGER,
        turn_limit=CHAPTER_TURN_LIMIT,
        starting_relationship_canon=(),
        dialogue_policy_id="first-meeting-v1",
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
            readiness_failure_code="FAIL_RELATIONSHIP_READINESS_UNMET",
            no_proposal_failure_code="FAIL_NO_USER_PROPOSAL",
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


def first_date_contract(*, assets: ChapterPromptAssets) -> ChapterContract:
    chapter_assets = assets
    return ChapterContract(
        chapter_key="FIRST_DATE_MUSICAL",
        scene_key="MUSICAL_VENUE_FIRST_DATE",
        entry_stage=Stage.ACQUAINTANCE,
        turn_limit=CHAPTER_TURN_LIMIT,
        starting_relationship_canon=chapter_assets.relationship_canon,
        dialogue_policy_id="first-date-v1",
        terminal_action=TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST,
        gate_table=GateTable(
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=None,
            prerequisite_kind=TopicEventKind.AFFECTION_DISCLOSED,
            prerequisite_activity=None,
            fail_prerequisite_code="FAIL_AFFECTION_NOT_DISCLOSED",
            min_positive_meaningful=4,
            min_distinct_reasons=2,
            required_reason_code=None,
            readiness_failure_code="FAIL_RELATIONSHIP_READINESS_UNMET",
            no_proposal_failure_code="FAIL_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_CONFIRMATION",
                "PASS_AFFECTION_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ),
            pass_act=ObjectiveAct.ACCEPT,
        ),
        target_stage=Stage.FLIRTING,
        # Ch3's theme was re-authored on 2026-08-07 from the PRD v0.18 evening walk
        # (`SOME_DATE_EVENING_WALK`, now historical) to the yajang drinking confession.
        next_chapter_id="SOME_DATE_YAJANG",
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


def some_date_contract(*, assets: ChapterPromptAssets) -> ChapterContract:
    """Chapter 3 — `SOME_DATE_YAJANG`, the yajang (street-side outdoor table) drinking
    confession that moves FLIRTING → DATING.

    Design source:
    `docs/superpowers/specs/2026-08-07-chapter-3-yajang-golden-redesign-design.md`.
    Two shape differences from ch2 are deliberate, not omissions:

    * `phase_gate=None` — no turn is structurally "too early" for a confession; the
      readiness gate alone decides whether it lands.
    * `required_reason_code="THOUGHTFUL_SELF_DISCLOSURE"` — the first chapter to use the
      gate table's third readiness slot. Count and diversity are not enough: the user
      must actually have opened up about themselves at least once, which is what makes
      the character's own vulnerability disclosure a mutual thing rather than an
      extraction.
    """
    chapter_assets = assets
    return ChapterContract(
        chapter_key="SOME_DATE_YAJANG",
        scene_key="YAJANG_SOME_DATE",
        entry_stage=Stage.FLIRTING,
        turn_limit=CHAPTER_TURN_LIMIT,
        starting_relationship_canon=chapter_assets.relationship_canon,
        dialogue_policy_id="some-date-v1",
        terminal_action=TerminalActionType.USER_CONFESS,
        gate_table=GateTable(
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            fail_blocker_code="FAIL_TERMINAL_BLOCKER",
            phase_gate=None,
            prerequisite_kind=TopicEventKind.VULNERABILITY_DISCLOSED,
            prerequisite_activity=None,
            fail_prerequisite_code="FAIL_VULNERABILITY_NOT_DISCLOSED",
            min_positive_meaningful=5,
            min_distinct_reasons=3,
            required_reason_code="THOUGHTFUL_SELF_DISCLOSURE",
            readiness_failure_code="FAIL_RELATIONSHIP_READINESS_UNMET",
            no_proposal_failure_code="FAIL_NO_USER_PROPOSAL",
            pass_codes=(
                "PASS_USER_CONFESSION",
                "PASS_VULNERABILITY_DISCLOSED",
                "PASS_RELATIONSHIP_READINESS_MET",
                "PASS_EVIDENCE_DIVERSITY_MET",
            ),
            pass_act=ObjectiveAct.ACCEPT,
        ),
        target_stage=Stage.DATING,
        # Last authored chapter: PASS advances the stage but names no successor.
        next_chapter_id=None,
        completion_events=(
            "USER/CONFESS",
            "CHARACTER/ACCEPT",
            "RELATIONSHIP_CONFIRMED",
        ),
        settlement_rule_set_version="some-date-settlement-rules-v1",
        metric_catalog_version="some-date-success-metrics-v1",
        # A confession negotiates no activity, so there is nothing honest to record in
        # `ObjectiveEventLedger`'s MUSICAL-only pacing model (same as ch2).
        objective_activity=None,
    )
