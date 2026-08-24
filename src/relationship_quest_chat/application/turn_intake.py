from __future__ import annotations

from collections.abc import Callable
from typing import Any

from relationship_quest_chat.application.assessment_input import build_assessment_prompt_input
from relationship_quest_chat.application.chapter_generation import SplitOutputInvalidAfterRepair
from relationship_quest_chat.application.chapter_runtime import ChapterRuntimeViolation
from relationship_quest_chat.application.collaborators import ChapterSettlement
from relationship_quest_chat.application.errors import (
    ChapterNotActive,
    GenerationFailure,
    RuntimeUseCaseError,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    DEFAULT_LOCAL_USER_ID,
    PendingAssessment,
    RunRecord,
    _axes,
    _history_from_turns,
    _reaction,
    _stored_dialogue,
)
from relationship_quest_chat.application.safety import SafetyAction, SafetyPolicy
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.template_assets import ActivityCandidate
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.domain.turn_output import public_generation_status
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError


class TurnIntake:
    def __init__(
        self,
        handle: RunHandle,
        query: RunQuery,
        *,
        settlement: ChapterSettlement,
        safety_policy: SafetyPolicy,
    ) -> None:
        self._handle = handle
        self._query = query
        self._settlement = settlement
        self._safety_policy = safety_policy
        self._ch1_router = FinalProposalRouter()

    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist one turn-generation request without waiting for provider output.

        `tts_client_id` is the app's voice-channel id; it rides on the job so the
        worker (another process) can speak on it. None → caption-only turn.
        """

        self._handle.require(run_id, user_id=user_id)
        message = user_message.strip()
        if not message:
            raise RuntimeUseCaseError("userMessage must not be empty")
        message_id = client_message_id.strip() if client_message_id is not None else ""
        if not message_id:
            # HTTP missing/blank is rejected by SendMessageBody before this path.
            # Non-HTTP callers must supply a stable key so retries can resume the same job.
            raise RuntimeUseCaseError("clientMessageId must not be empty")
        channel = tts_client_id.strip() if tts_client_id is not None else None
        try:
            safety_decision = self._safety_policy.evaluate_input(message)
        except Exception as exc:
            raise SafetyEvaluationFailed() from exc
        if safety_decision.action is SafetyAction.BLOCK:
            assert safety_decision.reason_code is not None
            raise SafetyPolicyBlocked(safety_decision.reason_code)
        job = self._handle._repository.enqueue_generation(
            run_id, message_id, message, tts_client_id=channel or None
        )
        return {
            "runId": run_id,
            "generationJobId": job.job_id,
            "status": public_generation_status(job.status),
        }

    def send_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        on_sentence: Callable[[str], None] | None = None,
        allow_terminal_route: bool = True,
    ) -> dict[str, Any]:
        rec = self._handle.require(run_id, user_id=user_id)
        if client_message_id is not None:
            # 스펙 §4.1: 같은 run에서 같은 clientMessageId 재요청은 새 턴을 만들지 않고
            # 저장된 결과를 재반환한다. This check is **first** — ahead of the
            # pending-assessment retry and both derived-recovery branches below —
            # because a duplicate request must consume nothing at all, and each of
            # those branches spends a provider call (and can raise a 502 the client
            # would then see for a turn that already succeeded). A resend is the
            # client telling us it never saw the answer, not new work; whatever the
            # run still owes itself is driven by the *next* distinct message, which
            # re-enters those branches unchanged.
            replay = self.replay(rec, client_message_id)
            if replay is not None:
                return replay
        if (
            self._handle._assessment_mode == ASSESSMENT_MODE_INLINE
            and run_id in self._handle._pending_assessments
        ):
            # A prior send left a committed-but-unassessed turn. Retry it first — if
            # it fails again, the same failure is re-raised and this call's own
            # `user_message` is never consumed (send it again once the retry works).
            # Enqueue mode never populates this dict (the jobs table owns retries), and
            # the mode check states that rather than leaving it to be inferred.
            self.retry_pending_assessment(rec)
        if rec.pending_final:
            # A prior send already committed the final proposal and settled it, but
            # the final dialogue generation itself failed. Re-sending ANY message
            # (its content is irrelevant) retries only that generation — the chapter
            # is RESOLVING, not ACTIVE, so routing/turn-limit checks below must not
            # run for this call. The retry's own `client_message_id` (if any) is what
            # the completed FINAL row will carry: the failed attempt never reached
            # `record_completion`, so no key was stored and this one is free to land.
            return self._settlement.retry_final(rec, client_message_id=client_message_id)
        if rec.pending_no_proposal_settlement:
            # The exhausted-turn-budget sibling of the branch above: the RESOLVING
            # transition landed but its settlement write did not. Both entry points
            # that can strand it (the 15th turn's own settle and the same settle inside
            # `_retry_pending_assessment`) leave the identical persisted state, so this
            # one state-derived branch recovers either. Must stay ahead of the
            # not-ACTIVE guard below, which is what turns the strand permanent.
            return self._settlement.resume_no_proposal_settlement(rec)

        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise ChapterNotActive("CHAPTER_NOT_ACTIVE")
        message = user_message.strip()
        if not message:
            raise RuntimeUseCaseError("userMessage must not be empty")

        route_decision = self._route(rec, message) if allow_terminal_route else None
        prev = _axes(snap.state)

        if route_decision is not None and route_decision.route is ProposalRoute.FINAL_PROPOSAL:
            # The terminal turn carries the key too, but through a different port
            # method: its `dialogue_turns` row is written by `record_completion`'s diff
            # (`commit_turn` never runs for a proposal), so the key travels down to
            # `_complete_final`.
            return self._settlement.handle_final(
                rec,
                message,
                route_decision.evidence or message,
                prev,
                client_message_id=client_message_id,
            )

        # NORMAL — real split pipeline dialogue + assessment, real runtime commit/project
        assert rec.pipeline is not None
        turn_no = len(snap.dialogue_turns) + 1
        # The state the repository currently holds. A beat resolution below advances
        # `snap` before anything is committed, and that intermediate snapshot is never
        # persisted on its own (a beat is stored on its trigger turn's row), so the
        # `commit_turn` diff must be taken from here.
        persisted_before = snap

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
                if self._handle._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
                    # The second barrier, and it is not optional. `resolve_beat` reads
                    # only *projected* OPTION_SELECTED events and pins once,
                    # forward-only — a selection that is still sitting in the outbox
                    # when the trigger turn arrives is discarded permanently, not
                    # applied late. In enqueue mode that is the common case, not a rare
                    # race: ch2's window closes on turn 4 and its trigger is turn 5,
                    # so a user typing faster than the assessor (2-4s) reaches this
                    # point with the window unprojected. The wait happens **before**
                    # anything is committed, so a timeout leaves the turn unconsumed
                    # and the beat unpinned — the client resends the same message.
                    self._settlement.await_assessment_barrier(
                        rec,
                        # The window never extends past the committed transcript
                        # (contracts put it strictly before the trigger turn); the min
                        # keeps a mis-authored contract from waiting for a turn that
                        # cannot exist yet.
                        cutoff=min(beat.selection_window_last_turn, len(snap.dialogue_turns)),
                        turn_unchanged=True,
                    )
                    # The barrier reloaded the run: re-read both the working snapshot
                    # (whose topic ledger now carries the selection) and the diff base
                    # `commit_turn` will be given.
                    snap = rec.snapshot
                    persisted_before = snap
                snap = self._handle._runtime.resolve_beat(snap, beat_id=beat.beat_id)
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
            user_display_name=self._handle._pipeline_factory.user_display_name,
        )
        try:
            generated_dialogue = rec.pipeline.generate_dialogue(
                persona=rec.persona,
                prompt_input=dialogue_input,
                beat_variant=beat_variant,
                todays_activity=todays_activity,
                on_sentence=on_sentence,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            raise GenerationFailure(stage="DIALOGUE", turn_unchanged=True) from exc
        dialogue = generated_dialogue.dialogue

        try:
            snap = self._handle._runtime.commit_dialogue(
                snap,
                user_message=message,
                character_dialogue=dialogue,
            )
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        # The dialogue turn is committed from here on — an assessment failure below
        # must not roll this back.
        rec.state_version = self._handle._repository.commit_turn(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=persisted_before,
            after=snap,
            # Stored with the turn (partial-unique per run), so the replay lookup at the
            # top of this method can find it — including after a restart.
            client_message_id=client_message_id,
            # Inline mode assesses in this same call, so no outbox row is queued;
            # enqueue mode writes the job in this same transaction instead (spec §6:
            # the job is born with the dialogue, so "committed but never assessed" is
            # not a reachable state).
            enqueue_assessment=self._handle._assessment_mode == ASSESSMENT_MODE_ENQUEUE,
        )
        rec.snapshot = snap
        if self._handle._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
            return self._enqueued_turn_dto(rec, dialogue=dialogue, prev=prev)
        assessed_before = snap

        assessment_input = build_assessment_prompt_input(
            snap,
            turn_no=turn_no,
            meeting_context=rec.meeting_context,
            prior_archives=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            self._handle._pending_assessments[rec.run_id] = PendingAssessment(
                turn_no=turn_no, user_message=message, character_dialogue=dialogue
            )
            raise GenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        assessment = generated_assessment.assessment

        try:
            snap = self._handle._runtime.submit_assessment(
                snap,
                turn_no=turn_no,
                assessment=assessment,
                relationship_rules=rec.pipeline.relationship_rules,
            )
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        try:
            self._handle._repository.record_assessment(
                rec.run_id, turn_no=turn_no, before=assessed_before, after=snap
            )
        except ChapterRepositoryError as exc:
            # The dialogue turn is already durable (`commit_turn` above), so this is not
            # a `turnUnchanged: true` failure — and without a marker the assessment would
            # be lost outright. Same recovery as the provider-failure branch: the next
            # `send_message` re-runs it. `record_assessment` is idempotent on an equal
            # payload, so the retry is safe even if this write half-landed.
            self._handle._pending_assessments[rec.run_id] = PendingAssessment(
                turn_no=turn_no, user_message=message, character_dialogue=dialogue
            )
            raise GenerationFailure(
                stage="ASSESSMENT_PERSISTENCE", turn_unchanged=False
            ) from exc
        rec.snapshot = snap

        # Turn limit exhaustion without proposal → settle FAIL path
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            settled_before = snap
            snap = self._handle._runtime.settle(snap)
            # no final dialogue on a no-proposal failure
            rec.state_version = self._handle._repository.record_settlement(
                rec.run_id,
                expected_state_version=rec.state_version,
                before=settled_before,
                after=snap,
            )
            rec.snapshot = snap
            dto = self._query._dto(
                rec,
                character_dialogue=dialogue,
                route="NORMAL_CHAT",
                reaction=_reaction(prev, snap.state, assessment),
                prev_axes=prev,
            )
            rec.prev_axes = _axes(snap.state)
            return dto

        rec.snapshot = snap
        dto = self._query._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=_reaction(prev, snap.state, assessment),
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _enqueued_turn_dto(
        self, rec: RunRecord, *, dialogue: str, prev: dict[str, int]
    ) -> dict[str, Any]:
        """The answer to an enqueue-mode normal turn: dialogue now, assessment later.

        `reaction=None` is the whole point — this call assessed nothing, and inventing a
        reaction from the last projected turn would report another turn's movement as
        this one's. `prev` is this call's own baseline (the axes as the call started),
        so deltas read 0 for an ordinary turn; the one case they do not is a beat turn
        whose barrier drained earlier turns while this call waited, and reporting that
        movement is honest — it did become visible during this call.

        The 15-turn exhaustion path still settles here, but only after the barrier: the
        turn budget is spent, so nothing else would ever drive `settle()` for this run,
        and settling before the outbox drains would judge the chapter on a partial
        ledger. `_resume_settlement` is the shared barrier+settle+persist step, so a
        barrier timeout here leaves exactly the state its recovery branch
        (`pending_no_proposal_settlement`) resumes from.
        """

        snap = rec.snapshot
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            self._settlement.resume_settlement(rec)
            snap = rec.snapshot
        dto = self._query._dto(
            rec,
            character_dialogue=dialogue,
            route="NORMAL_CHAT",
            reaction=None,
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def replay(self, rec: RunRecord, client_message_id: str) -> dict[str, Any] | None:
        """The stored answer for an already-committed `client_message_id`, or None.

        Consumes nothing: no provider call, no turn, no state transition. The body is
        the run's **current** state plus that turn's stored character line, so a resend
        of a turn that has been assessed (or of a proposal whose chapter has since
        settled) reports what the run looks like now rather than replaying a stale
        snapshot — the client asked "what happened to my message", and this is it.
        `prev_axes` is pinned to the current axes, so every delta reads 0: nothing moved
        in this call.
        """

        turn_no = self._handle._repository.find_client_message_turn(rec.run_id, client_message_id)
        if turn_no is None:
            return None
        dialogue = _stored_dialogue(rec.snapshot, turn_no)
        if dialogue is None:
            # The mapping names a turn the snapshot does not have. Not reachable through
            # this store (the key is written in the same `commit_turn` that appends the
            # turn), so proceeding would be guesswork on inconsistent storage — refuse
            # instead of committing a second turn for the same client message.
            raise RuntimeUseCaseError(
                f"client_message_id {client_message_id} maps to unknown turn {turn_no}"
            )
        return self._query._dto(
            rec,
            character_dialogue=dialogue,
            route="IDEMPOTENT_REPLAY",
            reaction=None,
            prev_axes=_axes(rec.snapshot.state),
        )

    def retry_pending_assessment(self, rec: RunRecord) -> None:
        pending = self._handle._pending_assessments[rec.run_id]
        assert rec.pipeline is not None
        snap = rec.snapshot
        assessed_before = snap
        assessment_input = build_assessment_prompt_input(
            snap,
            turn_no=pending.turn_no,
            meeting_context=rec.meeting_context,
            prior_archives=rec.prior_archives,
        )
        try:
            generated_assessment = rec.pipeline.assess_turn(
                persona=rec.persona,
                prompt_input=assessment_input,
            )
        except SplitOutputInvalidAfterRepair as exc:
            raise GenerationFailure(stage="ASSESSMENT", turn_unchanged=False) from exc
        try:
            snap = self._handle._runtime.submit_assessment(
                snap,
                turn_no=pending.turn_no,
                assessment=generated_assessment.assessment,
                relationship_rules=rec.pipeline.relationship_rules,
            )
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        self._handle._repository.record_assessment(
            rec.run_id, turn_no=pending.turn_no, before=assessed_before, after=snap
        )
        rec.snapshot = snap
        # Cleared the moment the assessment is durable, not after the settle below: if
        # that settlement write fails, the retry itself is done and re-running it would
        # spend another provider call on an assessment already stored (and would raise
        # `ConflictingAssessment` if the assessor answered differently). The stranded
        # settlement is `pending_no_proposal_settlement`'s job from here on.
        del self._handle._pending_assessments[rec.run_id]
        # The retried assessment may be the chapter's last turn — if the retry is what
        # catches assessedThroughTurn up to the exhausted turn budget with no proposal,
        # settle right here. Nothing else drives `settle()` afterward: the caller's own
        # message (if any) hits CHAPTER_NOT_ACTIVE once status is no longer ACTIVE, so a
        # RESOLVING chapter left unsettled here would never settle at all.
        if snap.status is ChapterStatus.RESOLVING and snap.final_proposal is None:
            settled_before = snap
            try:
                snap = self._handle._runtime.settle(snap)
            except ChapterRuntimeViolation as exc:
                raise RuntimeUseCaseError(str(exc)) from exc
            rec.state_version = self._handle._repository.record_settlement(
                rec.run_id,
                expected_state_version=rec.state_version,
                before=settled_before,
                after=snap,
            )
            rec.snapshot = snap
        rec.prev_axes = _axes(snap.state)

    def _route(self, rec: RunRecord, message: str):
        snap = rec.snapshot
        if rec.chapter_content is not None:
            display_name = rec.character_display_name or getattr(rec.persona, "display_name", None)
            router = router_for(
                snap.contract.terminal_action,
                activity=rec.chapter_content.activity,
                character_display_name=display_name,
            )
            expected = rec.chapter_content.definition.terminal.router_version
            if router.version != expected:
                raise RuntimeUseCaseError(
                    f"router version differs from chapter pin: {router.version} != {expected}"
                )
            return router.route(message)
        try:
            router = router_for(snap.contract.terminal_action)
            return router.route(message)
        except Exception:
            return self._ch1_router.route(message)
