"""In-memory chapter runs for POC — real SplitChapterRuntime + real split pipeline."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from relationship_quest_chat.application.split_generation import (
    SplitModelPipeline,
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
    SplitRuntimeViolation,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.settlement import FinalSettlementDecision
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_successful_chapter_archive,
    required_predecessor_chapter_ids,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.poc_api.chapters import chapter_spec
from relationship_quest_chat.poc_api.generation import PocPipelineFactory, character_pins
from relationship_quest_chat.ports.author import AuthorClientError


class PocGenerationFailure(RuntimeError):
    """A split-pipeline call exhausted its one-shot repair and stayed invalid.

    `stage` names which role failed (`"DIALOGUE"` | `"ASSESSMENT"` | `"FINAL_DIALOGUE"`)
    and `turn_unchanged` tells the caller whether anything was committed to the run's
    transcript before the failure — `True` for a dialogue-stage failure (nothing
    committed), `False` for an assessment-stage failure (the dialogue turn is already
    committed; the run now has a `pending_assessment` retried on the next `send_message`).
    """

    def __init__(self, *, stage: str, turn_unchanged: bool) -> None:
        self.stage = stage
        self.turn_unchanged = turn_unchanged
        super().__init__(
            f"POC split generation failed at stage={stage} (turn_unchanged={turn_unchanged})"
        )


@dataclass(frozen=True, slots=True)
class PendingAssessment:
    """A committed dialogue turn whose assessment call failed and still needs a
    retry — consumed and cleared on the run's next `send_message`."""

    turn_no: int
    user_message: str
    character_dialogue: str


@dataclass
class RunRecord:
    run_id: str
    character_id: str
    chapter_id: str
    quest_session_id: str
    snapshot: SplitChapterSnapshot
    # Required (no default) so every construction site — app and test — states its
    # pipeline explicitly; carryover-bookkeeping-only fabricated records may pass
    # `pipeline=None` since they never reach `send_message`.
    pipeline: SplitModelPipeline | None
    persona: PersonaSpecV5
    meeting_context: MeetingContext | None
    prev_axes: dict[str, int] = field(default_factory=dict)
    # Lineage (계보): the PASS archives of chapters this run's quest session already
    # completed, and — once this run itself completes with PASS — its own archive.
    prior_archives: tuple[ChapterDialogueArchive, ...] = ()
    pass_archive: ChapterDialogueArchive | None = None
    carryover_from_run_id: str | None = None
    pending_assessment: PendingAssessment | None = None
    # Set when a final-proposal turn's `generate_final_dialogue` call fails after
    # `begin_final_proposal`/`settle` already committed — the proposal must not be
    # resubmitted, so the next `send_message` (with ANY message) retries only the
    # final dialogue generation via `_retry_final`.
    pending_final: bool = False


