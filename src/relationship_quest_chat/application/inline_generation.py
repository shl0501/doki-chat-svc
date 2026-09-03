"""Request-coupled dialogue generation with durable attempt fencing."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Protocol, TypeVar
from uuid import uuid4

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.generation_failure import (
    GenerationFailureAction,
    GenerationStage,
    classify_generation_failure,
)
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    POLICY_REVISION,
    SAFE_BOUNDARY_RESPONSE,
    SafetyAction,
    SafetyPolicy,
)
from relationship_quest_chat.application.voice_dispatch import speak_committed_segments
from relationship_quest_chat.chat_generation_worker.dialogue import (
    GeneratedTurnText,
    PipelineTextGenerator,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationJob,
    OpeningSource,
    TextSegment,
    TtsDispatchMode,
    TurnOutputEvent,
    character_text_segments,
    generation_user_text_equal,
    segment_dialogue,
)
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    is_operational_token,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    AssessmentBacklog,
    ChapterRunRepository,
    GenerationInProgress,
    IdempotencyKeyReused,
    OpeningWindowClosed,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import TtsClient, VoiceChannel

T = TypeVar("T")
LOGGER = logging.getLogger(__name__)


class InlineGenerationLease(Protocol):
    async def release(self) -> None: ...


class InlineGenerationCapacity(Protocol):
    async def acquire(self) -> InlineGenerationLease: ...


class BoundedCallRunner(Protocol):
    async def run(self, operation: Callable[..., T], *args: object, **kwargs: object) -> T: ...


@dataclass(frozen=True, slots=True)
class InlineEvent:
    event: str | None
    payload: dict[str, object] | None = None
    durable: TurnOutputEvent | None = None
    comment: str | None = None


class InlineGenerationService:
    def __init__(
        self,
        repository: ChapterRunRepository,
        *,
        text: PipelineTextGenerator,
        capacity: InlineGenerationCapacity,
        calls: BoundedCallRunner,
        lease_seconds: float,
        provider_timeout_seconds: float,
        heartbeat_seconds: float = 10.0,
        safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
        generated_session_opening_enabled: bool = False,
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        text_only_beta: bool = False,
        voice_live_channel_ttl_seconds: float = 30.0,
    ) -> None:
        self._repository = repository
        self._text = text
        self._capacity = capacity
        self._calls = calls
        self._lease_seconds = lease_seconds
        self._provider_timeout = provider_timeout_seconds
        self._heartbeat = heartbeat_seconds
        self._runtime = ChapterRuntime()
        self._safety = safety_policy
        self._generated_session_opening_enabled = generated_session_opening_enabled
        self._tts = tts
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)
        self._text_only_beta = text_only_beta
        self._voice_live_channel_ttl = voice_live_channel_ttl_seconds
        self._speech_tasks: set[asyncio.Task[None]] = set()

    async def open(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
    ) -> InlineGenerationSession:
        existing = await self._calls.run(
            self._repository.generation_job_for_message, run_id, client_message_id
        )
        if existing is not None:
            if not generation_user_text_equal(existing.user_text, user_text):
                raise IdempotencyKeyReused("client message id was reused")
            if existing.status.value == "READY" or (
                existing.status.value == "FAILED" and existing.last_error_retryable is not True
            ):
                terminal = await self._calls.run(
                    self._repository.generation_terminal_event,
                    existing.job_id,
                    claim_attempt=existing.attempts,
                )
                durable = await self._calls.run(
                    self._repository.generation_events_after,
                    run_id,
                    after_event_id=0,
                )
                accepted = next(
                    (
                        event
                        for event in reversed(durable)
                        if event.job_id == existing.job_id
                        and event.event_type == "accepted"
                        and event.payload.get("attempt") == existing.attempts
                    ),
                    None,
                )
                disposition = (
                    GenerationAttemptDisposition.READY_REPLAY
                    if existing.status.value == "READY"
                    else GenerationAttemptDisposition.FAILED_REPLAY
                )
                emit_operational_event(
                    LOGGER,
                    "generation.replayed",
                    executionMode="inline",
                    resolution=(
                        "ready"
                        if disposition is GenerationAttemptDisposition.READY_REPLAY
                        else "failed"
                    ),
                    attempt=existing.attempts,
                )
                return InlineGenerationSession(
                    self,
                    existing,
                    None,
                    accepted,
                    terminal,
                    disposition=disposition,
                )
            if existing.status.value != "FAILED":
                raise GenerationInProgress(f"generation already active for run: {run_id}")
        depth = await self._calls.run(self._repository.pending_assessment_count, run_id)
        if depth >= MAX_PENDING_ASSESSMENTS:
            emit_operational_event(LOGGER, "assessment.backlog_rejected", depth=depth)
            raise AssessmentBacklog("assessment backlog is full")
        lease = await self._capacity.acquire()
        try:
            started = await self._calls.run(
                self._repository.start_generation_attempt,
                run_id,
                client_message_id,
                user_text,
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=tts_client_id,
                lease_seconds=self._lease_seconds,
            )
        except BaseException:
            await lease.release()
            raise
        if started.disposition is not GenerationAttemptDisposition.STARTED:
            await lease.release()
        else:
            emit_operational_event(
                LOGGER,
                "generation.accepted",
                executionMode="inline",
                attempt=started.job.attempts,
            )
            if existing is not None:
                emit_operational_event(
                    LOGGER,
                    "generation.retry",
                    role="generation",
                    executionMode="inline",
                    attempt=started.job.attempts,
                    failureKind="unknown",
                )
        return InlineGenerationSession(
            self,
            started.job,
            lease,
            started.accepted,
            started.terminal,
            disposition=started.disposition,
        )

    async def open_opening(
        self,
        run_id: str,
        client_message_id: str,
        *,
        tts_client_id: str | None = None,
    ) -> InlineGenerationSession:
        """Start or replay the one durable turn-zero opening attempt."""

        existing = await self._calls.run(self._repository.opening_generation_job, run_id)
        if existing is not None:
            if existing.status.value == "READY" or (
                existing.status.value == "FAILED" and existing.last_error_retryable is not True
            ):
                terminal = await self._calls.run(
                    self._repository.generation_terminal_event,
                    existing.job_id,
                    claim_attempt=existing.attempts,
                )
                durable = await self._calls.run(
                    self._repository.generation_events_after,
                    run_id,
                    after_event_id=0,
                )
                accepted = next(
                    (
                        event
                        for event in reversed(durable)
                        if event.job_id == existing.job_id
                        and event.event_type == "accepted"
                        and event.payload.get("attempt") == existing.attempts
                    ),
                    None,
                )
                return InlineGenerationSession(
                    self,
                    existing,
                    None,
                    accepted,
                    terminal,
                    disposition=(
                        GenerationAttemptDisposition.READY_REPLAY
                        if existing.status.value == "READY"
                        else GenerationAttemptDisposition.FAILED_REPLAY
                    ),
                )
            if existing.status.value != "FAILED":
                raise GenerationInProgress(f"generation already active for run: {run_id}")

        lease = await self._capacity.acquire()
        try:
            started = await self._calls.run(
                self._repository.start_opening_attempt,
                run_id,
                client_message_id,
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=tts_client_id,
                lease_seconds=self._lease_seconds,
            )
        except OpeningWindowClosed:
            await lease.release()
            emit_operational_event(
                LOGGER,
                "session_opening.window_closed",
                executionMode="inline",
            )
            raise
        except BaseException:
            await lease.release()
            raise
        if started.disposition is not GenerationAttemptDisposition.STARTED:
            await lease.release()
        return InlineGenerationSession(
            self,
            started.job,
            lease if started.disposition is GenerationAttemptDisposition.STARTED else None,
            started.accepted,
            started.terminal,
            disposition=started.disposition,
        )

    async def _opening_stream(self, job: GenerationJob) -> AsyncIterator[str | GeneratedTurnText]:
        if self._generated_session_opening_enabled:
            async for event in self._text.stream_opening(job):
                yield event
            return
        persisted = await self._calls.run(self._repository.load_run, job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments(CHAPTER_OPENING_LINE),
            dialogue=CHAPTER_OPENING_LINE,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )

    def dispatch_voice(
        self,
        job: GenerationJob,
        segments: tuple[TextSegment, ...],
        *,
        opened_at: float,
    ) -> None:
        """커밋 직후 한 번, 확정 segments를 음성 채널로 보내는 task를 예약한다.

        output_ready yield보다 먼저 예약해야 클라이언트가 끊겨도 발화가 살아남는다.
        예약만 하고 기다리지 않으므로 텍스트 이벤트 전달을 지연시키지 않는다.
        """

        if self._tts is None or self._text_only_beta:
            return
        if job.tts_client_id is None or not segments:
            return
        if time.monotonic() - opened_at > self._voice_live_channel_ttl:
            return
        task = asyncio.create_task(self._speak_committed(job, segments))
        self._speech_tasks.add(task)
        task.add_done_callback(self._speech_tasks.discard)

    async def _speak_committed(
        self, job: GenerationJob, segments: tuple[TextSegment, ...]
    ) -> None:
        try:
            persisted = await self._calls.run(self._repository.load_run, job.run_id)
            channel = VoiceChannel(
                client_id=job.tts_client_id,
                character_uid=persisted.character_uid,
                user_id=persisted.user_id,
                voice_set=persisted.voice_set,
            )
            await asyncio.to_thread(
                speak_committed_segments,
                self._tts,
                channel=channel,
                run_id=job.run_id,
                turn_ref=str(job.turn_no),
                segments=segments,
                mode=self._tts_dispatch_mode,
            )
        except Exception:
            LOGGER.exception("inline voice dispatch failed for %s", job.run_id)


class InlineGenerationSession:
    def __init__(
        self,
        service: InlineGenerationService,
        job: GenerationJob,
        lease: InlineGenerationLease | None,
        accepted: TurnOutputEvent | None,
        terminal: TurnOutputEvent | None,
        *,
        disposition: GenerationAttemptDisposition = GenerationAttemptDisposition.STARTED,
    ) -> None:
        self._service = service
        self.job = job
        self._lease = lease
        self._accepted = accepted
        self._terminal = terminal
        self.disposition = disposition
        self._committed = terminal is not None and terminal.event_type == "output_ready"
        self._opened_at = time.monotonic()

    async def events(self) -> AsyncIterator[InlineEvent]:
        if self._accepted is not None:
            yield InlineEvent("accepted", durable=self._accepted)
        if self._terminal is not None:
            if self.job.turn_no == 0:
                if self._terminal.event_type == "output_ready":
                    source = self._terminal.payload.get("source")
                    if source in {item.value for item in OpeningSource}:
                        emit_operational_event(
                            LOGGER,
                            "session_opening.completed",
                            source=source,
                            executionMode="inline",
                            latencyMs=0,
                        )
                elif self._terminal.event_type == "failed":
                    emit_operational_event(
                        LOGGER,
                        "session_opening.failed",
                        failureKind="unknown",
                        retryable=self._terminal.payload.get("retryable") is True,
                        executionMode="inline",
                        latencyMs=0,
                    )
            yield InlineEvent(self._terminal.event_type, durable=self._terminal)
            return
        if self.job.turn_no == 0:
            async for event in self._opening_events():
                yield event
            return
        draft_id = f"draft_{uuid4().hex}"
        seq = 0
        draft: list[str] = []
        stream = self._service._text.stream(self.job)
        iterator = stream.__aiter__()
        provider_started = time.monotonic()
        pending: asyncio.Task | None = None
        try:
            async with asyncio.timeout(self._service._provider_timeout):
                while True:
                    if pending is None:
                        pending = asyncio.create_task(anext(iterator))
                    done, _ = await asyncio.wait({pending}, timeout=self._service._heartbeat)
                    if not done:
                        try:
                            await self._service._calls.run(
                                self._service._repository.renew_generation_lease,
                                self.job.job_id,
                                claim_attempt=self.job.attempts,
                                lease_seconds=self._service._lease_seconds,
                            )
                        except Exception:
                            emit_operational_event(
                                LOGGER,
                                "generation.lease_renewal_failed",
                                executionMode="inline",
                                attempt=self.job.attempts,
                            )
                            raise
                        yield InlineEvent(None, comment="keepalive")
                        continue
                    try:
                        item = pending.result()
                    except StopAsyncIteration:
                        break
                    finally:
                        pending = None
                    if isinstance(item, str):
                        for piece in _utf8_pieces(item, 7000):
                            draft.append(piece)
                            yield InlineEvent(
                                "draft_delta",
                                {
                                    "generationJobId": self.job.job_id,
                                    "turnNo": self.job.turn_no,
                                    "attempt": self.job.attempts,
                                    "draftId": draft_id,
                                    "seq": seq,
                                    "text": piece,
                                },
                            )
                            seq += 1
                        continue
                    if not isinstance(item, GeneratedTurnText):
                        raise RuntimeError("inline pipeline emitted an unknown event")
                    provider_fields: dict[str, object] = {
                        "role": "generation",
                        "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
                    }
                    if item.provider_telemetry is not None:
                        telemetry = item.provider_telemetry
                        provider_fields.update(
                            provider=telemetry.provider,
                            endpoint=telemetry.endpoint,
                            ttftMs=telemetry.ttft_ms,
                            latencyMs=telemetry.latency_ms,
                            chunkCount=telemetry.chunk_count,
                        )
                    emit_operational_event(LOGGER, "provider.completed", **provider_fields)
                    try:
                        safe = self._service._safety.evaluate_output(item.dialogue)
                    except Exception:
                        safe = None
                    if safe is None or safe.action is SafetyAction.BLOCK:
                        item = replace(
                            item,
                            dialogue=SAFE_BOUNDARY_RESPONSE,
                            segments=segment_dialogue(SAFE_BOUNDARY_RESPONSE),
                        )
                    if "".join(draft) != item.dialogue:
                        yield InlineEvent(
                            "draft_reset",
                            {
                                "generationJobId": self.job.job_id,
                                "turnNo": self.job.turn_no,
                                "attempt": self.job.attempts,
                                "discardedDraftId": draft_id,
                                "reasonCode": "FINAL_RECONCILIATION",
                            },
                        )
                    after = self._service._runtime.commit_dialogue(
                        item.snapshot,
                        user_message=self.job.user_text,
                        character_dialogue=item.dialogue,
                    )
                    commit_started = time.monotonic()
                    committed = await self._service._calls.run(
                        self._service._repository.commit_generation_text,
                        self.job.job_id,
                        before=item.persist_before,
                        after=after,
                        expected_state_version=item.state_version,
                        claim_attempt=self.job.attempts,
                        segments=item.segments,
                    )
                    emit_operational_event(
                        LOGGER,
                        "generation.commit",
                        executionMode="inline",
                        latencyMs=max(0, round((time.monotonic() - commit_started) * 1000)),
                    )
                    self._committed = True
                    try:
                        self._service.dispatch_voice(
                            self.job,
                            committed.job.committed_segments,
                            opened_at=self._opened_at,
                        )
                    except Exception:
                        LOGGER.exception(
                            "inline voice dispatch reservation failed for %s", self.job.run_id
                        )
                    emit_operational_event(
                        LOGGER,
                        "generation.completed",
                        role="generation",
                        executionMode="inline",
                        attempt=self.job.attempts,
                        latencyMs=max(0, round((time.monotonic() - provider_started) * 1000)),
                    )
                    for event in committed.sentence_events:
                        yield InlineEvent(event.event_type, durable=event)
                    yield InlineEvent("output_ready", durable=committed.output_ready)
                    return
        except (asyncio.CancelledError, GeneratorExit):
            emit_operational_event(
                LOGGER,
                "generation.disconnect_cancelled",
                executionMode="inline",
                attempt=self.job.attempts,
            )
            raise
        except (AuthorClientError, TimeoutError, ValueError) as exc:
            fields: dict[str, object] = {
                "role": "generation",
                "failureKind": provider_failure_kind(exc),
                "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
            }
            if is_operational_token(getattr(exc, "provider", None)):
                fields["provider"] = exc.provider
            if is_operational_token(getattr(exc, "endpoint", None)):
                fields["endpoint"] = exc.endpoint
            emit_operational_event(LOGGER, "provider.failed", **fields)
            code, retryable = _provider_failure(exc)
            event = await self._fail(code, retryable=retryable)
            emit_operational_event(
                LOGGER,
                "generation.failed",
                role="generation",
                executionMode="inline",
                attempt=self.job.attempts,
                failureKind=provider_failure_kind(exc),
            )
            yield InlineEvent("failed", durable=event)
        except StaleGenerationClaim:
            event = await self._service._calls.run(
                self._service._repository.generation_terminal_event,
                self.job.job_id,
                claim_attempt=self.job.attempts,
            )
            if event is not None:
                self._committed = event.event_type == "output_ready"
                emit_operational_event(
                    LOGGER,
                    "generation.commit_race",
                    executionMode="inline",
                    resolution=("output_ready" if self._committed else "failed"),
                )
                yield InlineEvent(event.event_type, durable=event)
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            closer = getattr(iterator, "aclose", None)
            if callable(closer):
                close_started = time.monotonic()
                await closer()
                emit_operational_event(
                    LOGGER,
                    "generation.provider_closed",
                    executionMode="inline",
                    latencyMs=max(0, round((time.monotonic() - close_started) * 1000)),
                )
            if self._lease is not None:
                await self._lease.release()
            if not self._committed:
                try:
                    await asyncio.wait_for(
                        asyncio.shield(self._fail("CLIENT_DISCONNECTED", retryable=True)), timeout=5
                    )
                except Exception:
                    pass

    async def _opening_events(self) -> AsyncIterator[InlineEvent]:
        draft_id = f"draft_{uuid4().hex}"
        seq = 0
        draft: list[str] = []
        stream = self._service._opening_stream(self.job)
        iterator = stream.__aiter__()
        started = time.monotonic()
        pending: asyncio.Task | None = None
        terminal_recorded = False
        try:
            async with asyncio.timeout(self._service._provider_timeout):
                while True:
                    if pending is None:
                        pending = asyncio.create_task(anext(iterator))
                    done, _ = await asyncio.wait({pending}, timeout=self._service._heartbeat)
                    if not done:
                        await self._service._calls.run(
                            self._service._repository.renew_generation_lease,
                            self.job.job_id,
                            claim_attempt=self.job.attempts,
                            lease_seconds=self._service._lease_seconds,
                        )
                        yield InlineEvent(None, comment="keepalive")
                        continue
                    try:
                        item = pending.result()
                    except StopAsyncIteration as exc:
                        raise RuntimeError(
                            "opening pipeline ended without a completed result"
                        ) from exc
                    finally:
                        pending = None
                    if isinstance(item, str):
                        for piece in _utf8_pieces(item, 7000):
                            draft.append(piece)
                            yield InlineEvent(
                                "draft_delta",
                                {
                                    "generationJobId": self.job.job_id,
                                    "turnNo": 0,
                                    "attempt": self.job.attempts,
                                    "draftId": draft_id,
                                    "seq": seq,
                                    "text": piece,
                                },
                            )
                            seq += 1
                        continue
                    if not isinstance(item, GeneratedTurnText):
                        raise RuntimeError("opening pipeline emitted an unknown event")

                    source = (
                        OpeningSource.GENERATED
                        if self._service._generated_session_opening_enabled
                        else OpeningSource.PINNED
                    )
                    if self._service._generated_session_opening_enabled:
                        self._emit_provider_completed(item, started)
                        try:
                            decision = self._service._safety.evaluate_output(item.dialogue)
                        except Exception:
                            emit_operational_event(
                                LOGGER,
                                "safety.decision",
                                direction="output",
                                action="BLOCK",
                                reasonCode="SAFETY_EVALUATION_FAILED",
                                policyRevision=POLICY_REVISION,
                            )
                            item = await self._fixed_opening_item()
                            source = OpeningSource.FALLBACK
                        else:
                            if decision.action in {SafetyAction.BLOCK, SafetyAction.OBSERVE}:
                                emit_operational_event(
                                    LOGGER,
                                    "safety.decision",
                                    direction="output",
                                    action=decision.action.value,
                                    reasonCode=decision.reason_code or "UNSPECIFIED",
                                    policyRevision=decision.policy_revision,
                                )
                            if decision.action is SafetyAction.BLOCK:
                                item = await self._fixed_opening_item()
                                source = OpeningSource.FALLBACK

                    if draft and (
                        item.draft_reconciliation_required
                        or "".join(draft) != item.dialogue
                        or source is OpeningSource.FALLBACK
                    ):
                        yield self._opening_draft_reset(draft_id)
                    committed = await self._commit_opening(item, source)
                    terminal_recorded = True
                    self._committed = True
                    try:
                        self._service.dispatch_voice(
                            self.job,
                            committed.job.committed_segments,
                            opened_at=self._opened_at,
                        )
                    except Exception:
                        LOGGER.exception(
                            "inline voice dispatch reservation failed for %s", self.job.run_id
                        )
                    emit_operational_event(
                        LOGGER,
                        "session_opening.completed",
                        source=source.value,
                        executionMode="inline",
                        latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                    )
                    for event in committed.sentence_events:
                        yield InlineEvent(event.event_type, durable=event)
                    yield InlineEvent("output_ready", durable=committed.output_ready)
                    return
        except (asyncio.CancelledError, GeneratorExit):
            emit_operational_event(
                LOGGER,
                "generation.disconnect_cancelled",
                executionMode="inline",
                attempt=self.job.attempts,
            )
            raise
        except StaleGenerationClaim:
            event = await self._service._calls.run(
                self._service._repository.generation_terminal_event,
                self.job.job_id,
                claim_attempt=self.job.attempts,
            )
            if event is not None:
                terminal_recorded = True
                self._committed = event.event_type == "output_ready"
                yield InlineEvent(event.event_type, durable=event)
        except Exception as exc:
            failure = classify_generation_failure(exc, stage=GenerationStage.OPENING)
            self._emit_opening_failure(exc, failure.failure_kind, started)
            if failure.action is GenerationFailureAction.FALLBACK:
                if draft:
                    yield self._opening_draft_reset(draft_id)
                try:
                    committed = await self._commit_opening(
                        await self._fixed_opening_item(), OpeningSource.FALLBACK
                    )
                except StaleGenerationClaim:
                    event = await self._service._calls.run(
                        self._service._repository.generation_terminal_event,
                        self.job.job_id,
                        claim_attempt=self.job.attempts,
                    )
                    if event is not None:
                        terminal_recorded = True
                        self._committed = event.event_type == "output_ready"
                        yield InlineEvent(event.event_type, durable=event)
                    return
                except Exception as commit_error:
                    exc = commit_error
                    failure = classify_generation_failure(
                        commit_error, stage=GenerationStage.OPENING
                    )
                else:
                    terminal_recorded = True
                    self._committed = True
                    try:
                        self._service.dispatch_voice(
                            self.job,
                            committed.job.committed_segments,
                            opened_at=self._opened_at,
                        )
                    except Exception:
                        LOGGER.exception(
                            "inline voice dispatch reservation failed for %s", self.job.run_id
                        )
                    emit_operational_event(
                        LOGGER,
                        "session_opening.completed",
                        source=OpeningSource.FALLBACK.value,
                        executionMode="inline",
                        latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                    )
                    for event in committed.sentence_events:
                        yield InlineEvent(event.event_type, durable=event)
                    yield InlineEvent("output_ready", durable=committed.output_ready)
                    return

            code = (
                failure.code
                if failure.action is GenerationFailureAction.RETRY
                else "OPENING_INVARIANT_FAILED"
            )
            retryable = failure.action is GenerationFailureAction.RETRY
            try:
                event = await self._fail(code, retryable=retryable)
            except StaleGenerationClaim:
                event = await self._service._calls.run(
                    self._service._repository.generation_terminal_event,
                    self.job.job_id,
                    claim_attempt=self.job.attempts,
                )
                if event is None:
                    return
            terminal_recorded = True
            self._committed = event.event_type == "output_ready"
            emit_operational_event(
                LOGGER,
                "session_opening.failed",
                failureKind=failure.failure_kind,
                retryable=retryable,
                executionMode="inline",
                latencyMs=max(0, round((time.monotonic() - started) * 1000)),
            )
            yield InlineEvent(event.event_type, durable=event)
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            closer = getattr(iterator, "aclose", None)
            if callable(closer):
                await closer()
            if self._lease is not None:
                await self._lease.release()
            if not terminal_recorded:
                try:
                    await asyncio.wait_for(
                        asyncio.shield(self._fail("CLIENT_DISCONNECTED", retryable=True)), timeout=5
                    )
                except Exception:
                    pass

    async def _fixed_opening_item(self) -> GeneratedTurnText:
        persisted = await self._service._calls.run(
            self._service._repository.load_run, self.job.run_id
        )
        return GeneratedTurnText(
            segments=character_text_segments(CHAPTER_OPENING_LINE),
            dialogue=CHAPTER_OPENING_LINE,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )

    async def _commit_opening(self, item: GeneratedTurnText, source: OpeningSource):
        after = self._service._runtime.pin_opening(item.snapshot, item.dialogue)
        return await self._service._calls.run(
            self._service._repository.commit_opening_text,
            self.job.job_id,
            before=item.persist_before,
            after=after,
            expected_state_version=item.state_version,
            claim_attempt=self.job.attempts,
            segments=item.segments,
            source=source,
        )

    def _opening_draft_reset(self, draft_id: str) -> InlineEvent:
        return InlineEvent(
            "draft_reset",
            {
                "generationJobId": self.job.job_id,
                "turnNo": 0,
                "attempt": self.job.attempts,
                "discardedDraftId": draft_id,
                "reasonCode": "OUTPUT_REJECTED",
            },
        )

    def _emit_provider_completed(self, item: GeneratedTurnText, started: float) -> None:
        fields: dict[str, object] = {
            "role": "generation",
            "latencyMs": max(0, round((time.monotonic() - started) * 1000)),
        }
        if item.provider_telemetry is not None:
            telemetry = item.provider_telemetry
            fields.update(
                provider=telemetry.provider,
                endpoint=telemetry.endpoint,
                ttftMs=telemetry.ttft_ms,
                latencyMs=telemetry.latency_ms,
                chunkCount=telemetry.chunk_count,
            )
        emit_operational_event(LOGGER, "provider.completed", **fields)

    def _emit_opening_failure(self, exc: BaseException, failure_kind: str, started: float) -> None:
        fields: dict[str, object] = {
            "role": "generation",
            "failureKind": failure_kind,
            "latencyMs": max(0, round((time.monotonic() - started) * 1000)),
        }
        if is_operational_token(getattr(exc, "provider", None)):
            fields["provider"] = exc.provider
        if is_operational_token(getattr(exc, "endpoint", None)):
            fields["endpoint"] = exc.endpoint
        emit_operational_event(LOGGER, "provider.failed", **fields)

    async def _fail(self, code: str, *, retryable: bool) -> TurnOutputEvent:
        terminal = await self._service._calls.run(
            self._service._repository.generation_terminal_event,
            self.job.job_id,
            claim_attempt=self.job.attempts,
        )
        if terminal is not None:
            self._committed = terminal.event_type == "output_ready"
            emit_operational_event(
                LOGGER,
                "generation.commit_race",
                executionMode="inline",
                resolution=("output_ready" if self._committed else "failed"),
            )
            return terminal
        failed = await self._service._calls.run(
            self._service._repository.fail_generation,
            self.job.job_id,
            error_code=code,
            retryable=retryable,
            message="",
            claim_attempt=self.job.attempts,
        )
        resolution: str | None = None
        if failed.event_type == "output_ready":
            self._committed = True
            resolution = "output_ready"
        elif failed.event_type == "failed":
            winning_code = failed.payload.get("errorCode")
            if isinstance(winning_code, str) and winning_code != code:
                resolution = "failed"
        if resolution is not None:
            emit_operational_event(
                LOGGER,
                "generation.commit_race",
                executionMode="inline",
                resolution=resolution,
            )
        return failed


def _utf8_pieces(text: str, maximum: int) -> tuple[str, ...]:
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for char in text:
        width = len(char.encode("utf-8"))
        if current and size + width > maximum:
            pieces.append("".join(current))
            current = []
            size = 0
        current.append(char)
        size += width
    if current:
        pieces.append("".join(current))
    return tuple(pieces)


def _provider_failure(error: BaseException) -> tuple[str, bool]:
    failure = classify_generation_failure(error)
    return failure.code, failure.retryable
