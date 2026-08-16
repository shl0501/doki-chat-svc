"""Chapter run snapshot value objects.

These types are the persistence/runtime contract. Ports and storage adapters
read them; they must not import application.
"""

from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterStatus, CoreChapterTemplate
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
)
from relationship_quest_chat.domain.objective.models import ObjectiveEventLedger
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.topic.models import TopicEventLedger


class ChapterSnapshotError(ValueError):
    """Raised when an initial snapshot cannot be assembled from the given inputs."""


@dataclass(frozen=True, slots=True)
class DialogueTurn:
    turn_no: int
    user_message: str
    character_dialogue: str

    def __post_init__(self) -> None:
        if self.turn_no < 1:
            raise ValueError("dialogue turn number must be positive")
        if not self.user_message.strip() or not self.character_dialogue.strip():
            raise ValueError("dialogue turn messages must not be empty")


@dataclass(frozen=True, slots=True)
class AssessmentSubmission:
    turn_no: int
    assessment: TurnAssessment


@dataclass(frozen=True, slots=True)
class FinalProposal:
    turn_no: int
    user_message: str
    evidence: str

    def __post_init__(self) -> None:
        if self.turn_no < 1:
            raise ValueError("final proposal turn must be positive")
        message = self.user_message.strip()
        evidence = self.evidence.strip()
        if not message or not evidence:
            raise ValueError("final proposal message and evidence must not be empty")
        if evidence not in message:
            raise ValueError("final proposal evidence must be in the user message")


@dataclass(frozen=True, slots=True)
class BeatResolution:
    """A chapter beat's deterministically pinned dialogue variant and activity.

    Produced once, by `SplitChapterRuntime.resolve_beat`, right before the character
    dialogue for the beat's trigger turn is generated — never recomputed afterward.
    """

    beat_id: str
    variant: str
    todays_activity: ActivityCandidate


@dataclass(frozen=True, slots=True)
class ChapterSnapshot:
    run_id: str
    template: CoreChapterTemplate
    status: ChapterStatus
    dialogue_turns: tuple[DialogueTurn, ...]
    assessment_submissions: tuple[AssessmentSubmission, ...]
    assessed_through_turn: int
    state: RelationshipState
    evidence_ledger: EvidenceLedger
    topic_ledger: TopicEventLedger
    objective_ledger: ObjectiveEventLedger
    contract: ChapterContract
    assets: ChapterPromptAssets
    final_proposal: FinalProposal | None = None
    settlement_cutoff_turn: int | None = None
    settlement: FinalSettlementDecision | None = None
    final_character_dialogue: str | None = None
    beat_resolutions: tuple[BeatResolution, ...] = ()
    # Set by `complete()` to `contract.completion_events` — a contract-sourced record of
    # what fired, independent of `objective_ledger`'s MUSICAL-only pacing model (which
    # chapters without an `objective_activity`, e.g. ch2, never populate).
    completion_events: tuple[str, ...] = ()
    opening_dialogue: str | None = None

    @property
    def pending_assessment_turns(self) -> tuple[int, ...]:
        return tuple(
            turn.turn_no
            for turn in self.dialogue_turns
            if turn.turn_no > self.assessed_through_turn
        )

    def beat_resolution(self, beat_id: str) -> BeatResolution | None:
        for resolution in self.beat_resolutions:
            if resolution.beat_id == beat_id:
                return resolution
        return None


def initial_snapshot(
    run_id: str,
    *,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    template: CoreChapterTemplate | None = None,
    initial_state: RelationshipState | None = None,
    opening_dialogue: str | None = None,
) -> ChapterSnapshot:
    """Assemble an empty ACTIVE snapshot. Does not construct engines."""

    if not run_id.strip():
        raise ChapterSnapshotError("run_id must not be empty")
    chapter_template = template or CoreChapterTemplate.bootstrap()
    # Only the original ch1 call shape keeps the implicit STRANGER default. Later
    # chapters must carry their predecessor-derived state explicitly; silently
    # manufacturing STRANGER for an ACQUAINTANCE/FLIRTING entry would discard the
    # canonical stage transition before prompt compilation begins.
    if initial_state is None:
        default_state = RelationshipState()
        if (
            contract.chapter_id != "FIRST_MEETING_CAFE"
            or contract.entry_stage is not default_state.stage
        ):
            raise ChapterSnapshotError(
                "chapter requires an explicit initial_state matching its entry stage"
            )
        state = default_state
    elif initial_state.stage is not contract.entry_stage:
        raise ChapterSnapshotError("chapter entry stage does not match relationship state")
    else:
        state = initial_state
    return ChapterSnapshot(
        run_id=run_id,
        template=chapter_template,
        status=ChapterStatus.ACTIVE,
        dialogue_turns=(),
        assessment_submissions=(),
        assessed_through_turn=0,
        state=state,
        evidence_ledger=EvidenceLedger(run_id=run_id),
        topic_ledger=TopicEventLedger(run_id=run_id),
        objective_ledger=ObjectiveEventLedger(run_id=run_id),
        contract=contract,
        assets=assets,
        opening_dialogue=opening_dialogue,
    )


# One-cycle alias (hex alignment C). New code imports `ChapterSnapshot`.
SplitChapterSnapshot = ChapterSnapshot

__all__ = [
    "AssessmentSubmission",
    "BeatResolution",
    "ChapterSnapshot",
    "ChapterSnapshotError",
    "DialogueTurn",
    "FinalProposal",
    "SplitChapterSnapshot",
    "initial_snapshot",
]