class PocRunStore:
    def __init__(self, *, pipeline_factory: PocPipelineFactory | None = None) -> None:
        if pipeline_factory is None:
            raise RuntimeError(
                "PocRunStore requires a pipeline_factory — the synthetic dialogue/"
                "assessment path is removed; inject a real PocPipelineFactory "
                "(or a test double shaped like one)"
            )
        self._pipeline_factory = pipeline_factory
        self._runtime = SplitChapterRuntime()
        self._ch1_router = FinalProposalRouter()
        self._runs: dict[str, RunRecord] = {}

    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
    ) -> dict[str, Any]:
        character_pins(character_id)
        spec = chapter_spec(chapter_id)

        if carryover_from_run_id is not None:
            quest_session_id, prior_archives = self._resolve_carryover(
                character_id, chapter_id, carryover_from_run_id
            )
        else:
            quest_session_id = f"quest_{uuid.uuid4().hex[:12]}"
            prior_archives = ()

        resolved_meeting_context = _resolve_meeting_context(chapter_id, meeting_context)
        persona = self._pipeline_factory.persona_for(character_id)
        pipeline = self._pipeline_factory.make(character_id, chapter_id, prior_archives)

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        snapshot = self._runtime.start(
            run_id,
            contract=spec.contract_factory(),
            initial_state=spec.initial_state,
        )
        rec = RunRecord(
            run_id=run_id,
            character_id=character_id,
            chapter_id=chapter_id,
            quest_session_id=quest_session_id,
            snapshot=snapshot,
            pipeline=pipeline,
            persona=persona,
            meeting_context=resolved_meeting_context,
            prev_axes=_axes(snapshot.state),
            prior_archives=prior_archives,
            carryover_from_run_id=carryover_from_run_id,
        )
        self._runs[run_id] = rec
        return self._dto(rec, character_dialogue=None, route=None, reaction=None)

    def _resolve_carryover(
        self, character_id: str, chapter_id: str, from_run_id: str
    ) -> tuple[str, tuple[ChapterDialogueArchive, ...]]:
        required = required_predecessor_chapter_ids(chapter_id)
        if not required:
            raise ValueError("this chapter does not accept carryover")
        rec = self._runs.get(from_run_id)
        if rec is None:
            raise ValueError("carryover run not found")
        if rec.character_id != character_id:
            raise ValueError("carryover run belongs to a different characterId")
        if rec.pass_archive is None:
            raise ValueError("carryover run is not a PASS run")
        chain = (*rec.prior_archives, rec.pass_archive)
        if tuple(a.chapter_id for a in chain) != required:
            raise ValueError(
                "carryover chain does not satisfy required predecessors: "
                f"expected={required}, actual={tuple(a.chapter_id for a in chain)}"
            )
        return rec.quest_session_id, chain

    def carryover_options(self, character_id: str, chapter_id: str) -> dict[str, Any]:
        """List which existing runs' quest sessions could carry over into ``chapter_id``.

        Reuses `_resolve_carryover`'s validation per run rather than duplicating the
        eligibility checks — a run lands in `options` iff that call succeeds.
        """
        character_pins(character_id)  # raises ValueError for an unknown characterId
        chapter_spec(chapter_id)  # raises ValueError for an unknown chapterId
        options: list[dict[str, Any]] = []
        ineligible: list[dict[str, Any]] = []
        for run_id, rec in self._runs.items():
            if rec.character_id != character_id:
                continue
            try:
                self._resolve_carryover(character_id, chapter_id, run_id)
            except ValueError as exc:
                ineligible.append({"runId": run_id, "reason": str(exc)})
                continue
            assert rec.pass_archive is not None
            options.append(
                {
                    "runId": run_id,
                    "questSessionId": rec.quest_session_id,
                    "chapterId": rec.chapter_id,
                    "resultingStage": rec.pass_archive.resulting_stage.value,
                    # user/character 메시지 쌍의 개수 — 일반 turn과 terminal
                    # proposal/final 응답 쌍까지 포함한다(archive.messages 전체 절반).
                    "turnCount": len(rec.pass_archive.messages) // 2,
                    "eligible": True,
                }
            )
        return {"chapterId": chapter_id, "options": options, "ineligible": ineligible}

    def get(self, run_id: str) -> dict[str, Any]:
        rec = self._require(run_id)
        return self._dto(rec, character_dialogue=None, route=None, reaction=None)

    def send_message(self, run_id: str, user_message: str) -> dict[str, Any]:
        rec = self._require(run_id)
        if rec.pending_assessment is not None:
            # A prior send left a committed-but-unassessed turn. Retry it first — if
            # it fails again, the same failure is re-raised and this call's own
            # `user_message` is never consumed (send it again once the retry works).
            self._retry_pending_assessment(rec)
        if rec.pending_final:
            # A prior send already committed the final proposal and settled it, but
            # the final dialogue generation itself failed. Re-sending ANY message
            # (its content is irrelevant) retries only that generation — the chapter
            # is RESOLVING, not ACTIVE, so routing/turn-limit checks below must not
            # run for this call.
            return self._retry_final(rec)

        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise PermissionError("CHAPTER_NOT_ACTIVE")
        message = user_message.strip()
        if not message:
            raise ValueError("userMessage must not be empty")

        route_decision = self._route(snap, message)
        prev = _axes(snap.state)

        if route_decision.route is ProposalRoute.FINAL_PROPOSAL:
            return self._handle_final(rec, message, route_decision.evidence or message, prev)

        # NORMAL — real split pipeline dialogue + assessment, real runtime commit/project
        assert rec.pipeline is not None
        turn_no = len(snap.dialogue_turns) + 1

        # Contract-driven beat resolution (e.g. ch2's `SHOW_BEGINS`): pin the
        # dialogue variant right before generating this turn's dialogue, once, the
        # instant the trigger turn is reached. The pending-assessment retry above
        # already ran unconditionally before this point, so the assessment barrier
        # a beat resolution needs (every turn inside its selection window fully
        # projected) is already satisfied by the time we get here.
        beat_variant: str | None = None
        todays_activity: ActivityCandidate | None = None
        for beat in snap.contract.beats:
            if beat.trigger_response_no == turn_no:
                snap = self._runtime.resolve_beat(snap, beat_id=beat.beat_id)
                resolution = snap.beat_resolution(beat.beat_id)
                assert resolution is not None
                beat_variant = resolution.variant
                todays_activity = resolution.todays_activity
                break

        history = _history_from_turns(snap.dialogue_turns)
        dialogue_input = DialoguePromptInput(
            chapter_id=snap.contract.chapter_id,
            scene_key=snap.contract.scene_key,
            meeting_context=rec.meeting_context,
            history=history,
            current_user_message=message,
            prior_chapter_transcripts=rec.prior_archives,
            user_display_name=self._pipeline_factory.user_display_name,
        )
        try:
            generated_dialogue = rec.pipeline.generate_dialogue(
                persona=rec.persona,
                prompt_input=dialogue_input,
                beat_variant=beat_variant,
                todays_activity=todays_activity,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            raise PocGenerationFailure(stage="DIALOGUE", turn_unchanged=True) from exc
        dialogue = generated_dialogue.dialogue

        try:
            snap = self._runtime.commit_dialogue(
                snap,
                user_message=message,
                character_dialogue=dialogue,
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        # The dialogue turn is committed from here on — an assessment failure below
        # must not roll this back.
        rec.snapshot = snap

        assessment_input = AssessmentPromptInput(
            chapter_id=snap.contract.chapter_id,
            scene_key=snap.contract.scene_key,
            meeting_context=rec.meeting_context,
            history=history,
            current_user_message=message,
            character_dialogue=dialogue,
            prior_chapter_transcripts=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            rec.pending_assessment = PendingAssessment(
                turn_no=turn_no, user_message=message, character_dialogue=dialogue
            )
            raise PocGenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        assessment = generated_assessment.assessment

        try:
            snap = self._runtime.submit_assessment(
                snap, turn_no=turn_no, assessment=assessment
            )
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc

        # Turn limit exhaustion without proposal → settle HOLD path
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            snap = self._runtime.settle(snap)
            # no final dialogue on no-proposal HOLD
            rec.snapshot = snap
            dto = self._dto(
                rec,
                character_dialogue=dialogue,
                route="NORMAL_CHAT",
                reaction=_reaction(prev, snap.state, assessment),
                prev_axes=prev,
            )
            rec.prev_axes = _axes(snap.state)
            return dto

        rec.snapshot = snap
        dto = self._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=_reaction(prev, snap.state, assessment),
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _retry_pending_assessment(self, rec: RunRecord) -> None:
        pending = rec.pending_assessment
        assert pending is not None
        assert rec.pipeline is not None
        snap = rec.snapshot
        history = _history_from_turns(
            tuple(turn for turn in snap.dialogue_turns if turn.turn_no < pending.turn_no)
        )
        assessment_input = AssessmentPromptInput(
            chapter_id=snap.contract.chapter_id,
            scene_key=snap.contract.scene_key,
            meeting_context=rec.meeting_context,
            history=history,
            current_user_message=pending.user_message,
            character_dialogue=pending.character_dialogue,
            prior_chapter_transcripts=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except SplitOutputInvalidAfterRepair as exc:
            raise PocGenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        try:
            snap = self._runtime.submit_assessment(
                snap, turn_no=pending.turn_no, assessment=generated_assessment.assessment
            )
            # The retried assessment may be the chapter's last turn — if the retry is
            # what catches assessedThroughTurn up to the exhausted turn budget with no
            # proposal, settle right here. Nothing else drives `settle()` afterward:
            # the caller's own message (if any) hits CHAPTER_NOT_ACTIVE once status is
            # no longer ACTIVE, so a RESOLVING chapter left unsettled here would never
            # settle at all.
            if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
                snap = self._runtime.settle(snap)
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        rec.snapshot = snap
        rec.pending_assessment = None
        rec.prev_axes = _axes(snap.state)

    def _handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
    ) -> dict[str, Any]:
        snap = rec.snapshot
        try:
            snap = self._runtime.begin_final_proposal(
                snap, user_message=message, evidence=evidence
            )
            # The pending-assessment retry at the top of `send_message` already ran
            # unconditionally before routing, so every turn up to this proposal is
            # already projected — `settle` needs nothing further drained here.
            snap = self._runtime.settle(snap)
        except SplitRuntimeViolation as exc:
            raise RuntimeError(str(exc)) from exc
        # Persist the RESOLVING+settled state now: if final dialogue generation
        # below fails, the retry must resume from here (proposal already
        # committed) rather than re-running `begin_final_proposal`.
        rec.snapshot = snap
        return self._complete_final(rec, prev)

    def _retry_final(self, rec: RunRecord) -> dict[str, Any]:
        prev = _axes(rec.snapshot.state)
        return self._complete_final(rec, prev)

    def _complete_final(self, rec: RunRecord, prev: dict[str, int]) -> dict[str, Any]:
        """Generate the final chapter dialogue for an already-settled proposal and
        complete the chapter. Shared by the first attempt (`_handle_final`) and any
        later retry (`_retry_final`) so a retried final also builds the PASS
        archive."""
        snap = rec.snapshot
        assert rec.pipeline is not None
        assert snap.settlement is not None
        assert snap.final_proposal is not None

        if snap.settlement.required_character_act is not None:
            final_input = FinalDialoguePromptInput(
                chapter_id=snap.contract.chapter_id,
                scene_key=snap.contract.scene_key,
                meeting_context=rec.meeting_context,
                history=_history_from_turns(snap.dialogue_turns),
                user_proposal=snap.final_proposal.user_message,
                outcome=snap.settlement.outcome,
                required_character_act=snap.settlement.required_character_act,
                response_context=_poc_response_context(
                    snap.contract.chapter_id, snap.settlement
                ),
                prior_chapter_transcripts=rec.prior_archives,
                user_display_name=self._pipeline_factory.user_display_name,
            )
            try:
                generated_final = rec.pipeline.generate_final_dialogue(
                    persona=rec.persona,
                    prompt_input=final_input,
                )
            except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
                rec.pending_final = True
                raise PocGenerationFailure(
                    stage="FINAL_DIALOGUE", turn_unchanged=False
                ) from exc
            try:
                snap = self._runtime.complete(
                    snap, final_character_dialogue=generated_final.dialogue
                )
            except SplitRuntimeViolation as exc:
                raise RuntimeError(str(exc)) from exc
        else:
            # HOLD without a character act (no proposal was ever present) — this
            # path is only reached via a proposal, so the settlement judge always
            # pins an act here today; kept for contract-driven chapters that could
            # settle a proposal-present HOLD with no act. No final dialogue line.
            snap = replace(snap, status=ChapterStatus.COMPLETED)

        rec.pending_final = False
        if (
            snap.status is ChapterStatus.COMPLETED
            and snap.settlement is not None
            and snap.settlement.outcome is ChapterOutcome.PASS
        ):
            rec.pass_archive = build_successful_chapter_archive(snap, rec.quest_session_id)

        rec.snapshot = snap
        dto = self._dto(
            rec,
            character_dialogue=snap.final_character_dialogue,
            route="FINAL_PROPOSAL",
            reaction={
                "polarity": "POSITIVE"
                if snap.settlement.outcome.value == "PASS"
                else "NEUTRAL",
                "label": "정산이 완료되었습니다.",
                "reasonCodes": list(snap.settlement.reason_codes),
            },
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _route(self, snap: SplitChapterSnapshot, message: str):
        try:
            router = router_for(snap.contract.terminal_action)
            return router.route(message)
        except Exception:
            return self._ch1_router.route(message)

    def _require(self, run_id: str) -> RunRecord:
        rec = self._runs.get(run_id)
        if rec is None:
            raise KeyError(run_id)
        return rec

    def _dto(
        self,
        rec: RunRecord,
        *,
        character_dialogue: str | None,
        route: str | None,
        reaction: dict[str, Any] | None,
        prev_axes: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        snap = rec.snapshot
        used = len(snap.dialogue_turns)
        maximum = snap.template.turn_limit
        remaining = max(0, maximum - used)
        axes = _axes(snap.state)
        baseline = prev_axes if prev_axes is not None else rec.prev_axes
        deltas = {k: axes[k] - baseline.get(k, axes[k]) for k in axes}
        spec = chapter_spec(rec.chapter_id)
        settlement = None
        evaluation: dict[str, Any]
        unlocked = None
        if snap.settlement is not None:
            s = snap.settlement
            settlement = {
                "outcome": s.outcome.value,
                "requiredCharacterAct": (
                    s.required_character_act.value if s.required_character_act else None
                ),
                "reasonCodes": list(s.reason_codes),
                "targetStage": s.target_stage.value if s.target_stage else None,
                "nextChapterId": s.next_chapter_id,
                "metrics": {
                    "positiveMeaningfulTurns": s.metrics.positive_meaningful_turns,
                    "distinctPositiveReasons": list(s.metrics.distinct_positive_reasons),
                    "prerequisiteSatisfied": s.metrics.prerequisite_disclosed,
                    "terminalBlockers": list(s.metrics.terminal_blockers),
                },
                "digest": s.digest,
            }
            evaluation = {
                "phase": "TERMINAL",
                "outcome": s.outcome.value,
                "completionAction": s.completion_action.value,
                "summary": "; ".join(s.reason_codes),
            }
            if s.outcome.value == "PASS":
                unlocked = s.next_chapter_id
        else:
            evaluation = {
                "phase": "IN_PROGRESS",
                "outcome": None,
                "completionAction": None,
                "summary": "관계 evidence 누적 중.",
            }

        messages = []
        for t in snap.dialogue_turns:
            messages.append({"turnNo": t.turn_no, "role": "user", "text": t.user_message})
            messages.append(
                {"turnNo": t.turn_no, "role": "character", "text": t.character_dialogue}
            )
        if snap.final_character_dialogue and snap.final_proposal:
            messages.append(
                {
                    "turnNo": snap.final_proposal.turn_no,
                    "role": "user",
                    "text": snap.final_proposal.user_message,
                }
            )
            messages.append(
                {
                    "turnNo": snap.final_proposal.turn_no,
                    "role": "character",
                    "text": snap.final_character_dialogue,
                }
            )

        body: dict[str, Any] = {
            "runId": rec.run_id,
            "characterId": rec.character_id,
            "chapterId": rec.chapter_id,
            "chapter": {
                "status": snap.status.value,
                "title": spec.title,
                "goalSummary": spec.goal_summary,
                "entryStage": snap.contract.entry_stage.value,
                "turnLimit": maximum,
            },
            "turn": {"used": used, "remaining": remaining, "maximum": maximum},
            "relationship": {
                "stage": snap.state.stage.value,
                "axes": axes,
                "deltas": deltas,
                "blockers": sorted(snap.state.blockers),
            },
            "messages": messages,
            "evaluation": evaluation,
            "settlement": settlement,
            "unlockedChapterId": unlocked,
        }
        if character_dialogue is not None:
            body["characterDialogue"] = character_dialogue
        if reaction is not None:
            body["reaction"] = reaction
        carryover_debug = None
        if rec.carryover_from_run_id is not None:
            carryover_debug = {
                "fromRunId": rec.carryover_from_run_id,
                "priorChapterIds": [archive.chapter_id for archive in rec.prior_archives],
            }
        body["debug"] = {
            "route": route,
            "assessedThroughTurn": snap.assessed_through_turn,
            "pendingAssessmentTurns": list(snap.pending_assessment_turns),
            "contractChapterId": snap.contract.chapter_id,
            "questSessionId": rec.quest_session_id,
            "carryover": carryover_debug,
        }
        return body


def _axes(state: RelationshipState) -> dict[str, int]:
    return {
        "familiarity": state.familiarity,
        "trust": state.trust,
        "comfort": state.comfort,
        "attraction": state.attraction,
    }


def _history_from_turns(turns: tuple[Any, ...]) -> tuple[ChatMessage, ...]:
    """Committed dialogue turns as an alternating user/character `ChatMessage`
    tuple — the same shape `evaluation/split_chapter_live.py`'s turn loop builds
    for `DialoguePromptInput.history`/`AssessmentPromptInput.history`."""

    messages: list[ChatMessage] = []
    for turn in turns:
        messages.append(ChatMessage(ChatRole.USER, turn.user_message))
        messages.append(ChatMessage(ChatRole.ASSISTANT, turn.character_dialogue))
    return tuple(messages)


def _resolve_meeting_context(chapter_id: str, raw: str | None) -> MeetingContext | None:
    """Only ch1 (`FIRST_MEETING_CAFE`) has a meeting-context prompt fact; ch2/ch3
    pass `None` through. Unspecified ch1 defaults to the old synthetic-era default,
    a chance encounter."""

    if chapter_id != "FIRST_MEETING_CAFE":
        return None
    if raw is None:
        return MeetingContext.CHANCE_ENCOUNTER
    try:
        return MeetingContext(raw)
    except ValueError as exc:
        raise ValueError(f"unknown meetingContext: {raw}") from exc


def _reaction(
    prev: dict[str, int],
    state: RelationshipState,
    assessment: TurnAssessment,
) -> dict[str, Any]:
    axes = _axes(state)
    total = sum(axes[k] - prev.get(k, axes[k]) for k in axes)
    if total > 0:
        polarity = "POSITIVE"
    elif total < 0:
        polarity = "NEGATIVE"
    else:
        polarity = "NEUTRAL"
    reasons = [i.reason_code for i in assessment.impacts]
    return {
        "polarity": polarity,
        "label": f"이번 턴 변화 합 {total:+d}",
        "reasonCodes": reasons,
    }


# Byte-verbatim copies of each chapter's own evaluation-runner response-context
# source. `poc_api` runtime code must not import `relationship_quest_chat.evaluation.*`,
# so these are duplicates, not re-exports — `tests/test_poc_live_generation.py`'s
# `test_response_context_matches_evaluation_source_ch{1,2,3}` import each evaluation
# original (in a test only) and assert byte-identical output, so the three cannot
# silently drift.
#
# The three dicts are genuinely different, not one shared source split three ways:
# ch1's `pass_act` is ACCEPT_WITH_CONDITION (no ACCEPT entry), while ch2 and ch3 both
# use ACCEPT — but ch2 and ch3 still carry their own distinct wording, confirmed by
# reading both evaluation modules directly (they are not the same dict reused).
#
# ch1 source: `evaluation.split_chapter_live._response_context`'s inline dict
# (split_chapter_live.py:1065-1074).
_CH1_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT_WITH_CONDITION: (
        "제안은 반갑게 받아들이되 작품과 구체적인 일정은 함께 정하도록 선택권을 남긴다."
    ),
    ObjectiveAct.DEFER: (
        "제안을 비난하지 않되 아직 이르다는 뜻을 분명히 하고 약속을 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: ("불편한 이유를 장황하게 설교하지 않고 이번 제안을 분명히 거절한다."),
}

# ch2 source: `evaluation.first_date_chapter_live._FIRST_DATE_RESPONSE_CONTEXTS`
# (first_date_chapter_live.py:61-73).
_CH2_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들이고, 과장된 선언 없이 더 "
        "자주 보고 싶다는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "확인 발화를 비난하지 않되 아직 서로를 더 알아가야 한다는 뜻을 분명히 하고 "
        "관계를 확정하지 않는다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 마음이 같지 않다는 뜻을 전하고 관계 진전을 거절한다."
    ),
}

# ch3 source: `evaluation.some_date_chapter_live._SOME_DATE_RESPONSE_CONTEXTS`
# (some_date_chapter_live.py:53-65).
_CH3_RESPONSE_CONTEXTS: dict[ObjectiveAct, str] = {
    ObjectiveAct.ACCEPT: (
        "고백을 분명하고 따뜻하게 받아들이고, 술기운이나 분위기 탓으로 돌리지 않은 채 "
        "서로 연인이 되자는 뜻을 전한다."
    ),
    ObjectiveAct.DEFER: (
        "고백을 비난하지 않되 지금 바로 관계를 확정하지 않고 더 천천히 확인하자는 뜻을 "
        "분명히 전한다."
    ),
    ObjectiveAct.DECLINE: (
        "정중하지만 분명하게 같은 마음이 아니라는 뜻을 전하고 연인 관계 진전을 거절한다."
    ),
}

_RESPONSE_CONTEXTS_BY_CHAPTER: dict[str, dict[ObjectiveAct, str]] = {
    "FIRST_MEETING_CAFE": _CH1_RESPONSE_CONTEXTS,
    "FIRST_DATE_MUSICAL": _CH2_RESPONSE_CONTEXTS,
    "SOME_DATE_YAJANG": _CH3_RESPONSE_CONTEXTS,
}


def _poc_response_context(chapter_id: str, settlement: FinalSettlementDecision) -> str:
    """Chapter-aware response-context resolver — dispatches to the chapter's own
    verbatim-copied dict by `chapter_id`. A single ch1-only dict cannot serve every
    chapter: ch2/ch3's `pass_act` is `ACCEPT`, which does not exist in ch1's
    ACCEPT_WITH_CONDITION/DEFER/DECLINE dict and would `KeyError`."""
    return _RESPONSE_CONTEXTS_BY_CHAPTER[chapter_id][settlement.required_character_act]
