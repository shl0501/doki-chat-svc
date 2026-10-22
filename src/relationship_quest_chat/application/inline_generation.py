"""Request-coupled dialogue generation with durable attempt fencing."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass, replace
from typing import Protocol, TypeVar
from uuid import uuid4

from relationship_quest_chat.application.async_cleanup import wait_for_cleanup
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.dialogue import (
    GeneratedTurnText,
    PipelineTextGenerator,
)
from relationship_quest_chat.application.errors import (
    ApplicationError,
    BoundedCallCapacityExceeded,
    GenerationCapacityExceeded,
)
from relationship_quest_chat.application.generation_execution_owner import GenerationExecutionOwner
from relationship_quest_chat.application.generation_failure import (
    GenerationFailureAction,
    GenerationStage,
    classify_application_failure,
    classify_generation_failure,
)
from relationship_quest_chat.application.run_support import chapter_opening_line
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    POLICY_REVISION,
    SafetyAction,
    SafetyPolicy,
    safe_boundary_response,
)
from relationship_quest_chat.application.voice_dispatch import (
    StreamingVoiceDispatch,
    emotion_context_for_content,
    speak_committed_segments,
)
from relationship_quest_chat.domain.prompting.observation import ObservationItem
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
)
from relationship_quest_chat.operations import admission_phases
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    is_operational_token,
    provider_failure_kind,
)
from relationship_quest_chat.operations.generation_context import generation_context
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    AssessmentBacklog,
    ChapterRepositoryError,
    ChapterRunRepository,
    GenerationAdmissionReceipt,
    GenerationInProgress,
    IdempotencyKeyReused,
    OpeningWindowClosed,
    StaleGenerationClaim,
    validate_generation_target,
)
from relationship_quest_chat.ports.turn_output import EmotionContext, TtsClient, VoiceChannel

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


def _event_retained_bytes(event: InlineEvent) -> int:
    def plain(value):
        if isinstance(value, Mapping):
            return {key: plain(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        return value

    durable = event.durable
    value = (
        {
            "generationJobId": durable.job_id,
            "runId": durable.run_id,
            "turnNo": durable.turn_no,
            **dict(durable.payload),
        }
        if durable is not None
        else event.payload
    )
    # Bound UTF-8 payload bytes with conservative wire metadata overhead.
    return (
        len(json.dumps(plain(value), ensure_ascii=False).encode())
        + len((event.comment or event.event or "").encode())
        + 128
    )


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
        tts: TtsClient | None = None,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        stream_voice: bool = False,
        text_only_beta: bool = False,
        voice_live_channel_ttl_seconds: float = 30.0,
        process_owned: bool = False,
        observer_write_timeout_seconds: float = 5.0,
        execution_owner_max_executions: int = 8,
        terminal_commit_wait_seconds: float = 5.0,
        on_reply_committed: Callable[[str, int], None] | None = None,
    ) -> None:
        if not 0 < terminal_commit_wait_seconds < float("inf"):
            raise ValueError("terminal commit wait must be positive and finite")
        self._terminal_commit_wait = terminal_commit_wait_seconds
        self._on_reply_committed = on_reply_committed
        self._repository = repository
        self._text = text
        self._capacity = capacity
        self._calls = calls
        self._lease_seconds = lease_seconds
        self._provider_timeout = provider_timeout_seconds
        self._heartbeat = heartbeat_seconds
        self._runtime = ChapterRuntime()
        self._safety = safety_policy
        self._tts = tts
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)
        self._stream_voice = stream_voice
        self._text_only_beta = text_only_beta
        self._voice_live_channel_ttl = voice_live_channel_ttl_seconds
        self._speech_tasks: set[asyncio.Task[None]] = set()
        self._sessions: set[InlineGenerationSession] = set()
        self._admission_tasks: set[asyncio.Task] = set()
        self._cleanup_tasks: set[asyncio.Task] = set()
        self._shutdown_task = None
        self._live_runs: set[str] = set()
        if not 0 < observer_write_timeout_seconds < float("inf"):
            raise ValueError("observer write timeout must be positive and finite")
        self._observer_write_timeout = observer_write_timeout_seconds
        self._execution_owner = (
            GenerationExecutionOwner(
                max_executions=execution_owner_max_executions,
                size_of=_event_retained_bytes,
            )
            if process_owned
            else None
        )

    def notify_reply_committed(self, run_id: str, turn_no: int) -> None:
        if self._on_reply_committed is None:
            return
        try:
            self._on_reply_committed(run_id, turn_no)
        except Exception:
            # Optional recommendations must never roll back a committed dialogue.
            emit_operational_event(LOGGER, "reply_suggestions.prefetch_skipped", count=1)

    async def aside(
        self,
        run_id: str,
        *,
        user_id: str,
        observation: tuple[ObservationItem, ...],
        tts_client_id: str | None = None,
    ) -> str:
        """관찰된 행동에 캐릭터가 먼저 건네는 한마디. 턴을 쓰지 않고 아무것도 저장하지 않는다.

        이 run 에 진행 중인 턴이 있으면(이 프로세스 기준) 거절한다. 생성 중 턴이 시작돼도
        거절한다 — 사용자가 말을 시작했으면 먼저 건넬 말은 이미 늦었다.
        """

        if run_id in self._live_runs:
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        generated = await self._calls.run(
            self._text.generate_aside, run_id, owner_id=user_id, observation=observation
        )
        if run_id in self._live_runs:
            raise GenerationInProgress(f"a turn started while the aside was generated: {run_id}")
        if (
            tts_client_id is not None
            and self._tts is not None
            and not self._text_only_beta
            and generated.segments
        ):
            task = asyncio.create_task(
                self._speak_aside(run_id, tts_client_id, generated.segments)
            )
            self._speech_tasks.add(task)
            task.add_done_callback(self._speech_tasks.discard)
        return generated.dialogue

    async def _speak_aside(
        self, run_id: str, tts_client_id: str, segments: tuple[TextSegment, ...]
    ) -> None:
        try:
            persisted = await self._calls.run(self._repository.load_run, run_id)
            channel = VoiceChannel(
                client_id=tts_client_id,
                character_uid=persisted.character_uid,
                user_id=persisted.user_id,
                voice_id=persisted.voice_id,
            )
            await asyncio.to_thread(
                speak_committed_segments,
                self._tts,
                channel=channel,
                run_id=run_id,
                turn_ref=f"aside-{uuid4().hex[:12]}",
                segments=segments,
                mode=self._tts_dispatch_mode,
                # 사용자 발화 없이 건네는 한마디다 — user 는 비운다(cue 는 프롬프트용 지시문).
                emotion_context=emotion_context_for_content(
                    persisted.content, user_text="", run_id=run_id
                ),
            )
        except Exception:
            LOGGER.exception("aside voice dispatch failed for %s", run_id)

    async def open(
        self,
        run_id: str,
        client_message_id: str,
        user_text: str,
        *,
        tts_client_id: str | None = None,
        target_attempt: int | None = None,
        observation: tuple[ObservationItem, ...] = (),
    ) -> InlineGenerationSession:
        """`observation`은 새로 시작하는 이번 attempt의 프롬프트에만 쓰인다.

        idempotency 비교·generation job·durable event 어디에도 들어가지 않는다. 같은
        clientMessageId 재시도가 다른 관찰을 실어 와도 같은 메시지다.
        """
        existing = await self._calls.run(
            self._repository.generation_job_for_message, run_id, client_message_id
        )
        if existing is not None:
            if not generation_user_text_equal(existing.user_text, user_text):
                raise IdempotencyKeyReused("client message id was reused")
        validate_generation_target(target_attempt, existing)
        if existing is not None and target_attempt == existing.attempts:
            if run_id in self._live_runs and existing.status.value != "READY":
                raise GenerationInProgress(f"generation owner still active for run: {run_id}")
            # This target cannot start: attempts only advance. Recheck under the
            # repository lock without requiring a provider slot for terminal replay.
            started = await self._calls.run(
                self._repository.start_generation_attempt,
                run_id,
                client_message_id,
                user_text,
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=tts_client_id,
                lease_seconds=self._lease_seconds,
                target_attempt=target_attempt,
            )
            return InlineGenerationSession(
                self,
                started.job,
                None,
                started.accepted,
                started.terminal,
                disposition=started.disposition,
            )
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
        # Terminal replay remains readable after closure. For every new attempt,
        # reject a closed run before reporting transient errors or waiting for a slot.
        # Admission still checks ACTIVE under the run lock if close races this read.
        await self._calls.run(self._repository.require_generation_eligible, run_id)
        if existing is not None and existing.status.value != "FAILED":
            raise GenerationInProgress(f"generation already active for run: {run_id}")
        depth = await self._calls.run(self._repository.pending_assessment_count, run_id)
        replaces_legacy = await self._calls.run(
            self._repository.assessment_admission_replaces_legacy, run_id
        )
        if depth >= MAX_PENDING_ASSESSMENTS and not replaces_legacy:
            emit_operational_event(LOGGER, "assessment.backlog_rejected", depth=depth)
            raise AssessmentBacklog("assessment backlog is full")
        return await self._admit(
            self._repository.start_generation_attempt,
            run_id,
            client_message_id,
            user_text,
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=tts_client_id,
            lease_seconds=self._lease_seconds,
            observation=observation,
            **({"target_attempt": target_attempt} if target_attempt is not None else {}),
        )

    async def _admit(
        self,
        operation,
        run_id: str,
        *args,
        observation: tuple[ObservationItem, ...] = (),
        **kwargs,
    ):
        if self._shutdown_task is not None:
            raise GenerationCapacityExceeded("generation service is draining")
        if run_id in self._live_runs:
            raise GenerationInProgress(f"generation owner still active for run: {run_id}")
        with admission_phases.phase("provider_wait"):
            lease = await self._capacity.acquire()
        if self._shutdown_task is not None:
            await lease.release()
            raise GenerationCapacityExceeded("generation service is draining")
        # No await between ownership registration and task creation. The retained
        # task survives cancellation of the request while its DB future commits.
        if run_id in self._live_runs:
            release = asyncio.create_task(lease.release())
            await wait_for_cleanup(release)
            raise GenerationInProgress(f"generation owner still active for run: {run_id}")
        self._live_runs.add(run_id)

        receipt = GenerationAdmissionReceipt()

        async def admission():
            try:
                with admission_phases.phase("admission_tx"):
                    started = await self._calls.run(
                        operation, run_id, *args, receipt=receipt, **kwargs
                    )
            except BaseException:
                if receipt.started is None:
                    # The adapter never reached its before-commit STARTED receipt.
                    await lease.release()
                    self._live_runs.discard(run_id)
                else:
                    cleanup = asyncio.create_task(self._recover_admission_receipt(receipt, lease))
                    self._cleanup_tasks.add(cleanup)
                    cleanup.add_done_callback(self._cleanup_tasks.discard)
                    await wait_for_cleanup(cleanup)
                raise
            if (
                started.disposition is GenerationAttemptDisposition.STARTED
                and started.accepted is None
            ):
                # An opening replay may report an active job but did not create
                # this process's attempt. Never start a second provider for it.
                await lease.release()
                self._live_runs.discard(run_id)
                raise GenerationInProgress(f"generation already active for run: {run_id}")
            if started.disposition is not GenerationAttemptDisposition.STARTED:
                await lease.release()
                self._live_runs.discard(run_id)
            session = InlineGenerationSession(
                self,
                started.job,
                lease if started.disposition is GenerationAttemptDisposition.STARTED else None,
                started.accepted,
                started.terminal,
                disposition=started.disposition,
                observation=observation,
            )
            if session._lease is not None:
                self._sessions.add(session)
                session._emit("generation.accepted", executionMode="inline")
                await self._start_owned(session)
            return session

        task = asyncio.create_task(admission())
        self._admission_tasks.add(task)
        task.add_done_callback(self._admission_tasks.discard)
        try:
            return await asyncio.shield(task)
        except BaseException:

            async def recover_admission():
                try:
                    session = await task
                except BaseException:
                    return
                await session.aclose()

            cleanup = asyncio.create_task(recover_admission())
            self._cleanup_tasks.add(cleanup)
            cleanup.add_done_callback(self._cleanup_tasks.discard)
            await wait_for_cleanup(cleanup)
            raise

    async def _recover_admission_receipt(self, receipt, lease):
        started = receipt.started
        accepted = started.accepted
        while True:
            try:
                confirmed = await self._calls.run(
                    self._repository.confirm_generation_admission, receipt
                )
                break
            except Exception:
                emit_operational_event(
                    LOGGER,
                    "generation.cleanup_incomplete",
                    executionMode="inline",
                    runId=started.job.run_id,
                    jobId=started.job.job_id,
                    attempt=started.job.attempts,
                )
                await asyncio.sleep(1.0)
        if not confirmed:
            # The captured transaction rolled back. Do not touch a later winner.
            await lease.release()
            self._live_runs.discard(started.job.run_id)
            return
        session = InlineGenerationSession(self, started.job, lease, accepted, None)
        self._sessions.add(session)
        await self._start_owned(session)
        await session.aclose()

    async def _start_owned(self, session):
        if self._execution_owner is None:
            return
        try:
            await self._execution_owner.wait_available()
            session._execution = self._execution_owner.start(
                (session.job.job_id, session.job.attempts),
                session._events,
                cleanup=session._finish_owned,
                renew=session._renew_owned,
                renewal_interval=min(self._heartbeat, self._lease_seconds / 3),
            )
        except Exception:
            # Even a rejected handoff owns a committed attempt. Reconcile its
            # durable failure through the retained session before returning.
            session._cleanup_failure_code = "GENERATION_HANDOFF_FAILED"
            await session.aclose()
            raise
        session._subscription = session._execution.subscribe()

    async def open_opening(
        self,
        run_id: str,
        client_message_id: str,
        *,
        tts_client_id: str | None = None,
        target_attempt: int | None = None,
    ) -> InlineGenerationSession:
        """Start or replay the one durable turn-zero opening attempt."""

        existing = await self._calls.run(self._repository.opening_generation_job, run_id)
        validate_generation_target(target_attempt, existing)
        if existing is not None and target_attempt == existing.attempts:
            if run_id in self._live_runs and existing.status.value != "READY":
                raise GenerationInProgress(f"generation owner still active for run: {run_id}")
            started = await self._calls.run(
                self._repository.start_opening_attempt,
                run_id,
                client_message_id,
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=tts_client_id,
                lease_seconds=self._lease_seconds,
                target_attempt=target_attempt,
            )
            return InlineGenerationSession(
                self,
                started.job,
                None,
                started.accepted,
                started.terminal,
                disposition=started.disposition,
            )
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
                job = existing
                disposition = (
                    GenerationAttemptDisposition.READY_REPLAY
                    if existing.status.value == "READY"
                    else GenerationAttemptDisposition.FAILED_REPLAY
                )
                # 준비된 첫 마디를 새 회선이 다시 열었다(다음 통화) — 회선을 갈아 끼우고 그 회선으로
                # 발화를 다시 보낸다. 같은 회선의 재요청은 텍스트만 재전송한다.
                if (
                    disposition is GenerationAttemptDisposition.READY_REPLAY
                    and tts_client_id is not None
                    and tts_client_id != existing.tts_client_id
                ):
                    await self._calls.run(
                        self._repository.rebind_opening_line, existing.job_id, tts_client_id
                    )
                    job = replace(existing, tts_client_id=tts_client_id)
                    disposition = GenerationAttemptDisposition.READY_SPEAK
                return InlineGenerationSession(
                    self,
                    job,
                    None,
                    accepted,
                    terminal,
                    disposition=disposition,
                )
            if existing.status.value != "FAILED":
                raise GenerationInProgress(f"generation already active for run: {run_id}")

        try:
            return await self._admit(
                self._repository.start_opening_attempt,
                run_id,
                client_message_id,
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=tts_client_id,
                lease_seconds=self._lease_seconds,
                **({"target_attempt": target_attempt} if target_attempt is not None else {}),
            )
        except OpeningWindowClosed:
            emit_operational_event(LOGGER, "session_opening.window_closed", executionMode="inline")
            raise

    async def aclose(self) -> None:
        async def close_all():
            if self._admission_tasks:
                await asyncio.gather(*tuple(self._admission_tasks), return_exceptions=True)
            # Receipt recovery can discover a committed acceptance after the
            # request has ended. Finish every such handoff before closing starts.
            while self._cleanup_tasks:
                await asyncio.gather(*tuple(self._cleanup_tasks), return_exceptions=True)
            await asyncio.gather(*(session.aclose() for session in tuple(self._sessions)))
            if self._execution_owner is not None:
                await self._execution_owner.drain()

        if self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(close_all())
        if self._execution_owner is not None:
            # Infrastructure owns the hard shutdown deadline. Do not close the DB
            # runner while an accepted execution still needs commit or cleanup.
            await asyncio.shield(self._shutdown_task)
        else:
            await wait_for_cleanup(self._shutdown_task)

    async def _opening_stream(self, job: GenerationJob) -> AsyncIterator[str | GeneratedTurnText]:
        # 여기까지 온 turn 0은 저작된 첫 마디가 없는 챕터다 — 저작본은 run 생성 때 pin되어
        # `start_opening_attempt`가 준비된 턴으로 바로 합성하므로 이 경로에 들어오지 않는다.
        async with aclosing(self._text.stream_opening(job)) as stream:
            async for event in stream:
                yield event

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

    async def _speak_committed(self, job: GenerationJob, segments: tuple[TextSegment, ...]) -> None:
        try:
            persisted = await self._calls.run(self._repository.load_run, job.run_id)
            emotion_context = _emotion_context(persisted, job)
            channel = VoiceChannel(
                client_id=job.tts_client_id,
                character_uid=persisted.character_uid,
                user_id=persisted.user_id,
                voice_id=persisted.voice_id,
            )
            await asyncio.to_thread(
                speak_committed_segments,
                self._tts,
                channel=channel,
                run_id=job.run_id,
                turn_ref=str(job.turn_no),
                segments=segments,
                mode=self._tts_dispatch_mode,
                emotion_context=emotion_context,
            )
        except Exception:
            LOGGER.exception("inline voice dispatch failed for %s", job.run_id)

    def start_streaming_voice(
        self, job: GenerationJob, *, opened_at: float
    ) -> StreamingVoiceDispatch | None:
        """일반 턴의 문장 단위 음성 스트리밍을 연다. 꺼져 있거나 보낼 회선이 없으면 None.

        None이면 기존처럼 확정 뒤 dispatch_voice가 한 번에 보낸다.
        """

        if not self._stream_voice or self._tts is None or self._text_only_beta:
            return None
        if job.tts_client_id is None:
            return None
        if time.monotonic() - opened_at > self._voice_live_channel_ttl:
            return None
        client_id = job.tts_client_id
        loaded: dict[str, object] = {}

        async def load_channel() -> VoiceChannel:
            persisted = await self._calls.run(self._repository.load_run, job.run_id)
            loaded["run"] = persisted
            return VoiceChannel(
                client_id=client_id,
                character_uid=persisted.character_uid,
                user_id=persisted.user_id,
                voice_id=persisted.voice_id,
            )

        def is_safe(text: str) -> bool:
            return self._safety.evaluate_output(text).action is not SafetyAction.BLOCK

        voice = StreamingVoiceDispatch(
            self._tts,
            load_channel=load_channel,
            run_id=job.run_id,
            turn_ref=str(job.turn_no),
            is_safe=is_safe,
            # 채널을 찾으며 읽은 run 을 그대로 쓴다 — DB 를 한 번 더 읽지 않는다.
            load_emotion_context=lambda: _resolved(_emotion_context(loaded.get("run"), job)),
        )
        self._speech_tasks.add(voice.task)
        voice.task.add_done_callback(self._speech_tasks.discard)
        return voice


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
        observation: tuple[ObservationItem, ...] = (),
    ) -> None:
        self._service = service
        self.job = job
        # 이번 턴 프롬프트에만 쓰는 카메라 관찰. 이 객체 밖으로 저장·기록하지 않는다.
        # 수락 영수증 복구(_recover_admission_receipt)는 관찰 없이 생성한다.
        self._observation = observation
        self._lease = lease
        self._accepted = accepted
        self._terminal = terminal
        self.disposition = disposition
        self._committed = terminal is not None and terminal.event_type == "output_ready"
        if self._committed:
            notifier = getattr(service, "notify_reply_committed", None)
            if notifier is not None:
                notifier(job.run_id, terminal.turn_no)
        self._opened_at = time.monotonic()
        self._iterator = None
        self._pending = None
        self._commit_task = None
        self._provider_close_task = None
        self._cleanup_task = None
        self._cleanup_deadline = None
        self._provider_uncertain = False
        self._closing = False
        self._execution = None
        self._subscription = None
        self._resources_released = asyncio.Event()
        self._cleanup_failure_code = (
            "GENERATION_EXECUTION_FAILED" if getattr(service, "_execution_owner", None) is not None
            else "CLIENT_DISCONNECTED"
        )

    def _emit(self, event: str, **fields) -> None:
        fields.setdefault("runId", self.job.run_id)
        fields.setdefault("jobId", self.job.job_id)
        fields.setdefault("attempt", self.job.attempts)
        emit_operational_event(LOGGER, event, **fields)

    @property
    def process_owned(self) -> bool:
        return self._execution is not None

    async def _renew_owned(self):
        if self._committed:
            return
        try:
            await self._retry_capacity(
                self._service._repository.renew_generation_lease,
                self.job.job_id,
                claim_attempt=self.job.attempts,
                lease_seconds=self._service._lease_seconds,
                capacity_wait_seconds=min(1.0, self._service._lease_seconds / 3),
                role="renewal",
            )
        except StaleGenerationClaim:
            # A commit may finish after the initial _committed check but before
            # the renewal reaches storage. That terminal is a successful lease
            # handoff, not a failed generation.
            terminal = await self._service._calls.run(
                self._service._repository.generation_terminal_event,
                self.job.job_id,
                claim_attempt=self.job.attempts,
            )
            if terminal is not None and terminal.event_type == "output_ready":
                self._committed = True
                return
            raise
        except Exception:
            if self.process_owned:
                self._cleanup_failure_code = "GENERATION_LEASE_RENEWAL_FAILED"
                self._emit("generation.lease_renewal_failed", executionMode="process_owned")
            raise

    async def _finish_owned(self):
        self._closing = True
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup())
        await asyncio.shield(self._cleanup_task)
        # An unconfirmed provider close intentionally keeps both the permit and
        # process owner counted. A returned cleanup attempt is not a release.
        await self._resources_released.wait()

    async def events(self) -> AsyncIterator[InlineEvent]:
        if self._subscription is not None:
            async with aclosing(self._subscription.events()) as events:
                async for event in events:
                    yield event
            return
        # This finally begins before accepted, including clients that never request
        # the next event after receiving their durable attempt identity.
        async with aclosing(self._events()) as events:
            try:
                async for event in events:
                    if self._closing:
                        return
                    yield event
            finally:
                await self.aclose()

    async def aclose(self) -> None:
        if self._subscription is not None:
            self._subscription.detach("observer_closed")
            return
        self._closing = True
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup())
            self._cleanup_deadline = asyncio.get_running_loop().time() + 5.0
        completed = await wait_for_cleanup(
            self._cleanup_task,
            timeout_seconds=max(0.0, self._cleanup_deadline - asyncio.get_running_loop().time()),
        )
        if not completed:
            self._emit("generation.cleanup_incomplete", executionMode="inline")

    async def _next_provider(self, iterator):
        with generation_context(
            run_id=self.job.run_id, job_id=self.job.job_id, attempt=self.job.attempts
        ):
            return await anext(iterator)

    async def _close_provider(self):
        async def close():
            pending = self._pending
            if pending is not None:
                if not pending.done():
                    pending.cancel()
                try:
                    await pending
                except asyncio.CancelledError as exc:
                    if getattr(exc, "provider_cleanup_incomplete", False):
                        self._provider_uncertain = True
                except Exception as exc:
                    if getattr(exc, "provider_cleanup_incomplete", False):
                        self._provider_uncertain = True
            if self._iterator is not None:
                closer = getattr(self._iterator, "aclose", None)
                if callable(closer):
                    await closer()
            if self._provider_uncertain:
                raise RuntimeError("provider cleanup did not confirm SDK close")
            self._emit("generation.provider_closed", executionMode="inline")

        if self._provider_close_task is None:
            self._provider_close_task = asyncio.create_task(close())
        await asyncio.shield(self._provider_close_task)

    async def _cleanup(self):
        if self._lease is None:
            return
        try:
            await self._close_provider()
        except BaseException:
            # An SDK close error is not proof the remote call stopped. Preserve
            # both provider permit and session owner; never make it retryable.
            self._emit("generation.cleanup_incomplete", executionMode="inline")
            return
        # A cancelled request can lose the Python return value of a commit.
        # Keep the task/future alive and read the authoritative fenced terminal.
        if self._commit_task is not None:
            try:
                await self._commit_task
            except Exception:
                pass
        while True:
            try:
                await self._fail(self._cleanup_failure_code, retryable=True)
                break
            except StaleGenerationClaim:
                break
            except Exception:
                # One owner per counted slot retries transient DB cleanup. No
                # request cancellation, pool error, or timeout returns capacity
                # before the database outcome is known.
                self._emit("generation.cleanup_incomplete", executionMode="inline")
                await asyncio.sleep(1.0)
        await self._lease.release()
        self._resources_released.set()
        sessions = getattr(self._service, "_sessions", None)
        if sessions is not None:
            sessions.discard(self)
            self._service._live_runs.discard(self.job.run_id)

    async def _retry_capacity(self, operation, *args, capacity_wait_seconds, **kwargs):
        # Only a pre-submission admission rejection is retryable here. A raised
        # repository/write exception may have committed and must never be replayed.
        deadline = asyncio.get_running_loop().time() + capacity_wait_seconds
        delay = 0.01
        role = kwargs.pop("role", "generation")
        while True:
            try:
                calls = self._service._calls
                if getattr(calls, "_slots", None) is None:
                    return await calls.run(operation, *args, **kwargs)
                return await calls.run(operation, *args, role=role, **kwargs)
            except BoundedCallCapacityExceeded:
                remaining = deadline - asyncio.get_running_loop().time()
                if not self.process_owned or remaining <= 0:
                    raise
                await asyncio.sleep(min(delay, remaining))
                if asyncio.get_running_loop().time() >= deadline:
                    raise
                delay = min(0.05, delay * 2)

    async def _commit(self, operation, *args, **kwargs):
        async def persist():
            try:
                committed = await self._retry_capacity(
                    operation, *args,
                    capacity_wait_seconds=self._service._terminal_commit_wait, **kwargs,
                )
                self._service.notify_reply_committed(
                    self.job.run_id, committed.output_ready.turn_no
                )
                return committed
            except BoundedCallCapacityExceeded:
                if self.process_owned:
                    self._cleanup_failure_code = "GENERATION_STORAGE_CAPACITY_EXCEEDED"
                raise
        # Exactly one retained commit task per already-counted execution. Queue
        # rejection adds no executor work, worker thread, or uncounted owner.
        self._commit_task = asyncio.create_task(persist())
        return await asyncio.shield(self._commit_task)

    async def _events(self) -> AsyncIterator[InlineEvent]:
        if self._accepted is not None:
            yield InlineEvent("accepted", durable=self._accepted)
        if self._terminal is not None:
            if self.job.turn_no == 0:
                if self._terminal.event_type == "output_ready":
                    source = self._terminal.payload.get("source")
                    if source in {item.value for item in OpeningSource}:
                        self._emit(
                            "session_opening.completed",
                            source=source,
                            executionMode="inline",
                            latencyMs=0,
                        )
                    # 준비된 첫 마디를 이 회선에 읽어 준다 — 저작 첫 마디의 첫 커밋과, 준비된
                    # 첫 마디를 새 회선(다음 통화)이 다시 연 경우. 발행본이 있으면 voice-svc 가
                    # 합성 대신 그것을 흘린다. 같은 회선의 재요청(READY_REPLAY)은 보내지 않는다 —
                    # 재시도로 두 번 나면 안 된다.
                    if self.disposition is GenerationAttemptDisposition.READY_SPEAK:
                        try:
                            self._service.dispatch_voice(
                                self.job,
                                self.job.committed_segments,
                                opened_at=self._opened_at,
                            )
                        except Exception:
                            LOGGER.exception(
                                "inline voice dispatch reservation failed for %s", self.job.run_id
                            )
                elif self._terminal.event_type == "failed":
                    self._emit(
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
        # 문장이 닫히는 대로 음성으로 보낸다(설정이 켜졌을 때).
        # 텍스트 흐름은 이것을 기다리지 않는다.
        try:
            voice = self._service.start_streaming_voice(self.job, opened_at=self._opened_at)
        except Exception:
            LOGGER.exception("streamed voice start failed for %s", self.job.run_id)
            voice = None
        stream = (
            self._service._text.stream(self.job, observation=self._observation)
            if self._observation
            else self._service._text.stream(self.job)
        )
        iterator = self._iterator = stream.__aiter__()
        provider_started = time.monotonic()
        provider_span = admission_phases.begin("provider_run")
        provider_outcome = "ok"
        self._pending = None
        try:
            async with asyncio.timeout(self._service._provider_timeout) as provider_deadline:
                while True:
                    if self._pending is None:
                        self._pending = asyncio.create_task(self._next_provider(iterator))
                    done, _ = await asyncio.wait({self._pending}, timeout=self._service._heartbeat)
                    if not done:
                        try:
                            if not self.process_owned:
                                await self._renew_owned()
                        except Exception:
                            self._emit(
                                "generation.lease_renewal_failed",
                                executionMode="inline",
                                attempt=self.job.attempts,
                            )
                            raise
                        yield InlineEvent(None, comment="keepalive")
                        continue
                    try:
                        item = self._pending.result()
                    except StopAsyncIteration:
                        # 텍스트 파이프라인이 결과 없이 끝났다 — terminal 없이 스트림이 닫히므로
                        # 여기서 남기지 않으면 "접수 뒤 조용히 끝남"으로만 보인다.
                        LOGGER.warning(
                            "inline text stream ended without a result for %s (job=%s attempt=%s)",
                            self.job.run_id,
                            self.job.job_id,
                            self.job.attempts,
                        )
                        break
                    except BaseException as exc:
                        self._provider_uncertain |= getattr(
                            exc, "provider_cleanup_incomplete", False
                        )
                        raise
                    finally:
                        self._pending = None
                    if isinstance(item, str):
                        if voice is not None:
                            try:
                                voice.feed(item)
                            except Exception:
                                LOGGER.exception(
                                    "streamed voice feed failed for %s", self.job.run_id
                                )
                                voice.abort()
                                voice = None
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
                    self._emit("provider.completed", **provider_fields)
                    try:
                        safe = self._service._safety.evaluate_output(item.dialogue)
                    except Exception:
                        safe = None
                    if safe is None or safe.action is SafetyAction.BLOCK:
                        persisted = await self._service._calls.run(
                            self._service._repository.load_run, self.job.run_id
                        )
                        dialogue = safe_boundary_response(persisted.locale)
                        item = replace(
                            item,
                            dialogue=dialogue,
                            segments=character_text_segments(dialogue),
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
                    if item.execution_state is not None:
                        from relationship_quest_chat.domain.run_execution import (
                            append_dialogue_delta,
                        )

                        delta = append_dialogue_delta(
                            item.execution_state,
                            user_message=self.job.user_text,
                            character_dialogue=item.dialogue,
                        )
                        operation = self._service._repository.commit_generation_delta
                        commit_kwargs = dict(
                            attempt=self.job.attempts,
                            expected_version=item.state_version,
                            dialogue_delta=delta,
                            segments=item.segments,
                            store_sentence_events=False,
                        )
                    else:
                        after = self._service._runtime.commit_dialogue(
                            item.snapshot,
                            user_message=self.job.user_text,
                            character_dialogue=item.dialogue,
                        )
                        operation = self._service._repository.commit_generation_text
                        commit_kwargs = dict(
                            before=item.persist_before,
                            after=after,
                            expected_state_version=item.state_version,
                            claim_attempt=self.job.attempts,
                            segments=item.segments,
                            store_sentence_events=False,
                        )
                    await self._close_provider()
                    if self.process_owned:
                        provider_deadline.reschedule(None)
                    commit_started = time.monotonic()
                    committed = await self._commit(operation, self.job.job_id, **commit_kwargs)
                    self._emit(
                        "generation.commit",
                        executionMode="inline",
                        latencyMs=max(0, round((time.monotonic() - commit_started) * 1000)),
                    )
                    self._committed = True
                    try:
                        if voice is not None:
                            voice.finish(committed.job.committed_segments)
                        else:
                            self._service.dispatch_voice(
                                self.job,
                                committed.job.committed_segments,
                                opened_at=self._opened_at,
                            )
                    except Exception:
                        LOGGER.exception(
                            "inline voice dispatch reservation failed for %s", self.job.run_id
                        )
                    self._emit(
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
        except (asyncio.CancelledError, GeneratorExit) as exc:
            provider_outcome = "cancelled"
            self._provider_uncertain |= getattr(exc, "provider_cleanup_incomplete", False)
            self._emit(
                "generation.execution_cancelled"
                if self.process_owned
                else "generation.disconnect_cancelled",
                executionMode="process_owned" if self.process_owned else "inline",
                attempt=self.job.attempts,
            )
            raise
        except BoundedCallCapacityExceeded:
            provider_outcome = "rejected"
            if not self.process_owned:
                raise
            self._cleanup_failure_code = "GENERATION_STORAGE_CAPACITY_EXCEEDED"
            event = await self._fail(self._cleanup_failure_code, retryable=True)
            yield InlineEvent(event.event_type, durable=event)
        except (AuthorClientError, TimeoutError, ValueError) as exc:
            provider_outcome = "timeout" if isinstance(exc, TimeoutError) else "error"
            fields: dict[str, object] = {
                "role": "generation",
                "failureKind": provider_failure_kind(exc),
                "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
            }
            if is_operational_token(getattr(exc, "provider", None)):
                fields["provider"] = exc.provider
            if is_operational_token(getattr(exc, "endpoint", None)):
                fields["endpoint"] = exc.endpoint
            self._emit("provider.failed", **fields)
            code, retryable = _provider_failure(exc)
            event = await self._fail(code, retryable=retryable)
            self._emit(
                "generation.failed",
                role="generation",
                executionMode="inline",
                attempt=self.job.attempts,
                failureKind=provider_failure_kind(exc),
            )
            yield InlineEvent("failed", durable=event)
        except StaleGenerationClaim as exc:
            provider_outcome = "rejected"
            event = await self._service._calls.run(
                self._service._repository.generation_terminal_event,
                self.job.job_id,
                claim_attempt=self.job.attempts,
            )
            if event is not None:
                self._committed = event.event_type == "output_ready"
                self._emit(
                    "generation.commit_race",
                    executionMode="inline",
                    resolution=("output_ready" if self._committed else "failed"),
                )
                yield InlineEvent(event.event_type, durable=event)
            else:
                # terminal 이 없으면 스트림은 접수만 남기고 닫힌다. 사유를 남겨야 재현 로그로
                # "어느 claim 검사에서 밀렸는지"를 가를 수 있다.
                LOGGER.warning(
                    "inline generation claim went stale before a terminal for %s "
                    "(job=%s attempt=%s): %s",
                    self.job.run_id,
                    self.job.job_id,
                    self.job.attempts,
                    exc,
                )
        except (ApplicationError, ChapterRepositoryError) as exc:
            # 서비스 자체 전제가 깨졌다(콘텐츠 pin·run 상태·저장소 불변식). 다시 보내도 같으므로
            # retryable=false terminal 로 닫는다 — 그래야 호출자가 재시도·폴백 없이 바로 실패를
            # 받는다. 사유는 로그에만 남기고 프레임에는 코드만 싣는다.
            provider_outcome = "error"
            failure = classify_application_failure(exc)
            LOGGER.error(
                "inline generation rejected by a service precondition for %s "
                "(job=%s attempt=%s code=%s): %s",
                self.job.run_id,
                self.job.job_id,
                self.job.attempts,
                failure.code,
                exc,
            )
            event = await self._fail(failure.code, retryable=False)
            self._emit(
                "generation.failed",
                role="generation",
                executionMode="inline",
                attempt=self.job.attempts,
                failureKind=failure.failure_kind,
            )
            yield InlineEvent(event.event_type, durable=event)
        except Exception:
            # 그 밖의 예외는 그대로 올라가며 스트림을 끊는다. 서버 프레임워크의 기록에만 맡기지
            # 않고 run·job 과 함께 남긴다.
            LOGGER.exception(
                "inline generation aborted before a terminal for %s (job=%s attempt=%s)",
                self.job.run_id,
                self.job.job_id,
                self.job.attempts,
            )
            raise
        finally:
            if voice is not None:
                voice.abort()
            admission_phases.end(provider_span, outcome=provider_outcome)

    async def _opening_events(self) -> AsyncIterator[InlineEvent]:
        draft_id = f"draft_{uuid4().hex}"
        seq = 0
        draft: list[str] = []
        stream = self._service._opening_stream(self.job)
        iterator = self._iterator = stream.__aiter__()
        started = time.monotonic()
        self._pending = None
        try:
            async with asyncio.timeout(self._service._provider_timeout) as provider_deadline:
                while True:
                    if self._pending is None:
                        self._pending = asyncio.create_task(self._next_provider(iterator))
                    done, _ = await asyncio.wait({self._pending}, timeout=self._service._heartbeat)
                    if not done:
                        if not self.process_owned:
                            await self._renew_owned()
                        yield InlineEvent(None, comment="keepalive")
                        continue
                    try:
                        item = self._pending.result()
                    except StopAsyncIteration as exc:
                        raise RuntimeError(
                            "opening pipeline ended without a completed result"
                        ) from exc
                    except BaseException as exc:
                        self._provider_uncertain |= getattr(
                            exc, "provider_cleanup_incomplete", False
                        )
                        raise
                    finally:
                        self._pending = None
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

                    source = OpeningSource.GENERATED
                    self._emit_provider_completed(item, started)
                    try:
                        decision = self._service._safety.evaluate_output(item.dialogue)
                    except Exception:
                        self._emit(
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
                            self._emit(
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
                    committed = await self._commit_opening(
                        item, source, provider_deadline=provider_deadline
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
                    self._emit(
                        "session_opening.completed",
                        source=source.value,
                        executionMode="inline",
                        latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                    )
                    for event in committed.sentence_events:
                        yield InlineEvent(event.event_type, durable=event)
                    yield InlineEvent("output_ready", durable=committed.output_ready)
                    return
        except (asyncio.CancelledError, GeneratorExit) as exc:
            self._provider_uncertain |= getattr(exc, "provider_cleanup_incomplete", False)
            self._emit(
                "generation.execution_cancelled"
                if self.process_owned
                else "generation.disconnect_cancelled",
                executionMode="process_owned" if self.process_owned else "inline",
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
                self._committed = event.event_type == "output_ready"
                yield InlineEvent(event.event_type, durable=event)
        except Exception as exc:
            if isinstance(exc, BoundedCallCapacityExceeded) and self.process_owned:
                self._cleanup_failure_code = "GENERATION_STORAGE_CAPACITY_EXCEEDED"
                event = await self._fail(self._cleanup_failure_code, retryable=True)
                yield InlineEvent(event.event_type, durable=event)
                return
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
                        self._committed = event.event_type == "output_ready"
                        yield InlineEvent(event.event_type, durable=event)
                    return
                except Exception as commit_error:
                    exc = commit_error
                    failure = classify_generation_failure(
                        commit_error, stage=GenerationStage.OPENING
                    )
                else:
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
                    self._emit(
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
            self._committed = event.event_type == "output_ready"
            self._emit(
                "session_opening.failed",
                failureKind=failure.failure_kind,
                retryable=retryable,
                executionMode="inline",
                latencyMs=max(0, round((time.monotonic() - started) * 1000)),
            )
            yield InlineEvent(event.event_type, durable=event)

    async def _fixed_opening_item(self) -> GeneratedTurnText:
        persisted = await self._service._calls.run(
            self._service._repository.load_run, self.job.run_id
        )
        dialogue = chapter_opening_line(persisted.locale)
        return GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )

    async def _commit_opening(
        self, item: GeneratedTurnText, source: OpeningSource, *, provider_deadline=None
    ):
        await self._close_provider()
        if self.process_owned and provider_deadline is not None:
            provider_deadline.reschedule(None)
        after = self._service._runtime.pin_opening(item.snapshot, item.dialogue)
        return await self._commit(
            self._service._repository.commit_opening_text,
            self.job.job_id,
            before=item.persist_before,
            after=after,
            expected_state_version=item.state_version,
            claim_attempt=self.job.attempts,
            segments=item.segments,
            source=source,
            store_sentence_events=False,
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
        self._emit("provider.completed", **fields)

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
        self._emit("provider.failed", **fields)

    async def _fail(self, code: str, *, retryable: bool) -> TurnOutputEvent:
        await self._close_provider()
        terminal = await self._retry_capacity(
            self._service._repository.generation_terminal_event,
            self.job.job_id,
            claim_attempt=self.job.attempts,
            capacity_wait_seconds=(
                self._service._terminal_commit_wait if self.process_owned else 0
            ),
        )
        if terminal is not None:
            self._committed = terminal.event_type == "output_ready"
            self._emit(
                "generation.commit_race",
                executionMode="inline",
                resolution=("output_ready" if self._committed else "failed"),
            )
            return terminal
        failed = await self._retry_capacity(
            self._service._repository.fail_generation,
            self.job.job_id,
            error_code=code,
            retryable=retryable,
            message="",
            claim_attempt=self.job.attempts,
            capacity_wait_seconds=(
                self._service._terminal_commit_wait if self.process_owned else 0
            ),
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
            self._emit(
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


async def _resolved(value):
    return value


def _emotion_context(persisted, job: GenerationJob) -> EmotionContext | None:
    """run 이 pin 한 콘텐츠로 이번 턴의 감정 맥락을 만든다. 렌더 규칙은 voice_dispatch 가 정한다."""
    return emotion_context_for_content(
        getattr(persisted, "content", None), user_text=job.user_text or "", run_id=job.run_id
    )
