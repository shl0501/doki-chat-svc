from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Any

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.chapter_generation import SplitOutputInvalidAfterRepair
from relationship_quest_chat.application.chapter_runtime import ChapterRuntimeViolation
from relationship_quest_chat.application.collaborators import TurnRecovery
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout,
    ChapterNotActive,
    GenerationFailure,
    RuntimeUseCaseError,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    DEFAULT_LOCAL_USER_ID,
    FINAL_BARRIER_POLL_SECONDS,
    RunRecord,
    _axes,
    _history_from_turns,
    response_context,
)
from relationship_quest_chat.application.safety import (
    POLICY_REVISION,
    SAFE_BOUNDARY_RESPONSE,
    SAFE_USER_FINAL_MESSAGES,
    SafetyAction,
    SafetyPolicy,
)
from relationship_quest_chat.application.voice_dispatch import speak_final_dialogue
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.prompting.split import FinalDialoguePromptInput
from relationship_quest_chat.domain.turn_output import GenerationStatus, TtsDispatchMode
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
from relationship_quest_chat.ports.turn_output import TtsClient, VoiceChannel

LOGGER = logging.getLogger("relationship_quest_chat.application.chapter_close")

_ACTIVE_GENERATION_STATUSES = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)


class ChapterClose:
    def __init__(
        self,
        handle: RunHandle,
        query: RunQuery,
        *,
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        safety_policy: SafetyPolicy,
    ) -> None:
        self._handle = handle
        self._query = query
        self._tts = tts
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)
        self._safety_policy = safety_policy
        self._recovery: TurnRecovery

    def set_recovery(self, recovery: TurnRecovery) -> None:
        self._recovery = recovery

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute the chapter's terminal action as one explicit, idempotent command.

        The model only authors the player's surface utterance. The contract's pinned
        terminal action remains authoritative, and the existing deterministic
        settlement decides the outcome before the final-character writer runs.
        """

        action_id = client_action_id.strip()
        if not action_id:
            raise RuntimeUseCaseError("clientActionId must not be empty")
        rec = self._handle.require(run_id, user_id=user_id)
        job = self._handle._repository.generation_job_for_run(run_id)
        if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        replay = self._recovery.replay(rec, action_id)
        if replay is not None:
            return replay
        if (
            self._handle._assessment_mode == ASSESSMENT_MODE_INLINE
            and run_id in self._handle._pending_assessments
        ):
            self._recovery.retry_pending_assessment(rec)
        if rec.pending_final:
            return self.retry_final(
                rec, client_message_id=action_id, tts_client_id=tts_client_id
            )
        if rec.pending_no_proposal_settlement:
            return self.resume_no_proposal_settlement(rec)

        snap = rec.snapshot
        if snap.status is not ChapterStatus.ACTIVE:
            raise ChapterNotActive("CHAPTER_NOT_ACTIVE")
        assert rec.pipeline is not None
        activity_display_name = (
            rec.chapter_content.activity.display_name
            if rec.chapter_content is not None and rec.chapter_content.activity is not None
            else None
        )
        try:
            generated = rec.pipeline.generate_user_final_message(
                history=_history_from_turns(snap.dialogue_turns),
                terminal_action=snap.contract.terminal_action,
                character_display_name=rec.character_display_name or "상대",
                activity_display_name=activity_display_name,
            )
        except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
            raise GenerationFailure(stage="USER_FINAL_MESSAGE", turn_unchanged=True) from exc

        message = self._safe_model_output(
            rec,
            generated.message,
            fallback=SAFE_USER_FINAL_MESSAGES[snap.contract.terminal_action],
        )
        prev = _axes(snap.state)
        return self.handle_final(
            rec,
            message,
            message,
            prev,
            client_message_id=action_id,
            tts_client_id=tts_client_id,
        )

    def handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        if self._handle._assessment_mode == ASSESSMENT_MODE_ENQUEUE:
            return self._handle_final_enqueued(
                rec,
                message,
                evidence,
                prev,
                client_message_id=client_message_id,
                tts_client_id=tts_client_id,
            )
        before = rec.snapshot
        try:
            proposed = self._handle._runtime.begin_final_proposal(
                before, user_message=message, evidence=evidence
            )
            # The pending-assessment retry at the top of `send_message` already ran
            # unconditionally before routing, so every turn up to this proposal is
            # already projected — `settle` needs nothing further drained here.
            snap = self._handle._runtime.settle(proposed)
        except ChapterRuntimeViolation as exc:
            # Both runtime steps run before either is written, so a violation in
            # `settle` leaves the run exactly as it was — no half-committed proposal.
            raise RuntimeUseCaseError(str(exc)) from exc
        # Persist the RESOLVING+settled state now: if final dialogue generation
        # below fails, the retry must resume from here (proposal already
        # committed) rather than re-running `begin_final_proposal`.
        rec.state_version = self._handle._repository.begin_final(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=proposed,
        )
        rec.state_version = self._handle._repository.record_settlement(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=proposed,
            after=snap,
        )
        rec.snapshot = snap
        return self._complete_final(
            rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id
        )

    def _handle_final_enqueued(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """The proposal turn in enqueue mode: persist RESOLVING, wait, then settle.

        The write order is deliberately the reverse of inline mode's. Inline mode runs
        `begin_final_proposal` **and** `settle` before writing either, so a settlement
        violation leaves the run untouched. Here `settle` cannot run yet — the
        assessments it judges are still in the outbox — and the wait must happen with
        the proposal already durable, for three reasons:

        * the claim query prioritises jobs of RESOLVING runs (spec §6), which is only
          true once the RESOLVING row is written;
        * a barrier timeout must leave a resumable run rather than discard the
          proposal (`turnUnchanged=False`);
        * further input must be frozen while we wait — RESOLVING is what does that.

        From `_resume_settlement` on, this is the same code the recovery branches run,
        so a run stranded here by a timeout, a crash, or a failed settlement write is
        picked up by exactly one path.
        """

        before = rec.snapshot
        try:
            proposed = self._handle._runtime.begin_final_proposal(
                before, user_message=message, evidence=evidence
            )
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        rec.state_version = self._handle._repository.begin_final(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=proposed,
        )
        rec.snapshot = proposed
        self.resume_settlement(rec)  # barrier → settle → persist
        return self._complete_final(
            rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id
        )

    def retry_final(
        self,
        rec: RunRecord,
        *,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        prev = _axes(rec.snapshot.state)
        if rec.snapshot.settlement is None:
            # The proposal was committed but its settlement write never landed.
            # Redo it: `settle` reads only pre-proposal state (state, ledgers, cutoff),
            # all of which the proposal froze, so the decision is byte-identical to the
            # one the failed attempt would have produced.
            self.resume_settlement(rec)
        return self._complete_final(
            rec, prev, client_message_id=client_message_id, tts_client_id=tts_client_id
        )

    def resume_no_proposal_settlement(self, rec: RunRecord) -> dict[str, Any]:
        """Settle an exhausted, proposal-less chapter whose settlement write was lost.

        Returns the same failure-shaped body the original 15-turn completion returns, minus
        this call's own dialogue/reaction: no turn was consumed and nothing was
        generated, so inventing either would misreport what happened. The settled
        chapter — status, outcome, reason codes — is what the caller is missing.
        """

        prev = _axes(rec.snapshot.state)
        self.resume_settlement(rec)
        return self._query._dto(
            rec,
            character_dialogue=None,
            route=None,
            reaction=None,
            prev_axes=prev,
        )

    def await_assessment_barrier(
        self, rec: RunRecord, *, cutoff: int, turn_unchanged: bool = False
    ) -> None:
        """Block until this run's assessments reach `cutoff`, or raise.

        Inline mode returns immediately: `send_message` assesses each turn before it
        returns, so `assessed_through_turn` is never behind. Enqueue mode polls the
        repository (the worker is another process — there is nothing in-process to
        await) and, on timeout, refuses to decide rather than deciding on an estimate.

        Every iteration re-reads the run **before** deciding, so an already-drained run
        costs one load and no sleep, and the caller's `rec` is left holding the exact
        snapshot the decision will be made from.

        `turn_unchanged` is passed straight to the timeout error — it belongs to the
        caller (which knows whether anything has been committed yet), not to the wait.
        """

        if self._handle._assessment_mode != ASSESSMENT_MODE_ENQUEUE:
            return
        started = time.monotonic()
        deadline = started + self._handle._final_barrier_timeout_seconds
        while True:
            self._handle.sync(self._handle._repository.load_run(rec.run_id, user_id=rec.user_id))
            if rec.snapshot.assessed_through_turn >= cutoff:
                return
            now = time.monotonic()
            if now >= deadline:
                raise AssessmentBarrierTimeout(
                    run_id=rec.run_id,
                    cutoff_turn=cutoff,
                    assessed_through_turn=rec.snapshot.assessed_through_turn,
                    waited_seconds=now - started,
                    turn_unchanged=turn_unchanged,
                )
            time.sleep(min(FINAL_BARRIER_POLL_SECONDS, deadline - now))

    def resume_settlement(self, rec: RunRecord) -> None:
        """Settle a RESOLVING run from committed state — after the barrier, if any.

        The barrier belongs here rather than at each caller because every path that
        settles goes through this one method: the proposal turn itself
        (`_handle_final_enqueued`), the 15-turn exhaustion turn, and both derived
        recovery branches (`retry_final` with a missing settlement,
        `resume_no_proposal_settlement`). In enqueue mode all four must wait for the
        same cutoff, and a resumed run has no other way to learn it is still waiting —
        `RESOLVING + proposal + settlement is None` is both the stranded-write state
        those branches recover and the ordinary state of a run parked at the barrier.
        In inline mode `await_assessment_barrier` returns without doing anything, so
        this method behaves exactly as it did before enqueue mode existed.
        """

        cutoff = rec.snapshot.settlement_cutoff_turn
        if cutoff is not None:
            self.await_assessment_barrier(rec, cutoff=cutoff)
        before = rec.snapshot
        try:
            settled = self._handle._runtime.settle(before)
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        rec.state_version = self._handle._repository.record_settlement(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=settled,
        )
        rec.snapshot = settled

    def _complete_final(
        self,
        rec: RunRecord,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Generate the final chapter dialogue for an already-settled proposal and
        complete the chapter. Shared by the first attempt (`_handle_final`) and any
        later retry (`_retry_final`) so a retried final also builds the PASS
        archive.

        `client_message_id` is stored on the FINAL dialogue row this completion writes,
        which is what lets a resent proposal replay. A retry can reuse the same key
        safely: an attempt that failed here never reached `record_completion`, so no row
        — and no key — was written."""
        snap = rec.snapshot
        completed_before = snap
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
                response_context=response_context(
                    snap.contract.chapter_id,
                    snap.settlement,
                    rec.chapter_content,
                ),
                prior_chapter_transcripts=rec.prior_archives,
                user_display_name=self._handle._pipeline_factory.user_display_name,
            )
            try:
                generated_final = rec.pipeline.generate_final_dialogue(
                    persona=rec.persona,
                    prompt_input=final_input,
                )
            except (SplitOutputInvalidAfterRepair, AuthorClientError) as exc:
                # No flag to raise: the persisted RESOLVING+settled+no-final-line
                # state IS the retry marker (`RunRecord.pending_final`).
                raise GenerationFailure(stage="FINAL_DIALOGUE", turn_unchanged=False) from exc
            final_dialogue = self._safe_model_output(
                rec,
                generated_final.dialogue,
                fallback=SAFE_BOUNDARY_RESPONSE,
            )
            try:
                snap = self._handle._runtime.complete(
                    snap, final_character_dialogue=final_dialogue
                )
            except ChapterRuntimeViolation as exc:
                raise RuntimeUseCaseError(str(exc)) from exc
        else:
            # A failure with no character act (no proposal was ever present) —
            # this path is only reached via a proposal, so the settlement judge
            # always pins an act here today; kept for contract-driven chapters
            # that could settle a proposal-present failure with no act. No final
            # dialogue line.
            snap = replace(snap, status=ChapterStatus.COMPLETED)

        quest = self._handle.quest(rec.character_id)
        completing_playthrough = (
            snap.settlement.outcome is ChapterOutcome.PASS
            and quest.chapters[-1].chapter_id == rec.chapter_id
            and all(
                predecessor in {archive.chapter_id for archive in rec.prior_archives}
                for predecessor in quest.predecessors(rec.chapter_id)
            )
        )
        rec.state_version = self._handle._repository.record_completion(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=completed_before,
            after=snap,
            # Only when this completion actually writes a FINAL dialogue row: the
            # no-act branch above adds no row, and a key without a row has nothing to
            # attach to (the adapters reject that pairing rather than drop the key).
            client_message_id=(
                client_message_id if snap.final_character_dialogue is not None else None
            ),
            complete_playthrough=completing_playthrough,
        )
        if snap.final_character_dialogue is not None:
            # After the completion write only: a failed write must not have spoken,
            # and a replayed clientActionId never reaches this line.
            speak_final_dialogue(
                self._tts,
                channel=(
                    None
                    if tts_client_id is None
                    else VoiceChannel(
                        client_id=tts_client_id,
                        character_id=rec.character_id,
                        user_id=rec.user_id,
                    )
                ),
                run_id=rec.run_id,
                dialogue=snap.final_character_dialogue,
                mode=self._tts_dispatch_mode,
            )
        rec.pass_archive = pass_archive_of(snap, rec.quest_session_id)
        rec.snapshot = snap
        dto = self._query._dto(
            rec,
            character_dialogue=snap.final_character_dialogue,
            route="FINAL_PROPOSAL",
            reaction={
                "polarity": "POSITIVE" if snap.settlement.outcome.value == "PASS" else "NEUTRAL",
                "label": "정산이 완료되었습니다.",
                "reasonCodes": list(snap.settlement.reason_codes),
            },
            prev_axes=prev,
        )
        rec.prev_axes = _axes(snap.state)
        return dto

    def _safe_model_output(self, rec: RunRecord, text: str, *, fallback: str) -> str:
        try:
            decision = self._safety_policy.evaluate_output(text)
        except Exception:
            LOGGER.warning(
                "finalization output safety failed: "
                "role=generation failure_kind=safety_evaluation_failed"
            )
            emit_operational_event(
                LOGGER,
                "safety.decision",
                direction="output",
                action="BLOCK",
                reasonCode="SAFETY_EVALUATION_FAILED",
                policyRevision=POLICY_REVISION,
                runId=rec.run_id,
            )
            return fallback
        if decision.action in {SafetyAction.BLOCK, SafetyAction.OBSERVE}:
            emit_operational_event(
                LOGGER,
                "safety.decision",
                direction="output",
                action=decision.action.value,
                reasonCode=decision.reason_code or "UNSPECIFIED",
                policyRevision=decision.policy_revision,
                runId=rec.run_id,
            )
        if decision.action is SafetyAction.BLOCK:
            return fallback
        return text
