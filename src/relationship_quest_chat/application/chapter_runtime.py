from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    BeatDefinition,
    ChapterContract,
)
from relationship_quest_chat.domain.chapter.models import (
    ChapterStatus,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.chapter.snapshot import (
    AssessmentSubmission,
    BeatResolution,
    ChapterSnapshot,
    ChapterSnapshotError,
    DialogueTurn,
    FinalProposal,
    initial_snapshot,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
)
from relationship_quest_chat.domain.objective.engine import ObjectiveEventEngine
from relationship_quest_chat.domain.objective.models import (
    NEXT_DATE_CONFIRMED_MUSICAL,
    ObjectiveAct,
    ObjectiveActor,
    ObjectiveEventCandidate,
)
from relationship_quest_chat.domain.relationship.engine import RelationshipEngine
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.engine import TopicEventEngine
from relationship_quest_chat.domain.topic.models import TopicEventKind, TopicEventLedger

SPLIT_RUNTIME_CONTRACT_VERSION = (
    "split-dialogue-async-assessment-final-settlement-v1"
)

# `BeatResolution.variant` values. Kept as plain string literals (not a shared enum)
# to match the split prompt bundle's `beat_instructions` dict-key convention
# (`SHOW_BEGINS.<variant>`, see `domain.prompting.split.dialogue_turn_block`) for the
# same two variants.
BEAT_VARIANT_WITH_SELECTION = "WITH_SELECTION"
BEAT_VARIANT_DEFAULT_PICK = "DEFAULT_PICK"


class ChapterRuntimeViolation(ValueError):
    """Raised when a split-runtime state transition violates the chapter contract."""


class ChapterRuntime:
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
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        opening_dialogue: str | None = None,
    ) -> ChapterSnapshot:
        try:
            return initial_snapshot(
                run_id,
                contract=contract,
                assets=assets,
                template=template,
                initial_state=initial_state,
                opening_dialogue=opening_dialogue,
            )
        except ChapterSnapshotError as exc:
            raise ChapterRuntimeViolation(str(exc)) from exc

    def commit_dialogue(
        self,
        snapshot: ChapterSnapshot,
        *,
        user_message: str,
        character_dialogue: str,
    ) -> ChapterSnapshot:
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation(
                f"dialogue cannot be committed while chapter is {snapshot.status.value}"
            )
        turn_no = len(snapshot.dialogue_turns) + 1
        if turn_no > snapshot.contract.turn_limit:
            raise ChapterRuntimeViolation("dialogue exceeds the chapter turn limit")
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
        snapshot: ChapterSnapshot,
        *,
        beat_id: str,
    ) -> ChapterSnapshot:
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
            raise ChapterRuntimeViolation(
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
        snapshot: ChapterSnapshot,
        *,
        turn_no: int,
        assessment: TurnAssessment,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> ChapterSnapshot:
        """`relationship_rules`는 이 run이 pin한 규칙표다(파이프라인의
        `relationship_rules`). 주지 않으면 생성자 엔진(v1)을 쓴다 — 서빙 호출부는 항상
        넘기고, 기본값은 규칙표를 명시하지 않는 기존 테스트·평가 경로를 위한 것이다.
        """
        if snapshot.status not in {ChapterStatus.ACTIVE, ChapterStatus.RESOLVING}:
            raise ChapterRuntimeViolation("completed chapter cannot accept assessment")
        if turn_no < 1 or turn_no > len(snapshot.dialogue_turns):
            raise ChapterRuntimeViolation("assessment has no committed dialogue turn")
        existing = {
            submission.turn_no: submission.assessment
            for submission in snapshot.assessment_submissions
        }
        if turn_no in existing:
            if existing[turn_no] == assessment:
                return snapshot
            raise ChapterRuntimeViolation("conflicting assessment for the same turn")
        submissions = tuple(
            sorted(
                (
                    *snapshot.assessment_submissions,
                    AssessmentSubmission(turn_no=turn_no, assessment=assessment),
                ),
                key=lambda submission: submission.turn_no,
            )
        )
        engine = (
            self._relationship_engine
            if relationship_rules is None
            else RelationshipEngine(relationship_rules)
        )
        return self._project_contiguous(
            replace(snapshot, assessment_submissions=submissions), engine=engine
        )

    def begin_final_proposal(
        self,
        snapshot: ChapterSnapshot,
        *,
        user_message: str,
        evidence: str,
    ) -> ChapterSnapshot:
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation("final proposal requires an ACTIVE chapter")
        proposal_turn = len(snapshot.dialogue_turns) + 1
        if proposal_turn > snapshot.contract.turn_limit:
            raise ChapterRuntimeViolation("final proposal exceeds the chapter turn limit")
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

    def settle(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        if (
            snapshot.status is ChapterStatus.COMPLETED
            and snapshot.settlement is not None
        ):
            return snapshot
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise ChapterRuntimeViolation("settlement requires a RESOLVING chapter")
        if snapshot.settlement_cutoff_turn is None:
            raise ChapterRuntimeViolation("settlement requires a cutoff turn")
        proposal_present = snapshot.final_proposal is not None
        if not proposal_present and (
            len(snapshot.dialogue_turns) != snapshot.contract.turn_limit
            or snapshot.settlement_cutoff_turn != snapshot.contract.turn_limit
        ):
            raise ChapterRuntimeViolation(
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
        snapshot: ChapterSnapshot,
        *,
        final_character_dialogue: str,
    ) -> ChapterSnapshot:
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise ChapterRuntimeViolation("completion requires a RESOLVING chapter")
        if snapshot.final_proposal is None or snapshot.settlement is None:
            raise ChapterRuntimeViolation("completion requires a settled final proposal")
        if snapshot.settlement.required_character_act is None:
            raise ChapterRuntimeViolation("proposal settlement requires a character act")
        dialogue = final_character_dialogue.strip()
        if not dialogue:
            raise ChapterRuntimeViolation("final character dialogue must not be empty")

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
                raise ChapterRuntimeViolation("PASS completion did not confirm the objective")
            if snapshot.settlement.outcome.value != "PASS" and confirmed:
                raise ChapterRuntimeViolation("non-PASS completion confirmed the objective")
        return replace(
            snapshot,
            status=ChapterStatus.COMPLETED,
            objective_ledger=objective_ledger,
            final_character_dialogue=dialogue,
            completion_events=snapshot.contract.completion_events,
        )

    def _project_contiguous(
        self,
        snapshot: ChapterSnapshot,
        *,
        engine: RelationshipEngine | None = None,
    ) -> ChapterSnapshot:
        relationship_engine = engine or self._relationship_engine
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
            transition = relationship_engine.apply(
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
    raise ChapterRuntimeViolation(f"chapter contract has no beat: {beat_id}")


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
    raise ChapterRuntimeViolation("chapter assets have no default activity candidate")


__all__ = [
    "AssessmentSubmission",
    "BEAT_VARIANT_DEFAULT_PICK",
    "BEAT_VARIANT_WITH_SELECTION",
    "BeatResolution",
    "ChapterRuntime",
    "ChapterRuntimeViolation",
    "ChapterSnapshot",
    "DialogueTurn",
    "FinalProposal",
    "SPLIT_RUNTIME_CONTRACT_VERSION",
]
