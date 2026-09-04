from __future__ import annotations

from dataclasses import replace
from uuid import UUID

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import (
    ChapterStatus,
    CoreChapterTemplate,
)
from relationship_quest_chat.domain.chapter.settlement import ChapterSettlementJudge
from relationship_quest_chat.domain.chapter.snapshot import (
    AssessmentSubmission,
    ChapterSnapshot,
    ChapterSnapshotError,
    DialogueTurn,
    FinalProposal,
    initial_snapshot,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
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

SPLIT_RUNTIME_CONTRACT_VERSION = (
    "split-dialogue-async-assessment-final-settlement-v1"
)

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

    def pin_opening(self, snapshot: ChapterSnapshot, dialogue: str) -> ChapterSnapshot:
        text = dialogue.strip()
        if not text:
            raise ChapterRuntimeViolation("opening dialogue must not be empty")
        current = snapshot.opening_dialogue
        if current is None:
            return replace(snapshot, opening_dialogue=text)
        if current.strip() == text:
            return snapshot
        raise ChapterRuntimeViolation("conflicting opening dialogue")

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
        limit = snapshot.contract.turn_limit
        if limit is not None and turn_no > limit:
            raise ChapterRuntimeViolation("dialogue exceeds the chapter turn limit")
        turn = DialogueTurn(
            turn_no=turn_no,
            user_message=user_message.strip(),
            character_dialogue=character_dialogue.strip(),
        )
        turns = (*snapshot.dialogue_turns, turn)
        if limit is not None and turn_no == limit:
            return replace(
                snapshot,
                status=ChapterStatus.RESOLVING,
                dialogue_turns=turns,
                settlement_cutoff_turn=turn_no,
            )
        return replace(snapshot, dialogue_turns=turns)

    def end_without_settlement(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        """정산할 것이 없는(게이트 없는) 챕터를 닫는다 — 통화 끊기.

        정산도 최종 대사도 objective 기록도 없이, run은 실제로 주고받은 일반 턴만
        그대로 유지한다. COMPLETED에서는 멱등이다.
        """
        if snapshot.contract.gate_table is not None:
            raise ChapterRuntimeViolation(
                "this chapter requires a settlement to complete"
            )
        if snapshot.status is ChapterStatus.COMPLETED:
            return snapshot
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation(
                f"cannot end a chapter that is {snapshot.status.value}"
            )
        return replace(snapshot, status=ChapterStatus.COMPLETED)

    def abandon_without_settlement(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        """정산 전인 챕터 도전을 포기하고 재도전 가능한 상태로 닫는다.

        턴 예산을 모두 써 `RESOLVING`에 들어갔더라도 아직 proposal/settlement가
        시작되지 않았다면 포기할 수 있다. 이때 정산용 cutoff는 함께 폐기한다.
        """
        if snapshot.contract.gate_table is None:
            raise ChapterRuntimeViolation("free chat uses /end")
        if snapshot.status is ChapterStatus.ABANDONED:
            return snapshot
        if snapshot.final_proposal is not None or snapshot.settlement is not None:
            raise ChapterRuntimeViolation("terminal resolution has started")
        if snapshot.status not in {ChapterStatus.ACTIVE, ChapterStatus.RESOLVING}:
            raise ChapterRuntimeViolation(
                f"cannot abandon a chapter that is {snapshot.status.value}"
            )
        return replace(
            snapshot,
            status=ChapterStatus.ABANDONED,
            settlement_cutoff_turn=None,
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

    def begin_finalization(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        """Close input for a terminal *command* — a finalize with no user proposal text.

        Unlike `begin_final_proposal`, this consumes no turn and records no
        `FinalProposal`: the terminal action is the command itself, so there is no
        user utterance to attribute and nothing to append to the transcript. A run
        already closed by turn exhaustion is accepted unchanged (idempotent), which
        is what lets a finalize arrive after the budget ran out.
        """
        if snapshot.status is ChapterStatus.RESOLVING:
            if snapshot.settlement_cutoff_turn is None:
                raise ChapterRuntimeViolation(
                    "resolving finalization requires a cutoff turn"
                )
            if snapshot.final_proposal is not None:
                raise ChapterRuntimeViolation(
                    "dialogue proposal uses the proposal completion path"
                )
            return snapshot
        if snapshot.status is not ChapterStatus.ACTIVE:
            raise ChapterRuntimeViolation(
                "finalization requires an ACTIVE or RESOLVING chapter"
            )
        return replace(
            snapshot,
            status=ChapterStatus.RESOLVING,
            settlement_cutoff_turn=len(snapshot.dialogue_turns),
        )

    def settle(
        self,
        snapshot: ChapterSnapshot,
        *,
        terminal_action_present: bool | None = None,
        next_chapter_uid: UUID | None = None,
    ) -> ChapterSnapshot:
        """`terminal_action_present` names the terminal action in the general case.

        A dialogue proposal is one such action, and it stays the default: when the
        caller says nothing, presence is read off `final_proposal` exactly as before,
        so every legacy and evaluation caller keeps its behavior. A finalize command
        carries no `FinalProposal`, so it passes `True` explicitly.
        """
        if (
            snapshot.status is ChapterStatus.COMPLETED
            and snapshot.settlement is not None
        ):
            return snapshot
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise ChapterRuntimeViolation("settlement requires a RESOLVING chapter")
        if snapshot.settlement_cutoff_turn is None:
            raise ChapterRuntimeViolation("settlement requires a cutoff turn")
        if terminal_action_present is None:
            terminal_action_present = snapshot.final_proposal is not None
        if not terminal_action_present and (
            len(snapshot.dialogue_turns) != snapshot.contract.turn_limit
            or snapshot.settlement_cutoff_turn != snapshot.contract.turn_limit
        ):
            raise ChapterRuntimeViolation(
                "settlement without a terminal action requires exhausted turn budget"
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
            proposal_present=terminal_action_present,
            next_chapter_uid=next_chapter_uid,
        )
        return replace(
            snapshot,
            status=(
                ChapterStatus.RESOLVING
                if terminal_action_present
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

    def complete_without_dialogue(self, snapshot: ChapterSnapshot) -> ChapterSnapshot:
        """Close a command-settled chapter without inventing a final character line.

        `complete()` writes objective records whose evidence is the final dialogue and
        the user's proposal. A finalize command has neither, so this path records no
        objective event at all rather than fabricating evidence for one: the ledger
        keeps only what the assessed turns actually produced.

        `completion_events` is left empty for the same reason. A contract's events
        describe the terminal exchange itself (ch1's are `USER/PROPOSE:MUSICAL` and the
        character's reply to it); copying them here would assert a user proposal that
        never happened. It would also make the snapshot unrepresentable in storage,
        whose derivation rule is "events only when a final dialogue exists". The
        settlement — its outcome, target stage, and reason codes — remains the
        authority on what the chapter decided.
        """
        if snapshot.status is not ChapterStatus.RESOLVING:
            raise ChapterRuntimeViolation("completion requires a RESOLVING chapter")
        if snapshot.settlement is None:
            raise ChapterRuntimeViolation("completion requires a settlement")
        if (
            snapshot.final_proposal is not None
            or snapshot.final_character_dialogue is not None
        ):
            raise ChapterRuntimeViolation(
                "dialogue completion uses the proposal completion path"
            )
        return replace(snapshot, status=ChapterStatus.COMPLETED)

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


__all__ = [
    "AssessmentSubmission",
    "ChapterRuntime",
    "ChapterRuntimeViolation",
    "ChapterSnapshot",
    "DialogueTurn",
    "FinalProposal",
    "SPLIT_RUNTIME_CONTRACT_VERSION",
]
