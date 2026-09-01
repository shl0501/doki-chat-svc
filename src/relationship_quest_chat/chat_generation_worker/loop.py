"""Durably drain character-turn generation jobs outside HTTP and DB transactions."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.application.generation_failure import (
    GenerationFailureAction,
    GenerationStage,
    classify_generation_failure,
)
from relationship_quest_chat.application.run_support import (
    CHAPTER_OPENING_LINE,
    chapter_session_history,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    POLICY_REVISION,
    SAFE_BOUNDARY_RESPONSE,
    SafetyAction,
    SafetyPolicy,
)
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.chat_generation_worker.draft_stream import DraftDeltaEmitter
from relationship_quest_chat.domain.draft_stream import DraftResetReason
from relationship_quest_chat.domain.turn_output import (
    GenerationEventType,
    GenerationJob,
    GenerationStatus,
    OpeningSource,
    TextSegment,
    TtsDispatchMode,
    TurnOutput,
    character_text_segments,
    segment_dialogue,
)
from relationship_quest_chat.operations.events import (
    emit_operational_event,
    is_operational_token,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import ProviderTextTelemetry
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ChapterRunRepository,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.draft_events import DraftEventPublisher
from relationship_quest_chat.ports.turn_output import (
    MediaClient,
    TextGenerator,
    TtsClient,
    TtsUtterance,
    VoiceChannel,
)

LOGGER = logging.getLogger("relationship_quest_chat.chat_generation_worker")

DEFAULT_PRESET_ID = "preset/cafe"
# Local correlation id for the one whole-line dispatch of utterance mode. Like every
# segment_id it never reaches tts-svc; run/turn/seq=0 travel inside the idempotency key.
UTTERANCE_SEGMENT_ID = "utterance"
HEARTBEAT_INTERVAL_SECONDS = 60.0


def _spoken(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True, slots=True)
class _GeneratedAttempt:
    segments: tuple[TextSegment, ...]
    dialogue: str | None = None
    snapshot: object | None = None
    persist_before: object | None = None
    state_version: int | None = None
    provider_telemetry: ProviderTextTelemetry | None = None
    draft_emitter: DraftDeltaEmitter | None = None
    draft_reconciliation_required: bool = False


class GenerationWorker:
    """Claims generation jobs and persists one terminal event for each claim.

    The repository owns each short transaction. Provider calls happen only between
    claim and completion/failure operations, while the claim lease protects work.
    One process runs at most ``max_in_flight`` jobs as asyncio Tasks.
    """

    def __init__(
        self,
        repository: ChapterRunRepository,
        *,
        text: TextGenerator,
        tts: TtsClient,
        media: MediaClient,
        max_in_flight: int = 32,
        lease_seconds: float = 120.0,
        max_attempts: int = 3,
        backoff_base_seconds: float = 0.0,
        poll_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
        text_only_beta: bool = False,
        safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
        draft_publisher: DraftEventPublisher | None = None,
        generated_session_opening_enabled: bool = False,
    ) -> None:
        if max_in_flight < 1:
            raise ValueError("max_in_flight must be positive")
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._repository = repository
        self._text = text
        self._tts = tts
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)
        self._text_only_beta = text_only_beta
        self._safety_policy = safety_policy
        self._draft_publisher = draft_publisher
        self._generated_session_opening_enabled = generated_session_opening_enabled
        self._media = media
        self._max_in_flight = max_in_flight
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._poll_seconds = poll_seconds
        self._sleep = sleep
        self._runtime = ChapterRuntime()
        self._in_flight: set[asyncio.Task[None]] = set()
        self._last_heartbeat = 0.0

    def run_once(self) -> int:
        """Recover expired work, claim free slots, and await those Tasks."""
        return asyncio.run(self._drain_claimed())

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Claim up to free slots, overlap in-flight Tasks, and drain on stop."""
        emit_operational_event(LOGGER, "worker.started", role="generation", inFlight=0)
        self._emit_worker_heartbeat(force=True)
        try:
            while not stop.is_set():
                self._emit_worker_heartbeat()
                claimed = await self._claim_and_spawn()
                if self._in_flight:
                    _, pending = await asyncio.wait(
                        self._in_flight,
                        timeout=self._poll_seconds,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    self._in_flight = set(pending)
                    continue
                if claimed == 0:
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=self._poll_seconds)
                    except TimeoutError:
                        continue
            if self._in_flight:
                await asyncio.gather(*self._in_flight, return_exceptions=True)
                self._in_flight.clear()
        finally:
            emit_operational_event(
                LOGGER,
                "worker.stopped",
                role="generation",
                inFlight=len(self._in_flight),
            )

    async def _drain_claimed(self) -> int:
        already = set(self._in_flight)
        claimed = await self._claim_and_spawn()
        spawned = self._in_flight - already
        if spawned:
            await asyncio.gather(*spawned, return_exceptions=True)
            self._in_flight.difference_update(spawned)
        return claimed

    async def _claim_and_spawn(self) -> int:
        recovered = await asyncio.to_thread(self._repository.recover_expired_generation_leases)
        if recovered:
            LOGGER.warning("recovered %d expired generation lease(s)", recovered)
            emit_operational_event(
                LOGGER,
                "generation.lease_recovered",
                role="generation",
                count=recovered,
                executionMode="worker",
            )
        slots = self._max_in_flight - len(self._in_flight)
        if slots < 1:
            return 0
        jobs = await asyncio.to_thread(
            self._repository.claim_generation_jobs,
            batch=slots,
            lease_seconds=self._lease_seconds,
        )
        tasks = [asyncio.create_task(self._process(job)) for job in jobs]
        self._in_flight.update(tasks)
        if jobs:
            emit_operational_event(
                LOGGER,
                "generation.claimed",
                role="generation",
                count=len(jobs),
                inFlight=len(self._in_flight),
                executionMode="worker",
            )
        return len(jobs)

    async def _process(self, job: GenerationJob) -> None:
        started = time.monotonic()
        legacy_presentation = job.committed_turn_no is not None
        segments: list[TextSegment] = []
        tts_tasks: dict[int, asyncio.Task[str | None]] = {}
        repo_lock = threading.Lock()
        heartbeat = asyncio.create_task(self._lease_heartbeat(job, repo_lock))
        try:
            try:
                channel = await self._voice_channel(job, repo_lock) if legacy_presentation else None
                committed_job = await self._generate_and_commit(
                    job, segments, tts_tasks, repo_lock, channel=channel
                )
                if committed_job is None:
                    return
                job = committed_job
            except ChapterRepositoryError:
                LOGGER.warning(
                    "generation repository operation ignored: "
                    "role=generation failure_kind=stale_claim"
                )
                return
            except Exception as exc:
                LOGGER.error(
                    "generation operation failed: role=generation failure_kind=%s",
                    provider_failure_kind(exc),
                )
                try:
                    await self._repo(
                        repo_lock,
                        self._repository.fail_generation,
                        job.job_id,
                        error_code=(
                            "OPENING_INVARIANT_FAILED"
                            if job.turn_no == 0
                            else "TEXT_GENERATION_FAILED"
                        ),
                        retryable=False,
                        message="Character response generation failed. Please try again.",
                        claim_attempt=job.attempts,
                    )
                except ChapterRepositoryError:
                    LOGGER.warning(
                        "generation failure persistence ignored: "
                        "role=generation failure_kind=stale_claim"
                    )
                else:
                    emit_operational_event(
                        LOGGER,
                        "generation.failed",
                        role="generation",
                        executionMode="worker",
                        attempt=job.attempts,
                        failureKind=provider_failure_kind(exc),
                        latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                    )
                return

            if not legacy_presentation:
                emit_operational_event(
                    LOGGER,
                    "generation.completed",
                    role="generation",
                    executionMode="worker",
                    attempt=job.attempts,
                    latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                )
                return
            try:
                await self._finish_presentation(job, segments, tts_tasks, repo_lock)
            except ChapterRepositoryError:
                LOGGER.warning(
                    "generation completion persistence ignored: "
                    "role=generation failure_kind=stale_claim"
                )
            else:
                emit_operational_event(
                    LOGGER,
                    "generation.completed",
                    role="generation",
                    executionMode="worker",
                    attempt=job.attempts,
                    latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            await self._abandon_attempt([], segments, tts_tasks)

    async def _lease_heartbeat(self, job: GenerationJob, repo_lock: threading.Lock) -> None:
        interval = max(0.01, min(10.0, self._lease_seconds / 3))
        try:
            while True:
                await asyncio.sleep(interval)
                try:
                    await self._repo(
                        repo_lock,
                        self._repository.renew_generation_lease,
                        job.job_id,
                        claim_attempt=job.attempts,
                        lease_seconds=self._lease_seconds,
                    )
                    self._emit_worker_heartbeat()
                except StaleGenerationClaim:
                    LOGGER.warning(
                        "generation lease heartbeat stopped: "
                        "role=generation failure_kind=stale_claim"
                    )
                    return
                except Exception as exc:
                    emit_operational_event(
                        LOGGER,
                        "generation.lease_renewal_failed",
                        executionMode="worker",
                        attempt=job.attempts,
                    )
                    LOGGER.warning(
                        "generation lease heartbeat renewal failed: "
                        "role=generation failure_kind=%s",
                        provider_failure_kind(exc),
                    )
        except asyncio.CancelledError:
            raise

    def _emit_worker_heartbeat(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_heartbeat < HEARTBEAT_INTERVAL_SECONDS:
            return
        self._last_heartbeat = now
        emit_operational_event(
            LOGGER,
            "worker.heartbeat",
            role="generation",
            inFlight=len(self._in_flight),
        )

    async def _voice_channel(
        self, job: GenerationJob, repo_lock: threading.Lock
    ) -> VoiceChannel | None:
        """Who speaks to whom for this job, or None when the app opened no channel.

        The job row carries only the app's channel id; tts-svc chooses the voice from
        the run's character (+ user override), so the run identity is read once here
        and handed down the sentence chain rather than re-read per sentence.
        """
        if self._text_only_beta or job.tts_client_id is None:
            return None
        persisted = await self._repo(repo_lock, self._repository.load_run, job.run_id)
        return VoiceChannel(
            client_id=job.tts_client_id,
            character_uid=persisted.character_uid,
            user_id=persisted.user_id,
            voice_set=persisted.voice_set,
        )

    async def _generate_and_commit(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> GenerationJob | None:
        if job.turn_no == 0:
            return await self._generate_and_commit_opening(job, repo_lock)
        if job.committed_turn_no is None:
            produced = await self._generate_text(
                job, segments, tts_tasks, repo_lock, channel=channel
            )
            produced = await self._apply_output_safety(
                job,
                produced,
                segments,
                tts_tasks,
                repo_lock,
                channel=channel,
            )
            snapshot = produced.snapshot
            persist_before = produced.persist_before
            state_version = produced.state_version
            if snapshot is None or persist_before is None or state_version is None:
                persisted = await self._repo(repo_lock, self._repository.load_run, job.run_id)
                snapshot = persisted.snapshot
                persist_before = persisted.snapshot
                state_version = persisted.state_version
            after = self._runtime.commit_dialogue(
                snapshot,
                user_message=job.user_text,
                character_dialogue=produced.dialogue
                or " ".join(segment.text for segment in segments),
            )
            committed = await self._repo(
                repo_lock,
                self._repository.commit_generation_text,
                job.job_id,
                before=persist_before,
                after=after,
                expected_state_version=state_version,
                claim_attempt=job.attempts,
                segments=tuple(segments),
            )
            job = committed.job
            await self._abandon_attempt([], segments, tts_tasks)
            segments.extend(job.committed_segments)
            return job
        else:
            for segment in self._normalize_segments(job.committed_segments):
                await self._accept_sentence(
                    job, segment, segments, tts_tasks, repo_lock, channel=channel
                )
        if self._tts_dispatch_mode is TtsDispatchMode.UTTERANCE:
            # Both branches above end with the line committed (fresh commit or a
            # reclaimed committed job), so this is the earliest point at which every
            # word about to be voiced is already the run's truth.
            self._speak_utterance(job, segments, tts_tasks, repo_lock, channel=channel)
        if job.status is not GenerationStatus.READY:
            await self._emit_sentence_events(job, segments, repo_lock)
        return job

    async def _generate_and_commit_opening(
        self,
        job: GenerationJob,
        repo_lock: threading.Lock,
    ) -> GenerationJob | None:
        started = time.monotonic()
        try:
            if not self._generated_session_opening_enabled:
                return await self._commit_opening_dialogue(
                    job,
                    repo_lock,
                    dialogue=CHAPTER_OPENING_LINE,
                    source=OpeningSource.PINNED,
                    generated=None,
                    started=started,
                )
            return await self._generate_opening_attempts(job, repo_lock, started=started)
        except StaleGenerationClaim:
            raise
        except Exception as exc:
            failure = classify_generation_failure(exc, stage=GenerationStage.OPENING)
            await self._fail_opening(
                job,
                repo_lock,
                error_code="OPENING_INVARIANT_FAILED",
                retryable=False,
                failure_kind=failure.failure_kind,
                started=started,
            )
            return None

    async def _generate_opening_attempts(
        self,
        job: GenerationJob,
        repo_lock: threading.Lock,
        *,
        started: float,
    ) -> GenerationJob | None:
        for retry in range(self._max_attempts):
            draft: list[str] = []
            emitter = (
                DraftDeltaEmitter(job, self._draft_publisher)
                if self._draft_publisher is not None
                else None
            )
            attempt_started = time.monotonic()
            try:
                await self._repo(
                    repo_lock,
                    self._repository.renew_generation_lease,
                    job.job_id,
                    claim_attempt=job.attempts,
                    lease_seconds=self._lease_seconds,
                )
                provider_started = time.monotonic()
                kwargs: dict[str, object] = {"on_sentence": None}
                if emitter is not None:

                    def on_text_delta(
                        text: str,
                        *,
                        draft_for_attempt: list[str] = draft,
                        emitter_for_attempt: DraftDeltaEmitter = emitter,
                    ) -> None:
                        draft_for_attempt.append(text)
                        emitter_for_attempt.emit(text)

                    kwargs["on_text_delta"] = on_text_delta
                produced = await asyncio.to_thread(
                    self._text.generate_opening,
                    job,
                    **kwargs,
                )
                generated = self._unpack_generated(produced)
                dialogue = (generated.dialogue or "").strip()
                if not dialogue or not generated.segments:
                    raise ValueError("opening generator returned no usable dialogue")
                self._emit_provider_completed(generated, provider_started)
            except StaleGenerationClaim:
                raise
            except ContentReleaseInvalid:
                raise
            except Exception as exc:
                failure = classify_generation_failure(exc, stage=GenerationStage.OPENING)
                self._emit_provider_failed(exc, failure.failure_kind, attempt_started)
                if failure.action is GenerationFailureAction.FALLBACK:
                    if emitter is not None:
                        emitter.reset(DraftResetReason.OUTPUT_REJECTED)
                    return await self._commit_opening_dialogue(
                        job,
                        repo_lock,
                        dialogue=CHAPTER_OPENING_LINE,
                        source=OpeningSource.FALLBACK,
                        generated=None,
                        started=started,
                    )
                if failure.action is GenerationFailureAction.FATAL:
                    if emitter is not None:
                        emitter.reset(DraftResetReason.OUTPUT_REJECTED)
                    raise
                if emitter is not None:
                    emitter.reset(DraftResetReason.GENERATION_RETRY)
                if retry + 1 == self._max_attempts:
                    await self._fail_opening(
                        job,
                        repo_lock,
                        error_code=failure.code,
                        retryable=True,
                        failure_kind=failure.failure_kind,
                        started=started,
                    )
                    return None
                emit_operational_event(
                    LOGGER,
                    "generation.retry",
                    role="generation",
                    executionMode="worker",
                    attempt=job.attempts,
                    failureKind=failure.failure_kind,
                    latencyMs=max(0, round((time.monotonic() - attempt_started) * 1000)),
                )
                delay = self._backoff_base_seconds * (2**retry)
                if delay > 0:
                    await asyncio.to_thread(self._sleep, delay)
                continue

            source = OpeningSource.GENERATED
            try:
                decision = self._safety_policy.evaluate_output(dialogue)
            except Exception:
                emit_operational_event(
                    LOGGER,
                    "safety.decision",
                    direction="output",
                    action="BLOCK",
                    reasonCode="SAFETY_EVALUATION_FAILED",
                    policyRevision=POLICY_REVISION,
                )
                dialogue = CHAPTER_OPENING_LINE
                generated = None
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
                    dialogue = CHAPTER_OPENING_LINE
                    generated = None
                    source = OpeningSource.FALLBACK
            if emitter is not None and (
                source is OpeningSource.FALLBACK
                or generated is not None
                and generated.draft_reconciliation_required
                or draft
                and "".join(draft) != dialogue
            ):
                emitter.reset(DraftResetReason.OUTPUT_REJECTED)
            return await self._commit_opening_dialogue(
                job,
                repo_lock,
                dialogue=dialogue,
                source=source,
                generated=generated,
                started=started,
            )
        raise AssertionError("unreachable")

    async def _commit_opening_dialogue(
        self,
        job: GenerationJob,
        repo_lock: threading.Lock,
        *,
        dialogue: str,
        source: OpeningSource,
        generated: _GeneratedAttempt | None,
        started: float,
    ) -> GenerationJob:
        if generated is None:
            persisted = await self._repo(repo_lock, self._repository.load_run, job.run_id)
            before = persisted.snapshot
            snapshot = persisted.snapshot
            state_version = persisted.state_version
        else:
            before = generated.persist_before
            snapshot = generated.snapshot
            state_version = generated.state_version
            if before is None or snapshot is None or state_version is None:
                raise RuntimeError("opening generation omitted persistence context")
        segments = character_text_segments(dialogue)
        if not segments:
            raise RuntimeError("opening commit requires dialogue segments")
        after = self._runtime.pin_opening(snapshot, dialogue)
        committed = await self._repo(
            repo_lock,
            self._repository.commit_opening_text,
            job.job_id,
            before=before,
            after=after,
            expected_state_version=state_version,
            claim_attempt=job.attempts,
            segments=segments,
            source=source,
        )
        emit_operational_event(
            LOGGER,
            "session_opening.completed",
            source=source.value,
            executionMode="worker",
            latencyMs=max(0, round((time.monotonic() - started) * 1000)),
        )
        return committed.job

    async def _fail_opening(
        self,
        job: GenerationJob,
        repo_lock: threading.Lock,
        *,
        error_code: str,
        retryable: bool,
        failure_kind: str,
        started: float,
    ) -> None:
        terminal = await self._repo(
            repo_lock,
            self._repository.fail_generation,
            job.job_id,
            error_code=error_code,
            retryable=retryable,
            message="",
            claim_attempt=job.attempts,
        )
        if terminal.event_type == GenerationEventType.OUTPUT_READY.value:
            source = terminal.payload.get("source")
            if source in {item.value for item in OpeningSource}:
                emit_operational_event(
                    LOGGER,
                    "session_opening.completed",
                    source=source,
                    executionMode="worker",
                    latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                )
            return
        emit_operational_event(
            LOGGER,
            "session_opening.failed",
            failureKind=failure_kind,
            retryable=retryable,
            executionMode="worker",
            latencyMs=max(0, round((time.monotonic() - started) * 1000)),
        )

    def _emit_provider_completed(
        self, generated: _GeneratedAttempt, provider_started: float
    ) -> None:
        fields: dict[str, object] = {
            "role": "generation",
            "latencyMs": max(0, round((time.monotonic() - provider_started) * 1000)),
        }
        if generated.provider_telemetry is not None:
            telemetry = generated.provider_telemetry
            fields.update(
                provider=telemetry.provider,
                endpoint=telemetry.endpoint,
                latencyMs=telemetry.latency_ms,
                ttftMs=telemetry.ttft_ms,
                chunkCount=telemetry.chunk_count,
            )
        emit_operational_event(LOGGER, "provider.completed", **fields)

    def _emit_provider_failed(self, exc: BaseException, failure_kind: str, started: float) -> None:
        fields: dict[str, object] = {
            "role": "generation",
            "failureKind": failure_kind,
            "latencyMs": max(0, round((time.monotonic() - started) * 1000)),
        }
        provider = getattr(exc, "provider", None)
        endpoint = getattr(exc, "endpoint", None)
        if is_operational_token(provider):
            fields["provider"] = provider
        if is_operational_token(endpoint):
            fields["endpoint"] = endpoint
        emit_operational_event(LOGGER, "provider.failed", **fields)

    async def _apply_output_safety(
        self,
        job: GenerationJob,
        produced: _GeneratedAttempt,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> _GeneratedAttempt:
        dialogue = produced.dialogue or " ".join(segment.text for segment in segments)
        try:
            decision = self._safety_policy.evaluate_output(dialogue)
            blocked = decision.action is SafetyAction.BLOCK
        except Exception:
            LOGGER.warning(
                "generation output safety failed: "
                "role=generation failure_kind=safety_evaluation_failed"
            )
            blocked = True
            emit_operational_event(
                LOGGER,
                "safety.decision",
                direction="output",
                action="BLOCK",
                reasonCode="SAFETY_EVALUATION_FAILED",
                policyRevision=POLICY_REVISION,
            )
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
        if not blocked:
            return produced

        if produced.draft_emitter is not None:
            produced.draft_emitter.reset(DraftResetReason.OUTPUT_REJECTED)
        await self._abandon_attempt([], segments, tts_tasks)
        safe_segments = self._normalize_segments(
            (TextSegment("safety-boundary", SAFE_BOUNDARY_RESPONSE),)
        )
        for segment in safe_segments:
            await self._accept_sentence(
                job,
                segment,
                segments,
                tts_tasks,
                repo_lock,
                channel=channel,
            )
        return replace(
            produced,
            segments=safe_segments,
            dialogue=SAFE_BOUNDARY_RESPONSE,
        )

    async def _generate_text(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> _GeneratedAttempt:
        loop = asyncio.get_running_loop()
        first_draft_published = False
        draft_publish_failed = False
        for retry in range(self._max_attempts):
            attempt_started = time.monotonic()
            pending_accepts: list[asyncio.Task[None]] = []

            def on_publish_failure(_error: Exception) -> None:
                nonlocal draft_publish_failed
                if draft_publish_failed:
                    return
                draft_publish_failed = True
                emit_operational_event(
                    LOGGER,
                    "generation.draft.publish_failed",
                    role="generation",
                    runId=job.run_id,
                    jobId=job.job_id,
                    reasonCode="PUBLISH_FAILED",
                )

            emitter = (
                DraftDeltaEmitter(
                    job,
                    self._draft_publisher,
                    on_publish_failure=on_publish_failure,
                )
                if self._draft_publisher is not None
                else None
            )

            def on_sentence(
                segment: TextSegment, *, pending: list[asyncio.Task[None]] = pending_accepts
            ) -> None:
                async def schedule() -> None:
                    pending.append(
                        asyncio.create_task(
                            self._accept_sentence(
                                job, segment, segments, tts_tasks, repo_lock, channel=channel
                            )
                        )
                    )

                # Wait only for the loop to own the Task. Awaiting emit/TTS here
                # would pin the generate thread plus an executor thread (2K).
                asyncio.run_coroutine_threadsafe(schedule(), loop).result(
                    timeout=self._lease_seconds
                )

            try:
                await self._repo(
                    repo_lock,
                    self._repository.renew_generation_lease,
                    job.job_id,
                    claim_attempt=job.attempts,
                    lease_seconds=self._lease_seconds,
                )
                provider_started = time.monotonic()

                def on_text_delta(
                    text: str,
                    *,
                    emitter_for_attempt: DraftDeltaEmitter = emitter,
                    provider_started_for_attempt: float = provider_started,
                ) -> None:
                    nonlocal first_draft_published
                    was_published = emitter_for_attempt.has_published
                    emitter_for_attempt.emit(text)
                    if (
                        not first_draft_published
                        and not was_published
                        and emitter_for_attempt.has_published
                    ):
                        first_draft_published = True
                        try:
                            emit_operational_event(
                                LOGGER,
                                "generation.draft.first_published",
                                role="generation",
                                runId=job.run_id,
                                jobId=job.job_id,
                                latencyMs=min(
                                    86_400_000,
                                    max(
                                        0,
                                        round(
                                            (time.monotonic() - provider_started_for_attempt) * 1000
                                        ),
                                    ),
                                ),
                            )
                        except Exception:
                            # Observability must not turn a successfully published
                            # provider delta into a provider retry.
                            pass

                try:
                    if emitter is None:
                        produced = await asyncio.to_thread(
                            self._text.generate, job, on_sentence=on_sentence
                        )
                    else:
                        produced = await asyncio.to_thread(
                            self._text.generate,
                            job,
                            on_sentence=on_sentence,
                            on_text_delta=on_text_delta,
                        )
                except ContentReleaseInvalid:
                    raise
                except Exception as exc:
                    fields: dict[str, object] = {
                        "role": "generation",
                        "failureKind": provider_failure_kind(exc),
                        "latencyMs": max(
                            0,
                            round((time.monotonic() - provider_started) * 1000),
                        ),
                    }
                    provider = getattr(exc, "provider", None)
                    endpoint = getattr(exc, "endpoint", None)
                    if is_operational_token(provider):
                        fields["provider"] = provider
                    if is_operational_token(endpoint):
                        fields["endpoint"] = endpoint
                    emit_operational_event(
                        LOGGER,
                        "provider.failed",
                        **fields,
                    )
                    raise
                attempt = replace(self._unpack_generated(produced), draft_emitter=emitter)
                fields: dict[str, object] = {
                    "role": "generation",
                    "latencyMs": max(
                        0,
                        round((time.monotonic() - provider_started) * 1000),
                    ),
                }
                if attempt.provider_telemetry is not None:
                    telemetry = attempt.provider_telemetry
                    fields.update(
                        {
                            "provider": telemetry.provider,
                            "endpoint": telemetry.endpoint,
                            "latencyMs": telemetry.latency_ms,
                            "ttftMs": telemetry.ttft_ms,
                            "chunkCount": telemetry.chunk_count,
                        }
                    )
                emit_operational_event(
                    LOGGER,
                    "provider.completed",
                    **fields,
                )
                if pending_accepts:
                    await asyncio.gather(*pending_accepts)
                normalized = self._normalize_segments(attempt.segments)
                streamed = " ".join(segment.text for segment in segments)
                validated = attempt.dialogue or " ".join(segment.text for segment in normalized)
                if normalized and (not segments or _spoken(streamed) != _spoken(validated)):
                    if segments:
                        await self._abandon_attempt(pending_accepts, segments, tts_tasks)
                    for segment in normalized:
                        await self._accept_sentence(
                            job, segment, segments, tts_tasks, repo_lock, channel=channel
                        )
                if not segments or any(not segment.text.strip() for segment in segments):
                    raise ValueError("text generator returned no usable dialogue segments")
                if not attempt.dialogue:
                    spoken = " ".join(segment.text for segment in segments)
                    attempt = replace(attempt, dialogue=spoken)
                return attempt
            except ContentReleaseInvalid:
                await self._abandon_attempt(pending_accepts, segments, tts_tasks)
                raise
            except ChapterRepositoryError:
                await self._abandon_attempt(pending_accepts, segments, tts_tasks)
                raise
            except Exception as exc:
                if emitter is not None:
                    emitter.reset(DraftResetReason.GENERATION_RETRY)
                await self._abandon_attempt(pending_accepts, segments, tts_tasks)
                if retry + 1 == self._max_attempts:
                    raise
                emit_operational_event(
                    LOGGER,
                    "generation.retry",
                    role="generation",
                    executionMode="worker",
                    attempt=job.attempts,
                    failureKind=provider_failure_kind(exc),
                    latencyMs=max(0, round((time.monotonic() - attempt_started) * 1000)),
                )
                delay = self._backoff_base_seconds * (2**retry)
                if delay > 0:
                    await asyncio.to_thread(self._sleep, delay)
        raise AssertionError("unreachable")

    def _unpack_generated(self, produced: object) -> _GeneratedAttempt:
        if isinstance(produced, GeneratedTurnText):
            return _GeneratedAttempt(
                segments=produced.segments,
                dialogue=produced.dialogue,
                snapshot=produced.snapshot,
                persist_before=produced.persist_before,
                state_version=produced.state_version,
                provider_telemetry=produced.provider_telemetry,
                draft_reconciliation_required=produced.draft_reconciliation_required,
            )
        return _GeneratedAttempt(segments=tuple(produced))  # type: ignore[arg-type]

    async def _emit_sentence_events(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        repo_lock: threading.Lock,
    ) -> None:
        for seq, segment in enumerate(segments):
            await self._repo(
                repo_lock,
                self._emit_once,
                job,
                GenerationEventType.SENTENCE,
                {"seq": seq, "segmentId": segment.segment_id, "text": segment.text},
            )

    async def _abandon_attempt(
        self,
        pending_accepts: list[asyncio.Task[None]],
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
    ) -> None:
        for task in pending_accepts:
            if not task.done():
                task.cancel()
        if pending_accepts:
            await asyncio.gather(*pending_accepts, return_exceptions=True)
        pending_accepts.clear()
        for task in tts_tasks.values():
            if not task.done():
                task.cancel()
        if tts_tasks:
            await asyncio.gather(*tts_tasks.values(), return_exceptions=True)
        tts_tasks.clear()
        segments.clear()

    async def _finish_presentation(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
    ) -> None:
        character_text = " ".join(segment.text for segment in segments)
        preset_ref = job.preset_id or DEFAULT_PRESET_ID
        audio_refs: list[str | None] = [None] * len(segments)
        video_holder: list[str | None] = [None]

        async def take_tts(seq: int, task: asyncio.Task[str | None]) -> None:
            audio_refs[seq] = await task
            await self._repo(
                repo_lock,
                self._emit_once,
                job,
                GenerationEventType.AUDIO,
                {
                    "seq": seq,
                    "segmentId": segments[seq].segment_id,
                    "audioRef": audio_refs[seq],
                },
            )

        async def take_media() -> None:
            video_holder[0] = await asyncio.to_thread(
                self._render_or_fallback, job, preset_ref, character_text, repo_lock
            )
            video_ref = video_holder[0]
            await self._repo(
                repo_lock,
                self._emit_once,
                job,
                GenerationEventType.VIDEO,
                {
                    "videoRef": video_ref,
                    "presetRef": None if video_ref is not None else preset_ref,
                },
            )

        await asyncio.gather(
            *(take_tts(seq, task) for seq, task in tts_tasks.items()),
            take_media(),
        )
        video_ref = video_holder[0]
        output = TurnOutput.ready(
            run_id=job.run_id,
            turn_no=job.turn_no,
            segments=tuple(segments),
            audio_refs=tuple(audio_refs),
            preset_ref=None if video_ref is not None else preset_ref,
            video_ref=video_ref,
        )
        await self._repo(
            repo_lock,
            self._repository.complete_generation,
            job.job_id,
            output,
            correlation_id=job.client_message_id,
            claim_attempt=job.attempts,
        )

    async def _accept_sentence(
        self,
        job: GenerationJob,
        segment: TextSegment,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> None:
        text = segment.text.strip()
        if not text:
            return
        accepted = TextSegment(segment.segment_id, text)
        if any(existing.segment_id == accepted.segment_id for existing in segments):
            return
        seq = len(segments)
        segments.append(accepted)
        if self._tts_dispatch_mode is TtsDispatchMode.UTTERANCE:
            # Collect only; the whole line is spoken once after commit
            # (`_speak_utterance`). Nothing streamed is ever voiced.
            return
        previous = tts_tasks.get(seq - 1)
        tts_tasks[seq] = asyncio.create_task(
            self._speak_in_order(job, accepted, seq, previous, repo_lock, channel=channel)
        )

    def _speak_utterance(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> None:
        """Utterance mode: one tts-svc request for the whole committed line.

        The single dispatch Task is registered under every sentence's seq, so
        `_finish_presentation` still emits one `audio` event per sentence — all
        carrying the same acceptance (or all `null` on failure) — and
        `output_ready.audioRefs` keeps its per-sentence shape. The idempotency key
        is `(run, turn, seq=0, whole text)`, which differs from sentence mode's seq 0
        key by content and is stable across a worker reclaim of the same commit.
        """
        if not segments:
            return
        whole = TextSegment(UTTERANCE_SEGMENT_ID, "\n".join(segment.text for segment in segments))
        task = asyncio.create_task(self._speak_whole(job, whole, repo_lock, channel=channel))
        for seq in range(len(segments)):
            tts_tasks[seq] = task

    async def _speak_whole(
        self,
        job: GenerationJob,
        whole: TextSegment,
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> str | None:
        if channel is None:
            return None
        return await asyncio.to_thread(self._speak_or_fallback, job, whole, 0, repo_lock, channel)

    async def _speak_in_order(
        self,
        job: GenerationJob,
        segment: TextSegment,
        seq: int,
        previous: asyncio.Task[str | None] | None,
        repo_lock: threading.Lock,
        *,
        channel: VoiceChannel | None,
    ) -> str | None:
        """Voice-channel playback order is request arrival order, so seq n is
        sent only after seq n-1 settled (accepted or gave up). No channel → no call.

        This chain only orders sentences within one attempt. Across a repair/abandon
        boundary the guarantee does not hold: `_abandon_attempt` cancels a task parked
        in `to_thread`, but the underlying dispatch thread keeps running and can still
        reach tts-svc after the replacement attempt's own seq 0 is sent. Accepted along
        with the repair-prefix-plays defect (see spec's "수용한 결함" section); to be
        closed together with a tts-svc cancel API.
        """
        if channel is None:
            return None
        if previous is not None:
            await asyncio.wait({previous})
        return await asyncio.to_thread(
            self._speak_or_fallback, job, segment, seq, repo_lock, channel
        )

    async def _repo(self, repo_lock: threading.Lock, operation: Callable, *args, **kwargs):
        """One in-flight repository call per job so the K+2 pool formula holds."""
        return await asyncio.to_thread(self._locked_repo, repo_lock, operation, args, kwargs)

    def _locked_repo(
        self,
        repo_lock: threading.Lock,
        operation: Callable,
        args: tuple,
        kwargs: dict,
    ):
        with repo_lock:
            return operation(*args, **kwargs)

    def _speak_or_fallback(
        self,
        job: GenerationJob,
        segment: TextSegment,
        seq: int,
        repo_lock: threading.Lock,
        channel: VoiceChannel,
    ) -> str | None:
        """Dispatch one sentence to the voice channel. **One attempt, no retry.**

        A voice cue loses its value with delay — by the time a second attempt landed
        the app would already be showing the caption, so `audioRef: null` is a
        first-class outcome, not a degraded one. Retrying is also not free here: the
        per-job chain is serial (`_speak_in_order`), so a hung tts-svc would cost
        `sentences × attempts × RQC_TTS_TIMEOUT_SECONDS` for the turn and stall every
        later sentence behind it. `_retry` still guards the text and media calls,
        where a second attempt does buy something.

        The lease is renewed once, as `_retry` did, so a slow dispatch cannot let the
        claim expire underneath the job.
        """
        utterance = TtsUtterance.build(
            channel=channel,
            run_id=job.run_id,
            turn_ref=str(job.turn_no),
            seq=seq,
            segment_id=segment.segment_id,
            text=segment.text,
        )
        try:
            with repo_lock:
                self._repository.renew_generation_lease(
                    job.job_id,
                    claim_attempt=job.attempts,
                    lease_seconds=self._lease_seconds,
                )
            return self._tts.speak(utterance).audio_ref
        except Exception as exc:
            LOGGER.error(
                "generation auxiliary operation failed: role=tts failure_kind=%s",
                provider_failure_kind(exc),
            )
            return None

    def _normalize_segments(self, segments: tuple[TextSegment, ...]) -> tuple[TextSegment, ...]:
        if len(segments) != 1:
            return segments
        parts = segment_dialogue(segments[0].text)
        if len(parts) <= 1:
            return segments
        return tuple(
            TextSegment(f"{segments[0].segment_id}-{index}", part)
            for index, part in enumerate(parts)
        )

    def _emit_once(
        self,
        job: GenerationJob,
        event_type: GenerationEventType,
        payload: Mapping[str, object],
    ) -> None:
        already = {
            (event.event_type, event.payload.get("seq"), event.payload.get("segmentId"))
            for event in self._repository.generation_events_after(job.run_id, after_event_id=0)
            if event.job_id == job.job_id and event.event_type == event_type.value
        }
        marker = (event_type.value, payload.get("seq"), payload.get("segmentId"))
        if marker in already:
            return
        self._repository.append_generation_event(
            job.job_id,
            event_type.value,
            payload,
            claim_attempt=job.attempts,
        )

    def _render_or_fallback(
        self,
        job: GenerationJob,
        preset_id: str,
        character_text: str,
        repo_lock: threading.Lock,
    ) -> str | None:
        try:

            def _call() -> str:
                persisted = self._repository.load_run(job.run_id)
                history = chapter_session_history(persisted.snapshot, generated_text=character_text)
                return self._media.render_turn(
                    job.run_id,
                    job.turn_no,
                    preset_id,
                    character_text,
                    history=history,
                ).video_ref

            return self._retry(job, _call, repo_lock)
        except Exception as exc:
            LOGGER.error(
                "generation auxiliary operation failed: role=media failure_kind=%s",
                provider_failure_kind(exc),
            )
            return None

    def _retry(
        self, job: GenerationJob, operation: Callable[[], object], repo_lock: threading.Lock
    ):
        for attempt in range(self._max_attempts):
            try:
                with repo_lock:
                    self._repository.renew_generation_lease(
                        job.job_id,
                        claim_attempt=job.attempts,
                        lease_seconds=self._lease_seconds,
                    )
                return operation()
            except Exception:
                if attempt + 1 == self._max_attempts:
                    raise
                delay = self._backoff_base_seconds * (2**attempt)
                if delay > 0:
                    self._sleep(delay)
        raise AssertionError("unreachable")
