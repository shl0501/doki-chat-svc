from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterStatus,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FinalSettlementDecision,
    FinalSettlementJudge,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    load_chapter_assets,
)
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
    ObjectiveActivity,
    ObjectiveActor,
    ObjectiveEventCandidate,
    ObjectiveEventLedger,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.topic.engine import TopicEventEngine
from relationship_quest_chat.domain.topic.models import TopicEventLedger

SPLIT_RUNTIME_CONTRACT_VERSION = (
    "split-dialogue-async-assessment-final-settlement-v1"
)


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

    @property
    def pending_assessment_turns(self) -> tuple[int, ...]:
        return tuple(
            turn.turn_no
            for turn in self.dialogue_turns
            if turn.turn_no > self.assessed_through_turn
        )


class SplitChapterRuntime:
    """Pure application service modeling dialogue-first, async-assessment chapter flow."""

    def __init__(self) -> None:
        self._relationship_engine = RelationshipEngine()
        self._topic_engine = TopicEventEngine()
        self._objective_engine = ObjectiveEventEngine()
        self._settlement_judge = FinalSettlementJudge()

    def start(
        self,
        run_id: str,
        *,
        template: CoreChapterTemplate | None = None,
        initial_state: RelationshipState | None = None,
        contract: ChapterContract | None = None,
        assets: ChapterPromptAssets | None = None,
    ) -> SplitChapterSnapshot:
        if not run_id.strip():
            raise SplitRuntimeViolation("run_id must not be empty")
        chapter_template = template or CoreChapterTemplate.bootstrap()
        chapter_contract = contract or first_meeting_contract()
        chapter_assets = (
            assets if assets is not None else load_chapter_assets(chapter_contract.chapter_id)
        )
        state = initial_state or RelationshipState()
        if state.stage is not chapter_template.entry_stage:
            raise SplitRuntimeViolation("chapter entry stage does not match relationship state")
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
        if turn_no > snapshot.template.turn_limit:
            raise SplitRuntimeViolation("dialogue exceeds the chapter turn limit")
        turn = DialogueTurn(
            turn_no=turn_no,
            user_message=user_message.strip(),
            character_dialogue=character_dialogue.strip(),
        )
        turns = (*snapshot.dialogue_turns, turn)
        if turn_no == snapshot.template.turn_limit:
            return replace(
                snapshot,
                status=ChapterStatus.RESOLVING,
                dialogue_turns=turns,
                settlement_cutoff_turn=turn_no,
            )
        return replace(snapshot, dialogue_turns=turns)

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
        if proposal_turn > snapshot.template.turn_limit:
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
            len(snapshot.dialogue_turns) != snapshot.template.turn_limit
            or snapshot.settlement_cutoff_turn != snapshot.template.turn_limit
        ):
            raise SplitRuntimeViolation(
                "settlement without a proposal requires exhausted turn budget"
            )
        if snapshot.settlement is not None:
            return snapshot
        decision = self._settlement_judge.decide(
            template=snapshot.template,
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
        candidates = (
            ObjectiveEventCandidate(
                activity=ObjectiveActivity.MUSICAL,
                act=ObjectiveAct.PROPOSE,
                actor=ObjectiveActor.USER,
                evidence=snapshot.final_proposal.evidence,
            ),
            ObjectiveEventCandidate(
                activity=ObjectiveActivity.MUSICAL,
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
