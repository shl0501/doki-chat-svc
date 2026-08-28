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
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SAFE_BOUNDARY_RESPONSE,
    SafetyAction,
    SafetyPolicy,
)
from relationship_quest_chat.chat_generation_worker.dialogue import (
    GeneratedTurnText,
    PipelineTextGenerator,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationJob,
    TurnOutputEvent,
    generation_user_text_equal,
    segment_dialogue,
)
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    is_operational_token,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import AuthorClientError, ProviderUnconfigured
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentBacklog,
    ChapterRunRepository,
    GenerationInProgress,
    IdempotencyKeyReused,
    StaleGenerationClaim,
)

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
        if depth >= 2:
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

    async def events(self) -> AsyncIterator[InlineEvent]:
        if self._accepted is not None:
            yield InlineEvent("accepted", durable=self._accepted)
        if self._terminal is not None:
            yield InlineEvent(self._terminal.event_type, durable=self._terminal)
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
    if isinstance(error, TimeoutError):
        return "PROVIDER_TIMEOUT", True
    if isinstance(error, ProviderUnconfigured):
        return "PROVIDER_UNCONFIGURED", False
    if isinstance(error, ValueError):
        return "DIALOGUE_RESPONSE_INVALID", False
    retryable = getattr(error, "retryable", None)
    if retryable is False:
        return "PROVIDER_REQUEST_REJECTED", False
    status = getattr(error, "status_code", None)
    if status == 429:
        return "PROVIDER_RATE_LIMITED", True
    if isinstance(status, int) and status >= 500:
        return "PROVIDER_UNAVAILABLE", True
    if "Permanent" in type(error).__name__ or (isinstance(status, int) and 400 <= status < 500):
        return "PROVIDER_REQUEST_REJECTED", False
    return "PROVIDER_UNAVAILABLE", True
