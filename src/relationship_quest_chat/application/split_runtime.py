from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    BeatDefinition,
    ChapterContract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterStatus,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.chapter.settlement import (
    ChapterSettlementJudge,
    FinalSettlementDecision,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
    load_chapter_assets,
)
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
    ObjectiveActor,
    ObjectiveEventCandidate,
    ObjectiveEventLedger,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.engine import TopicEventEngine
from relationship_quest_chat.domain.topic.models import TopicEventKind, TopicEventLedger

SPLIT_RUNTIME_CONTRACT_VERSION = (
    "split-dialogue-async-assessment-final-settlement-v1"
)

# `BeatResolution.variant` values. Kept as plain string literals (not a shared enum)
# to match `domain.prompting.split.SHOW_BEGINS_TURN_BLOCKS`'s existing dict-key
# convention for the same two variants.
BEAT_VARIANT_WITH_SELECTION = "WITH_SELECTION"
BEAT_VARIANT_DEFAULT_PICK = "DEFAULT_PICK"


class SplitRuntimeViolation(ValueError):
    """Raised when a split-runtime state transition violates the chapter contract."""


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
class SplitChapterSnapshot:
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


class SplitChapterRuntime:
    """Pure application service modeling dialogue-first, async-assessment chapter flow."""

    def __init__(self, *, relationship_rules: RelationshipRuleSet | None = None) -> None:
        self._relationship_engine = RelationshipEngine(relationship_rules)
        self._topic_engine = TopicEventEngine()
        self._objective_engine = ObjectiveEventEngine()
        self._settlement_judge = ChapterSettlementJudge()

    def start(
        self,
        run_id: str,
        *,
        template: CoreChapterTemplate | None = None,
        initial_state: RelationshipState | None = None,
        contract: ChapterContract | None = None,
        assets: ChapterPromptAssets | None = None,
        opening_dialogue: str | None = None,
    ) -> SplitChapterSnapshot:
        if not run_id.strip():
            raise SplitRuntimeViolation("run_id must not be empty")
        chapter_template = template or CoreChapterTemplate.bootstrap()
        chapter_contract = contract or first_meeting_contract()
        chapter_assets = (
            assets if assets is not None else load_chapter_assets(chapter_contract.chapter_id)
        )
        # Only the original ch1 call shape keeps the implicit STRANGER default. Later
        # chapters must carry their predecessor-derived state explicitly; silently
        # manufacturing STRANGER for an ACQUAINTANCE/FLIRTING entry would discard the
        # canonical stage transition before prompt compilation begins.
        if initial_state is None:
            default_state = RelationshipState()
            if (
                chapter_contract.chapter_id != "FIRST_MEETING_CAFE"
                or chapter_contract.entry_stage is not default_state.stage
            ):
                raise SplitRuntimeViolation(
                    "chapter requires an explicit initial_state matching its entry stage"
                )
            state = default_state
        elif initial_state.stage is not chapter_contract.entry_stage:
            raise SplitRuntimeViolation(
                "chapter entry stage does not match relationship state"
            )
        else:
            state = initial_state
        return SplitChapterSnapshot(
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
            contract=chapter_contract,
            assets=chapter_assets,
            opening_dialogue=opening_dialogue,
        )

    def commit_dialogue(
        self,
        snapshot: SplitChapterSnapshot,
        *,
        user_message: str,
        character_dialogue: str,
    ) -> SplitChapterSnapshot:
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise SplitRuntimeViolation(
                f"dialogue cannot be committed while chapter is {snapshot.status.value}"
            )
        turn_no = len(snapshot.dialogue_turns) + 1
        if turn_no > snapshot.contract.turn_limit:
            raise SplitRuntimeViolation("dialogue exceeds the chapter turn limit")
        turn = DialogueTurn(
            turn_no=turn_no,
            user_message=user_message.strip(),
            character_dialogue=character_dialogue.strip(),
        )
        turns = (*snapshot.dialogue_turns, turn)
        if turn_no == snapshot.contract.turn_limit:
            return replace(
                snapshot,
                status=ChapterStatus.RESOLVING,
                dialogue_turns=turns,
                settlement_cutoff_turn=turn_no,
            )
        return replace(snapshot, dialogue_turns=turns)

    def resolve_beat(
        self,
        snapshot: SplitChapterSnapshot,
        *,
        beat_id: str,
    ) -> SplitChapterSnapshot:
        """Deterministically resolve and pin one chapter beat's dialogue variant.

        Must be called right before the character dialogue for the beat's trigger turn
        is generated (user turn N == `beat.trigger_response_no`): projected
        `OPTION_SELECTED` topic events within `beat.selection_window_last_turn` select
        `WITH_SELECTION` and that candidate; otherwise the beat resolves `DEFAULT_PICK`
        with the chapter's default activity candidate.

        Idempotent and forward-only: once `beat_id` has a pinned resolution, calling
        this again is a no-op, even if more `OPTION_SELECTED` events are projected
        afterward for turns inside the selection window. This pin-once check — not the
        topic ledger or the assessment projector — is where the PRD's "늦게 project된
        선택은 소급 변경하지 않는다" invariant lives.
        """
        if snapshot.beat_resolution(beat_id) is not None:
            return snapshot
        beat = _beat_definition(snapshot.contract, beat_id)
        trigger_turn_no = len(snapshot.dialogue_turns) + 1
        if trigger_turn_no != beat.trigger_response_no:
            raise SplitRuntimeViolation(
                "beat resolution requested outside its trigger response turn"
            )
        selected = _selected_activity_candidate(
            topic_ledger=snapshot.topic_ledger,
            selection_window_last_turn=beat.selection_window_last_turn,
            candidates=snapshot.assets.activity_candidates,
        )
        if selected is not None:
            resolution = BeatResolution(
                beat_id=beat_id,
                variant=BEAT_VARIANT_WITH_SELECTION,
                todays_activity=selected,
            )
        else:
            resolution = BeatResolution(
                beat_id=beat_id,
                variant=BEAT_VARIANT_DEFAULT_PICK,
                todays_activity=_default_activity_candidate(
                    snapshot.assets.activity_candidates
                ),
            )
        return replace(
            snapshot, beat_resolutions=(*snapshot.beat_resolutions, resolution)
        )

    def submit_assessment(
        self,
        snapshot: SplitChapterSnapshot,
        *,
        turn_no: int,
        assessment: TurnAssessment,
    ) -> SplitChapterSnapshot:
        if snapshot.status not in {ChapterStatus.ACTIVE, ChapterStatus.RESOLVING}:
            raise SplitRuntimeViolation("completed chapter cannot accept assessment")
        if turn_no < 1 or turn_no > len(snapshot.dialogue_turns):
            raise SplitRuntimeViolation("assessment has no committed dialogue turn")
        existing = {
            submission.turn_no: submission.assessment
            for submission in snapshot.assessment_submissions
        }
        if turn_no in existing:
            if existing[turn_no] == assessment:
                return snapshot
            raise SplitRuntimeViolation("conflicting assessment for the same turn")
        submissions = tuple(
            sorted(
                (
                    *snapshot.assessment_submissions,
                    AssessmentSubmission(turn_no=turn_no, assessment=assessment),
                ),
                key=lambda submission: submission.turn_no,
            )
        )
        return self._project_contiguous(
            replace(snapshot, assessment_submissions=submissions)
        )

    def begin_final_proposal(
        self,
        snapshot: SplitChapterSnapshot,
        *,
        user_message: str,
        evidence: str,
    ) -> SplitChapterSnapshot:
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise SplitRuntimeViolation("final proposal requires an ACTIVE chapter")
        proposal_turn = len(snapshot.dialogue_turns) + 1
        if proposal_turn > snapshot.contract.turn_limit:
            raise SplitRuntimeViolation("final proposal exceeds the chapter turn limit")
        proposal = FinalProposal(
            turn_no=proposal_turn,
            user_message=user_message,
            evidence=evidence,
        )
        return replace(
            snapshot,
            status=ChapterStatus.RESOLVING,
            final_proposal=proposal,
            settlement_cutoff_turn=proposal_turn - 1,
        )

    def settle(self, snapshot: SplitChapterSnapshot) -> SplitChapterSnapshot:
        if (
            snapshot.status is ChapterStatus.COMPLETED
            and snapshot.settlement is not None
        ):
            return snapshot
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise SplitRuntimeViolation("settlement requires a RESOLVING chapter")
        if snapshot.settlement_cutoff_turn is None:
            raise SplitRuntimeViolation("settlement requires a cutoff turn")
        proposal_present = snapshot.final_proposal is not None
        if not proposal_present and (
            len(snapshot.dialogue_turns) != snapshot.contract.turn_limit
            or snapshot.settlement_cutoff_turn != snapshot.contract.turn_limit
        ):
            raise SplitRuntimeViolation(
                "settlement without a proposal requires exhausted turn budget"
            )
        if snapshot.settlement is not None:
            return snapshot
        decision = self._settlement_judge.decide(
            contract=snapshot.contract,
            state_before_proposal=snapshot.state,
            evidence_ledger=snapshot.evidence_ledger,
            topic_ledger=snapshot.topic_ledger,
            assessed_through_turn=snapshot.assessed_through_turn,
            settlement_cutoff_turn=snapshot.settlement_cutoff_turn,
            proposal_present=proposal_present,
        )
        return replace(
            snapshot,
            status=(
                ChapterStatus.RESOLVING
                if proposal_present
                else ChapterStatus.COMPLETED
            ),
            settlement=decision,
        )

    def complete(
        self,
        snapshot: SplitChapterSnapshot,
        *,
        final_character_dialogue: str,
    ) -> SplitChapterSnapshot:
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise SplitRuntimeViolation("completion requires a RESOLVING chapter")
        if snapshot.final_proposal is None or snapshot.settlement is None:
            raise SplitRuntimeViolation("completion requires a settled final proposal")
        if snapshot.settlement.required_character_act is None:
            raise SplitRuntimeViolation("proposal settlement requires a character act")
        dialogue = final_character_dialogue.strip()
        if not dialogue:
            raise SplitRuntimeViolation("final character dialogue must not be empty")

        # Contract-driven: only chapters that negotiate an activity through
        # `ObjectiveEventLedger` (ch1's musical outing) build candidates and run the
        # MUSICAL-specific confirmation check. Chapters without one (ch2's
        # mutual-interest confirmation has no activity being proposed) leave the
        # objective ledger untouched — there is no honest `ObjectiveActivity` to record.
        objective_activity = snapshot.contract.objective_activity
        candidates: tuple[ObjectiveEventCandidate, ...] = ()
        if objective_activity is not None:
            candidates = (
                ObjectiveEventCandidate(
                    activity=objective_activity,
                    act=ObjectiveAct.PROPOSE,
                    actor=ObjectiveActor.USER,
                    evidence=snapshot.final_proposal.evidence,
                ),
                ObjectiveEventCandidate(
                    activity=objective_activity,
                    act=snapshot.settlement.required_character_act,
                    actor=ObjectiveActor.CHARACTER,
                    evidence=dialogue,
                ),
            )
        objective_ledger = self._objective_engine.apply(
            run_id=snapshot.run_id,
            turn_no=snapshot.final_proposal.turn_no,
            ledger=snapshot.objective_ledger,
            candidates=candidates,
            user_message=snapshot.final_proposal.user_message,
            character_dialogue=dialogue,
        )
        if objective_activity is not None:
            confirmed = NEXT_DATE_CONFIRMED_MUSICAL in objective_ledger.objective_keys
            if snapshot.settlement.outcome.value == "PASS" and not confirmed:
                raise SplitRuntimeViolation("PASS completion did not confirm the objective")
            if snapshot.settlement.outcome.value != "PASS" and confirmed:
                raise SplitRuntimeViolation("non-PASS completion confirmed the objective")
        return replace(
            snapshot,
            status=ChapterStatus.COMPLETED,
            objective_ledger=objective_ledger,
            final_character_dialogue=dialogue,
            completion_events=snapshot.contract.completion_events,
        )

    def _project_contiguous(
        self, snapshot: SplitChapterSnapshot
    ) -> SplitChapterSnapshot:
        assessments = {
            submission.turn_no: submission.assessment
            for submission in snapshot.assessment_submissions
        }
        dialogue_by_turn = {turn.turn_no: turn for turn in snapshot.dialogue_turns}
        state = snapshot.state
        evidence_ledger = snapshot.evidence_ledger
        topic_ledger = snapshot.topic_ledger
        objective_ledger = snapshot.objective_ledger
        assessed_through = snapshot.assessed_through_turn
        while assessed_through + 1 in assessments:
            turn_no = assessed_through + 1
            turn = dialogue_by_turn[turn_no]
            assessment = assessments[turn_no]
            transition = self._relationship_engine.apply(
                run_id=snapshot.run_id,
                turn_no=turn_no,
                state=state,
                proposal=assessment.relationship_proposal(
                    dialogue=turn.character_dialogue
                ),
            )
            evidence_ledger = evidence_ledger.append(transition.evidence)
            topic_ledger = self._topic_engine.apply(
                run_id=snapshot.run_id,
                turn_no=turn_no,
                ledger=topic_ledger,
                candidates=assessment.topic_event_candidates,
                character_dialogue=turn.character_dialogue,
                user_message=turn.user_message,
                allowed_candidate_ids=frozenset(
                    candidate.candidate_id
                    for candidate in snapshot.assets.activity_candidates
                ),
            )
            objective_ledger = self._objective_engine.apply(
                run_id=snapshot.run_id,
                turn_no=turn_no,
                ledger=objective_ledger,
                candidates=(),
                user_message=turn.user_message,
                character_dialogue=turn.character_dialogue,
            )
            state = transition.after
            assessed_through = turn_no
        return replace(
            snapshot,
            assessed_through_turn=assessed_through,
            state=state,
            evidence_ledger=evidence_ledger,
            topic_ledger=topic_ledger,
            objective_ledger=objective_ledger,
        )


def _beat_definition(contract: ChapterContract, beat_id: str) -> BeatDefinition:
    for beat in contract.beats:
        if beat.beat_id == beat_id:
            return beat
    raise SplitRuntimeViolation(f"chapter contract has no beat: {beat_id}")


def _selected_activity_candidate(
    *,
    topic_ledger: TopicEventLedger,
    selection_window_last_turn: int,
    candidates: tuple[ActivityCandidate, ...],
) -> ActivityCandidate | None:
    by_id = {candidate.candidate_id: candidate for candidate in candidates}
    for record in topic_ledger.records:
        if (
            record.kind is TopicEventKind.OPTION_SELECTED
            and record.turn_no <= selection_window_last_turn
            and record.candidate_id in by_id
        ):
            return by_id[record.candidate_id]
    return None


def _default_activity_candidate(
    candidates: tuple[ActivityCandidate, ...],
) -> ActivityCandidate:
    for candidate in candidates:
        if candidate.is_default:
            return candidate
    raise SplitRuntimeViolation("chapter assets have no default activity candidate")
