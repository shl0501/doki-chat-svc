from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Any
from uuid import UUID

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
    SafetyAction,
    SafetyPolicy,
)
from relationship_quest_chat.application.voice_dispatch import speak_final_dialogue
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.prompting.split import FinalDialoguePromptInput
from relationship_quest_chat.domain.turn_output import GenerationStatus, TtsDispatchMode
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    ConcurrentRunUpdate,
    GenerationInProgress,
)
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


def _next_chapter_uid(rec: RunRecord) -> UUID | None:
    if rec.content is None:
        raise RuntimeUseCaseError("run is missing typed content")
    for index, item in enumerate(rec.content.journey_chapters):
        if item.chapter_uid != rec.chapter_uid:
            continue
        if index + 1 == len(rec.content.journey_chapters):
            return None
        return rec.content.journey_chapters[index + 1].chapter_uid
    raise RuntimeUseCaseError("run chapter_uid is not in its pinned release")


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

    def abandon(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
    ) -> dict[str, Any]:
        """사용자가 통화를 중간에 떠났다. 정산하지 않고 닫는다.

        앱은 나가기 전에 "이번 도전은 여기서 끝나고, 이어서 하려면 처음부터 다시
        도전해야 한다"고 알린다. 그런데 나가는 동작이 화면만 닫고 서버에는 아무것도
        보내지 않아, 다시 들어오면 열린 run 을 그대로 이어받았다 — 사흘 뒤에 들어와도
        6턴째 한가운데로 떨어진다. 이 명령이 그 약속을 지키는 자리다.

        정산으로 닫지 않는 이유: 판정은 나눈 이야기를 보고 매기므로, 두 마디 하고
        나간 판을 정산하면 언제나 FAIL 이 된다. 그건 "없던 일"이 아니라 "졌다"다.
        `ABANDONED` 는 그래서 있는 상태이며, 여기가 그리로 가는 유일한 길이다.

        이미 끝난 run 은 그대로 둔다 — 결과를 보고 나가는 것도 나가는 것이라,
        되돌려주지 않고 조용히 지금 상태를 돌려준다(멱등).
        """
        rec = self._handle.require(run_id, user_id=user_id)
        if rec.snapshot.status in (ChapterStatus.COMPLETED, ChapterStatus.ABANDONED):
            return self._query.get(run_id, user_id=user_id)

        before = rec.snapshot
        after = replace(before, status=ChapterStatus.ABANDONED)
        self._handle._repository.abandon_run(
            run_id,
            expected_state_version=rec.state_version,
            before=before,
            after=after,
        )
        return self._query.get(run_id, user_id=user_id)

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        """Settle the chapter as one terminal command — no generation, no dialogue.

        `/finalize` decides the chapter and nothing else. The contract's pinned terminal
        action is authoritative on its own, so no model authors a closing user utterance
        and no character line is written: the deterministic settlement over the already
        assessed turns *is* the answer, and the run completes carrying only the ordinary
        dialogue it actually produced.

        Nothing on this path reaches a provider. No dialogue or final-writer call is
        made, so there is no generated output to evaluate and no output-safety pass, and
        no voice is dispatched. That is why the only operational record this command
        leaves is the settlement itself (`chapter.finalized`), with no latency, provider,
        or generated text to report — a finalize that appeared in provider telemetry
        would mean this contract had been broken.

        The caller is api-server, which owns the decision to finalize; chat-svc does not
        settle a chapter on its own. Ordinary turns stop at the ten-turn budget by
        leaving the run `RESOLVING` with input closed, and it stays there until this
        command arrives.

        Idempotency is a property of **state**, not of a stored action key. A COMPLETED
        run replays its settled result for any `clientActionId` — the same one or a
        different one — because a settled chapter has exactly one answer and a client
        that retries with a fresh id (a new process, a lost response, a rotated key)
        must still get it rather than a 409. `clientActionId` stays required as the
        caller's own request identity; `tts_client_id` is accepted for wire
        compatibility and deliberately ignored, since this path never speaks.
        """

        del tts_client_id  # legacy wire field: settlement-only finalize dispatches no voice
        action_id = client_action_id.strip()
        if not action_id:
            raise RuntimeUseCaseError("clientActionId must not be empty")
        rec = self._handle.require(run_id, user_id=user_id)
        job = self._handle._repository.generation_job_for_run(run_id)
        if job is not None and job.status in _ACTIVE_GENERATION_STATUSES:
            # Ahead of every transition below: an in-flight ordinary turn may still
            # commit a turn this settlement would have to judge.
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        if rec.snapshot.status is ChapterStatus.COMPLETED:
            return self._finalize_dto(rec, route="FINALIZE_REPLAY")
        if rec.snapshot.status is ChapterStatus.ABANDONED:
            # Not a settlement candidate, and not a transient condition either. Raised
            # here rather than left to `begin_finalization`'s runtime violation, which
            # would surface as 400 RUNTIME_ERROR/retryable=true and invite a retry that
            # can never succeed. The pre-rewrite contract was 409 CHAPTER_NOT_ACTIVE
            # with retryable=false, and an abandoned run still means exactly that.
            raise ChapterNotActive("CHAPTER_NOT_ACTIVE")
        if rec.pending_final:
            # A run left mid-completion by the **legacy** proposal path: the proposal is
            # committed, its character line is not. This command cannot finish it —
            # completing it needs the final dialogue that path owes, and finalize
            # generates nothing. Quarantine it explicitly, for the same reason
            # ABANDONED is refused above: `begin_finalization` rejects the committed
            # proposal as a runtime violation, which surfaces as 400
            # RUNTIME_ERROR/retryable=true and invites a retry that can never succeed.
            #
            # This is a compatibility quarantine, not a recovery. The state stays
            # exactly as it is and its own path — a further `send_message`, which
            # resumes through `retry_final` — remains the way it completes. Nothing
            # here converts a legacy run into a settlement-only one.
            raise ChapterNotActive("CHAPTER_NOT_ACTIVE")
        prev = _axes(rec.snapshot.state)
        if (
            self._handle._assessment_mode == ASSESSMENT_MODE_INLINE
            and run_id in self._handle._pending_assessments
        ):
            # Inline mode's only remaining recovery window. Input is already closed on
            # an exhausted run, so `send_message` answers CHAPTER_NOT_ACTIVE and cannot
            # drain this; without the retry the barrier below would judge a run whose
            # last turn was never projected. This is an ordinary-turn assessment, not
            # terminal generation.
            self._recovery.retry_pending_assessment(rec)

        before = rec.snapshot
        try:
            resolving = self._handle._runtime.begin_finalization(before)
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        if resolving is not before:
            # ACTIVE → RESOLVING freezes the ordinary cutoff at the turns committed
            # right now, and does so durably **before** the barrier wait: the cutoff a
            # retry reuses must be the one this attempt froze, not one recomputed from
            # whatever the transcript looks like later.
            rec.state_version = self._handle._repository.begin_final(
                rec.run_id,
                expected_state_version=rec.state_version,
                before=before,
                after=resolving,
            )
            rec.snapshot = resolving

        try:
            self.resume_settlement(rec, terminal_action_present=True)
            return self._complete_without_dialogue(rec, prev)
        except ConcurrentRunUpdate as conflict:
            return self._converge_after_concurrent_finalize(rec, prev, conflict)

    def _converge_after_concurrent_finalize(
        self, rec: RunRecord, prev: dict[str, int], conflict: ConcurrentRunUpdate
    ) -> dict[str, Any]:
        """One reload after a lost CAS — converge if it was another finalize, else 409.

        Two finalize callers on the same RESOLVING run are running the *same* command
        over the same committed state, and the settlement is deterministic: whatever
        the winner decided is byte-for-byte what this caller would have decided. So a
        lost CAS here is not a conflict to report — answering 409 would hide an answer
        that already exists and ask for a retry that cannot produce anything different.

        Exactly one reload is attempted, and only two reloaded shapes are absorbed:

        * COMPLETED — the winner finished; replay its stored result;
        * RESOLVING with a settlement already written — the winner settled but has not
          completed yet; finish the completion, which writes no dialogue and calls no
          provider, so doing it from here is the same work the winner would do.

        Anything else is an unrelated concurrent mutation (a turn, an assessment
        projection, an abandon) and keeps its `ConcurrentRunUpdate` → 409/retryable.
        The completion below may itself lose a CAS to the winner finishing in the
        meantime; that is re-read once through the same reload and then given up on.
        This is deliberately not a loop: a bounded convergence cannot spin, and a run
        still unsettled after one reload is not this command to fix.

        The original conflict is re-raised explicitly rather than with a bare `raise`,
        so the error a caller sees is this run's lost CAS regardless of where in the
        convergence it was decided to give up.
        """

        reloaded = self._handle.record(rec.run_id, user_id=rec.user_id)
        if reloaded is None:
            raise conflict
        if reloaded.snapshot.status is ChapterStatus.COMPLETED:
            return self._finalize_dto(reloaded, route="FINALIZE_REPLAY")
        if (
            reloaded.snapshot.status is ChapterStatus.RESOLVING
            and reloaded.snapshot.settlement is not None
            and reloaded.snapshot.final_proposal is None
        ):
            try:
                return self._complete_without_dialogue(reloaded, prev)
            except ConcurrentRunUpdate as second:
                settled = self._handle.record(reloaded.run_id, user_id=reloaded.user_id)
                if settled is None or settled.snapshot.status is not ChapterStatus.COMPLETED:
                    raise second
                return self._finalize_dto(settled, route="FINALIZE_REPLAY")
        raise conflict

    def _complete_without_dialogue(self, rec: RunRecord, prev: dict[str, int]) -> dict[str, Any]:
        """Complete a command-settled chapter and persist it — no line, no key.

        `client_message_id=None` is passed deliberately: the completion writes no
        dialogue row, and the adapters reject a key with nothing to attach it to.
        Replay does not need one anyway — the COMPLETED state is what this command
        replays from.
        """

        settled = rec.snapshot
        settlement = settled.settlement
        if settlement is None:
            # `complete_without_dialogue` rejects this too, but state the invariant here
            # and **before** the write: the settlement read below feeds the operational
            # event after the completion is durable, and an `assert` would be stripped
            # under `python -O` — leaving an already-settled chapter to fail on a
            # `None` attribute instead of reporting what it decided.
            raise RuntimeUseCaseError("completion requires a settlement")
        try:
            completed = self._handle._runtime.complete_without_dialogue(settled)
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc

        if rec.content is None:
            raise RuntimeUseCaseError("run is missing typed content")
        completing_playthrough = (
            completed.settlement is not None
            and completed.settlement.outcome is ChapterOutcome.PASS
            and rec.content.journey_chapters[-1].chapter_uid == rec.chapter_uid
            and all(
                predecessor in {archive.chapter_uid for archive in rec.prior_archives}
                for predecessor in rec.content.chapter.required_predecessors
            )
        )
        rec.state_version = self._handle._repository.record_completion(
            rec.run_id,
            expected_state_version=rec.state_version,
            before=settled,
            after=completed,
            client_message_id=None,
            complete_playthrough=completing_playthrough,
        )
        rec.snapshot = completed
        # After `record_completion` only: this line is the operational record of a
        # settlement that is now durable, so a failed write must not leave one behind.
        # Replay returns above without reaching here, which keeps the event a record of
        # the transition rather than of how many times the command was called.
        #
        # The decision is read off the stored settlement — outcome, its bounded reason
        # codes, and the cutoff turn it judged. Nothing generated appears because
        # nothing was generated: this path calls no provider, writes no dialogue, and
        # dispatches no voice, so there is no latency, provider, or text to report.
        #
        # `settlement` is the one bound above: completing only changes `status`, so the
        # decision this reports is the same object the write persisted.
        emit_operational_event(
            LOGGER,
            "chapter.finalized",
            runId=rec.run_id,
            outcome=settlement.outcome.value,
            reasonCodes=list(settlement.reason_codes),
            cutoffTurn=settlement.metrics.settlement_cutoff_turn,
        )
        # A settlement-only PASS archives its ordinary turns: this command writes no
        # terminal pair, and the archive keeps only what the run actually said. Such a
        # run is a carryover source like any other completed PASS.
        rec.pass_archive = pass_archive_of(
            completed, rec.quest_session_id, chapter_uid=rec.chapter_uid
        )
        dto = self._finalize_dto(rec, route="FINALIZE", prev_axes=prev)
        rec.prev_axes = _axes(completed.state)
        return dto

    def _finalize_dto(
        self,
        rec: RunRecord,
        *,
        route: str,
        prev_axes: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """The terminal run body for a finalize, shaped by **the stored run**.

        A settlement-only completion carries no `characterDialogue` and no
        `userFinalMessage`: this command wrote neither, so `messages` holds only the
        ordinary turns the run really played, and an explicit check below pins that.

        A run completed through the legacy proposal path is a different stored shape,
        and replaying it must return the terminal line it actually has. Forcing the
        settlement-only shape onto it would make a client that already received its
        final dialogue lose it on any retry — the response describes what the run is,
        not which command was invoked.

        The reaction reports the settlement — outcome and reason codes — read off the
        stored decision, so a replay reproduces it byte for byte. A replay pins its
        baseline to the current axes, since a call that decided nothing moved nothing.

        Both invariants below are raised, not asserted. They describe **stored** state
        rather than a local coding mistake, and `python -O` strips asserts: under it a
        settlement-less run would die on `None.outcome` and a half-applied pair would
        be published as if it were a chapter that simply had no closing line. An
        invariant worth enforcing has to be enforced with optimization on.
        """

        snap = rec.snapshot
        settlement = snap.settlement
        if settlement is None:
            raise RuntimeUseCaseError(f"run {rec.run_id} is completed without a settlement")
        legacy_dialogue = snap.final_character_dialogue
        if legacy_dialogue is None:
            # Settlement-only: neither half of the terminal pair may exist. A run
            # holding one without the other is a half-applied completion, and building
            # a body from it would publish that inconsistency as if it were a chapter
            # that simply had no closing line.
            if snap.final_proposal is not None:
                raise RuntimeUseCaseError(
                    f"run {rec.run_id} has a final proposal without a final dialogue; "
                    "settlement-only completion writes neither"
                )
        return self._query._dto(
            rec,
            character_dialogue=legacy_dialogue,
            route=route,
            reaction={
                "polarity": (
                    "POSITIVE" if settlement.outcome is ChapterOutcome.PASS else "NEUTRAL"
                ),
                "label": "정산이 완료되었습니다.",
                "reasonCodes": list(settlement.reason_codes),
            },
            prev_axes=prev_axes if prev_axes is not None else _axes(snap.state),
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
            snap = self._handle._runtime.settle(
                proposed,
                next_chapter_uid=_next_chapter_uid(rec),
            )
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

    def resume_settlement(self, rec: RunRecord, *, terminal_action_present: bool = False) -> None:
        """Settle a RESOLVING run from committed state — after the barrier, if any.

        The barrier belongs here rather than at each caller because every path that
        settles goes through this one method: the proposal turn itself
        (`_handle_final_enqueued`), the settlement-only `finalize` command, and the one
        derived recovery branch (`retry_final` with a missing settlement). In enqueue
        mode each of them must wait for the same cutoff, and a resumed run has no other
        way to learn it is still waiting — `RESOLVING + settlement is None` is both the
        stranded-write state those branches recover and the ordinary state of a run
        parked at the barrier. In inline mode `await_assessment_barrier` returns without
        doing anything, so this method behaves exactly as it did before enqueue mode
        existed.

        There is deliberately no "settle an exhausted, proposal-less run right here"
        entry point any more. That helper is what a turn path would reach for to decide
        a chapter at budget exhaustion, and reviving it would revive the auto-FAIL this
        spec removed: an exhausted run waits in RESOLVING for the api-server-owned
        `/finalize` and for nothing else.

        `terminal_action_present` names the chapter's terminal action for the judge.
        A `/finalize` command passes `True`: the command itself **is** the terminal
        action, even though it records no `FinalProposal`. The default `False` keeps
        the legacy dialogue-proposal callers reading presence off the snapshot, which
        is what `settle(terminal_action_present=None)` does.
        """

        cutoff = rec.snapshot.settlement_cutoff_turn
        if cutoff is not None:
            self.await_assessment_barrier(rec, cutoff=cutoff)
        before = rec.snapshot
        try:
            settled = self._handle._runtime.settle(
                before,
                terminal_action_present=True if terminal_action_present else None,
                next_chapter_uid=_next_chapter_uid(rec),
            )
        except ChapterRuntimeViolation as exc:
            raise RuntimeUseCaseError(str(exc)) from exc
        if settled is before:
            # Already settled (a recovered run whose settlement write did land, or a
            # replayed command): nothing to persist, and `record_settlement` would be
            # a no-op diff the adapters reject.
            return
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
                chapter_key=snap.contract.chapter_key,
                scene_key=snap.contract.scene_key,
                meeting_context=rec.meeting_context,
                history=_history_from_turns(snap.dialogue_turns),
                user_proposal=snap.final_proposal.user_message,
                outcome=snap.settlement.outcome,
                required_character_act=snap.settlement.required_character_act,
                response_context=response_context(
                    snap.contract.chapter_key,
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
                snap = self._handle._runtime.complete(snap, final_character_dialogue=final_dialogue)
            except ChapterRuntimeViolation as exc:
                raise RuntimeUseCaseError(str(exc)) from exc
        else:
            # A failure with no character act (no proposal was ever present) —
            # this path is only reached via a proposal, so the settlement judge
            # always pins an act here today; kept for contract-driven chapters
            # that could settle a proposal-present failure with no act. No final
            # dialogue line.
            snap = replace(snap, status=ChapterStatus.COMPLETED)

        if rec.content is None:
            raise RuntimeUseCaseError("run is missing typed content")
        completing_playthrough = (
            snap.settlement.outcome is ChapterOutcome.PASS
            and rec.content.journey_chapters[-1].chapter_uid == rec.chapter_uid
            and all(
                predecessor in {archive.chapter_uid for archive in rec.prior_archives}
                for predecessor in rec.content.chapter.required_predecessors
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
                        character_uid=rec.character_uid,
                        user_id=rec.user_id,
                        voice_set=rec.voice_set,
                    )
                ),
                run_id=rec.run_id,
                dialogue=snap.final_character_dialogue,
                mode=self._tts_dispatch_mode,
            )
        rec.pass_archive = pass_archive_of(snap, rec.quest_session_id, chapter_uid=rec.chapter_uid)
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
