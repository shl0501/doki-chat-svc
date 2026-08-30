from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.objective.models import NEXT_DATE_CONFIRMED_MUSICAL
from relationship_quest_chat.domain.relationship.models import RelationshipAxis, Stage

CHAPTER_OUTCOME_EVALUATOR_VERSION_V1 = "core-chapter-outcome-evaluator-v1"
CHAPTER_OUTCOME_EVALUATOR_VERSION_V2 = "core-chapter-outcome-evaluator-v2"
CHAPTER_OUTCOME_EVALUATOR_VERSION_V3 = "core-chapter-outcome-evaluator-v3"
JUDGE_RULE_SET_VERSION_V1 = "first-meeting-judge-rules-v1"
JUDGE_RULE_SET_VERSION_V2 = "first-meeting-judge-rules-v2"
JUDGE_RULE_SET_VERSION_V3 = "first-meeting-judge-rules-v3"
METRIC_CATALOG_VERSION_V1 = "first-meeting-success-metrics-legacy-v1"
METRIC_CATALOG_VERSION_V2 = "first-meeting-success-metrics-v2"
METRIC_CATALOG_VERSION_V3 = "first-meeting-success-metrics-v3"


class ChapterStatus(StrEnum):
    ACTIVE = "ACTIVE"
    RESOLVING = "RESOLVING"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"


class ChapterOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class MeetingContext(StrEnum):
    ARRANGED_INTRODUCTION = "ARRANGED_INTRODUCTION"
    CHANCE_ENCOUNTER = "CHANCE_ENCOUNTER"


class ObjectiveOfferDirective(StrEnum):
    NONE = "NONE"
    OFFER_ALLOWED = "OFFER_ALLOWED"
    OFFER_ENCOURAGED = "OFFER_ENCOURAGED"
    OFFER_REQUIRED = "OFFER_REQUIRED"


class ChapterCompletionAction(StrEnum):
    ADVANCE_TO_NEXT_CHAPTER = "ADVANCE_TO_NEXT_CHAPTER"
    RETRY_CHAPTER = "RETRY_CHAPTER"


@dataclass(frozen=True, slots=True)
class CoreChapterTemplate:
    chapter_key: str
    scene_id: str
    turn_limit: int
    entry_stage: Stage
    objective_key: str
    pass_target_stage: Stage
    next_chapter_uid: UUID | None

    def __post_init__(self) -> None:
        if self.next_chapter_uid is not None and not isinstance(
            self.next_chapter_uid, UUID
        ):
            raise TypeError("next_chapter_uid must be a UUID or None")

    @classmethod
    def bootstrap(cls) -> CoreChapterTemplate:
        return cls(
            chapter_key="FIRST_MEETING_CAFE",
            scene_id="CAFE_FIRST_MEETING",
            turn_limit=CHAPTER_TURN_LIMIT,
            entry_stage=Stage.STRANGER,
            objective_key=NEXT_DATE_CONFIRMED_MUSICAL,
            pass_target_stage=Stage.ACQUAINTANCE,
            next_chapter_uid=None,
        )


@dataclass(frozen=True, slots=True)
class CoreChapterRun:
    run_id: str
    template: CoreChapterTemplate
    status: ChapterStatus = ChapterStatus.ACTIVE
    successful_turns: int = 0
    outcome: ChapterOutcome | None = None
    decision_digest: str | None = None

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ValueError("run_id must not be empty")
        if not 0 <= self.successful_turns <= self.template.turn_limit:
            raise ValueError("successful_turns is outside chapter bounds")
        if self.status is ChapterStatus.COMPLETED:
            if self.outcome is None:
                raise ValueError("completed run requires an outcome")
            if self.successful_turns < self.template.turn_limit:
                if self.successful_turns < 1 or self.outcome is not ChapterOutcome.PASS:
                    raise ValueError("only PASS may complete before the turn limit")
        elif self.outcome is not None or self.decision_digest is not None:
            raise ValueError("only a completed run may have a judge decision")


@dataclass(frozen=True, slots=True)
class JudgeRuleSet:
    version: str
    metric_catalog_version: str
    chapter_outcome_evaluator_version: str
    turn_limit: int
    minimum_scores: tuple[tuple[RelationshipAxis, int], ...]
    minimum_meaningful_turns: int
    minimum_distinct_positive_reasons: int
    required_flags: frozenset[str]
    required_objective_keys: frozenset[str]
    terminal_blockers: frozenset[str]
    # Readiness floors that separate a near-miss failure (diagnostic
    # `FAIL_*_UNMET` codes) from an outright low-engagement failure. Both are
    # `ChapterOutcome.FAIL`; only the reason codes differ.
    readiness_minimum_positive_meaningful_turns: int
    readiness_minimum_distinct_positive_reasons: int
    readiness_attraction_floor: int
    readiness_comfort_floor: int

    @classmethod
    def bootstrap(cls) -> JudgeRuleSet:
        return cls.early_clear_v3()

    @classmethod
    def early_clear_v3(cls) -> JudgeRuleSet:
        axis = RelationshipAxis
        return cls(
            version=JUDGE_RULE_SET_VERSION_V3,
            metric_catalog_version=METRIC_CATALOG_VERSION_V3,
            chapter_outcome_evaluator_version=CHAPTER_OUTCOME_EVALUATOR_VERSION_V3,
            turn_limit=CHAPTER_TURN_LIMIT,
            minimum_scores=(
                (axis.FAMILIARITY, 25),
                (axis.TRUST, 20),
                (axis.COMFORT, 25),
                (axis.ATTRACTION, 20),
            ),
            minimum_meaningful_turns=4,
            minimum_distinct_positive_reasons=2,
            required_flags=frozenset(),
            required_objective_keys=frozenset({NEXT_DATE_CONFIRMED_MUSICAL}),
            terminal_blockers=frozenset(
                {"BOUNDARY_VIOLATION", "REPEATED_PRESSURE", "HOSTILITY_UNRESOLVED"}
            ),
            readiness_minimum_positive_meaningful_turns=4,
            readiness_minimum_distinct_positive_reasons=2,
            readiness_attraction_floor=14,
            readiness_comfort_floor=18,
        )

    @classmethod
    def objective_v2(cls) -> JudgeRuleSet:
        target = cls.early_clear_v3()
        return cls(
            version=JUDGE_RULE_SET_VERSION_V2,
            metric_catalog_version=METRIC_CATALOG_VERSION_V2,
            chapter_outcome_evaluator_version=CHAPTER_OUTCOME_EVALUATOR_VERSION_V2,
            turn_limit=target.turn_limit,
            minimum_scores=target.minimum_scores,
            minimum_meaningful_turns=target.minimum_meaningful_turns,
            minimum_distinct_positive_reasons=target.minimum_distinct_positive_reasons,
            required_flags=target.required_flags,
            required_objective_keys=target.required_objective_keys,
            terminal_blockers=target.terminal_blockers,
            readiness_minimum_positive_meaningful_turns=(
                target.readiness_minimum_positive_meaningful_turns
            ),
            readiness_minimum_distinct_positive_reasons=(
                target.readiness_minimum_distinct_positive_reasons
            ),
            readiness_attraction_floor=target.readiness_attraction_floor,
            readiness_comfort_floor=target.readiness_comfort_floor,
        )

    @classmethod
    def legacy_v1(cls) -> JudgeRuleSet:
        target = cls.objective_v2()
        return cls(
            version=JUDGE_RULE_SET_VERSION_V1,
            metric_catalog_version=METRIC_CATALOG_VERSION_V1,
            chapter_outcome_evaluator_version=CHAPTER_OUTCOME_EVALUATOR_VERSION_V1,
            turn_limit=target.turn_limit,
            minimum_scores=target.minimum_scores,
            minimum_meaningful_turns=8,
            minimum_distinct_positive_reasons=3,
            required_flags=frozenset(
                {"SHARED_INTEREST_DISCOVERED", "NEXT_DATE_PROPOSAL_SUPPORTED"}
            ),
            required_objective_keys=frozenset(),
            terminal_blockers=target.terminal_blockers,
            readiness_minimum_positive_meaningful_turns=(
                target.readiness_minimum_positive_meaningful_turns
            ),
            readiness_minimum_distinct_positive_reasons=(
                target.readiness_minimum_distinct_positive_reasons
            ),
            readiness_attraction_floor=target.readiness_attraction_floor,
            readiness_comfort_floor=target.readiness_comfort_floor,
        )

    @classmethod
    def for_evaluator_version(cls, version: str) -> JudgeRuleSet:
        if version == CHAPTER_OUTCOME_EVALUATOR_VERSION_V1:
            return cls.legacy_v1()
        if version == CHAPTER_OUTCOME_EVALUATOR_VERSION_V2:
            return cls.objective_v2()
        if version == CHAPTER_OUTCOME_EVALUATOR_VERSION_V3:
            return cls.early_clear_v3()
        raise ValueError(f"unsupported chapter outcome evaluator: {version}")


@dataclass(frozen=True, slots=True)
class JudgeMetrics:
    scores: tuple[tuple[RelationshipAxis, int], ...]
    positive_meaningful_turns: int
    distinct_positive_reasons: tuple[str, ...]
    flags: tuple[str, ...]
    objective_keys: tuple[str, ...]
    objective_ledger_digest: str | None
    terminal_blockers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class JudgeDecision:
    outcome: ChapterOutcome
    reason_codes: tuple[str, ...]
    metrics: JudgeMetrics
    objective_key: str
    unlocked_objective_key: str | None
    completion_action: ChapterCompletionAction
    target_stage: Stage | None
    next_chapter_uid: UUID | None
    digest: str

    def __post_init__(self) -> None:
        if self.next_chapter_uid is not None and not isinstance(
            self.next_chapter_uid, UUID
        ):
            raise TypeError("next_chapter_uid must be a UUID or None")
