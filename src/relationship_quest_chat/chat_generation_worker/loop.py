"""Durably drain character-turn generation jobs outside HTTP and DB transactions."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping

from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GenerationEventType,
    GenerationJob,
    TextSegment,
    TurnOutput,
    segment_dialogue,
)
from relationship_quest_chat.ports.split_run_repository import (
    SplitRepositoryError,
    SplitRunRepository,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import MediaClient, TextGenerator, TtsClient

LOGGER = logging.getLogger("relationship_quest_chat.chat_generation_worker")

DEFAULT_PRESET_ID = "preset/cafe"


class GenerationWorker:
    """Claims generation jobs and persists one terminal event for each claim.

    The repository owns each short transaction. Provider calls happen only between
    claim and completion/failure operations, while the claim lease protects work.
    One process runs at most ``max_in_flight`` jobs as asyncio Tasks.
    """

    def __init__(
        self,
        repository: SplitRunRepository,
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
    ) -> None:
        if max_in_flight < 1:
            raise ValueError("max_in_flight must be positive")
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._repository = repository
        self._text = text
        self._tts = tts
        self._media = media
        self._max_in_flight = max_in_flight
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._poll_seconds = poll_seconds
        self._sleep = sleep
        self._runtime = SplitChapterRuntime()
        self._in_flight: set[asyncio.Task[None]] = set()

    def run_once(self) -> int:
        """Recover expired work, claim free slots, and await those Tasks."""
        return asyncio.run(self._drain_claimed())

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Claim up to free slots, overlap in-flight Tasks, and drain on stop."""
        while not stop.is_set():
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
        return len(jobs)

    async def _process(self, job: GenerationJob) -> None:
        heartbeat = _GenerationLeaseHeartbeat(
            self._repository,
            job_id=job.job_id,
            claim_attempt=job.attempts,
            lease_seconds=self._lease_seconds,
        )
        heartbeat.start()
        segments: list[TextSegment] = []
        tts_tasks: dict[int, asyncio.Task[str | None]] = {}
        repo_lock = asyncio.Lock()
        try:
            try:
                job = await self._generate_and_commit(job, segments, tts_tasks, repo_lock)
            except SplitRepositoryError:
                LOGGER.warning("stale generation claim ignored for %s", job.job_id, exc_info=True)
                return
            except Exception:
                LOGGER.exception("text generation failed for %s", job.job_id)
                try:
                    await self._repo(
                        repo_lock,
                        self._repository.fail_generation,
                        job.job_id,
                        error_code="TEXT_GENERATION_FAILED",
                        retryable=False,
                        message="Character response generation failed. Please try again.",
                        claim_attempt=job.attempts,
                    )
                except SplitRepositoryError:
                    LOGGER.warning(
                        "stale generation failure ignored for %s", job.job_id, exc_info=True
                    )
                return

            try:
                await self._finish_presentation(job, segments, tts_tasks, repo_lock)
            except SplitRepositoryError:
                LOGGER.warning(
                    "stale generation completion ignored for %s", job.job_id, exc_info=True
                )
        finally:
            for task in tts_tasks.values():
                if not task.done():
                    task.cancel()
            if tts_tasks:
                await asyncio.gather(*tts_tasks.values(), return_exceptions=True)
            heartbeat.stop()

    async def _generate_and_commit(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: asyncio.Lock,
    ) -> GenerationJob:
        if job.committed_turn_no is None:
            loop = asyncio.get_running_loop()
            pending_accepts: list[asyncio.Task[None]] = []

            def on_sentence(segment: TextSegment) -> None:
                async def schedule() -> None:
                    pending_accepts.append(
                        asyncio.create_task(
                            self._accept_sentence(job, segment, segments, tts_tasks, repo_lock)
                        )
                    )

                # Wait only for the loop to own the Task. Awaiting emit/TTS here
                # would pin the generate thread plus an executor thread (2K).
                asyncio.run_coroutine_threadsafe(schedule(), loop).result(
                    timeout=self._lease_seconds
                )

            produced = await asyncio.to_thread(
                self._retry,
                job,
                lambda: self._text.generate(job, on_sentence=on_sentence),
            )
            if pending_accepts:
                await asyncio.gather(*pending_accepts)
            if not segments:
                for segment in self._normalize_segments(produced):
                    await self._accept_sentence(job, segment, segments, tts_tasks, repo_lock)
            if not segments or any(not segment.text.strip() for segment in segments):
                raise ValueError("text generator returned no usable dialogue segments")
            persisted = await self._repo(repo_lock, self._repository.load_run, job.run_id)
            after = self._runtime.commit_dialogue(
                persisted.snapshot,
                user_message=job.user_text,
                character_dialogue=" ".join(segment.text for segment in segments),
            )
            return await self._repo(
                repo_lock,
                self._repository.project_generation_text,
                job.job_id,
                before=persisted.snapshot,
                after=after,
                expected_state_version=persisted.state_version,
                claim_attempt=job.attempts,
                segments=tuple(segments),
            )

        for segment in self._normalize_segments(job.committed_segments):
            await self._accept_sentence(job, segment, segments, tts_tasks, repo_lock)
        return job

    async def _finish_presentation(
        self,
        job: GenerationJob,
        segments: list[TextSegment],
        tts_tasks: dict[int, asyncio.Task[str | None]],
        repo_lock: asyncio.Lock,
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
                self._render_or_fallback, job, preset_ref, character_text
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
        repo_lock: asyncio.Lock,
    ) -> None:
        text = segment.text.strip()
        if not text:
            return
        accepted = TextSegment(segment.segment_id, text)
        if any(existing.segment_id == accepted.segment_id for existing in segments):
            return
        seq = len(segments)
        segments.append(accepted)
        await self._repo(
            repo_lock,
            self._emit_once,
            job,
            GenerationEventType.SENTENCE,
            {"seq": seq, "segmentId": accepted.segment_id, "text": accepted.text},
        )
        tts_tasks[seq] = asyncio.create_task(
            asyncio.to_thread(self._synthesize_or_fallback, job, accepted)
        )

    async def _repo(self, repo_lock: asyncio.Lock, operation: Callable, *args, **kwargs):
        """One in-flight repository call per job Task so the K+2 pool formula holds."""
        async with repo_lock:
            return await asyncio.to_thread(operation, *args, **kwargs)

    def _synthesize_or_fallback(self, job: GenerationJob, segment: TextSegment) -> str | None:
        try:
            return self._retry(
                job, lambda: self._tts.synthesize(segment.segment_id, segment.text).audio_ref
            )
        except Exception:
            LOGGER.exception("TTS failed for segment %s; using text fallback", segment.segment_id)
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
    ) -> str | None:
        try:
            return self._retry(
                job,
                lambda: (
                    self._media.render_turn(
                        job.run_id,
                        job.turn_no,
                        preset_id,
                        character_text,
                    ).video_ref
                ),
            )
        except Exception:
            LOGGER.exception("media render failed for %s; using static preset", job.job_id)
            return None

    def _retry(self, job: GenerationJob, operation: Callable[[], object]):
        for attempt in range(self._max_attempts):
            try:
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


class _GenerationLeaseHeartbeat:
    """Extends a claim while a provider call is blocking in a worker thread."""

    def __init__(
        self,
        repository: SplitRunRepository,
        *,
        job_id: str,
        claim_attempt: int,
        lease_seconds: float,
    ) -> None:
        self._repository = repository
        self._job_id = job_id
        self._claim_attempt = claim_attempt
        self._lease_seconds = lease_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def _run(self) -> None:
        interval = max(0.01, min(10.0, self._lease_seconds / 3))
        while not self._stop.wait(interval):
            try:
                self._repository.renew_generation_lease(
                    self._job_id,
                    claim_attempt=self._claim_attempt,
                    lease_seconds=self._lease_seconds,
                )
            except StaleGenerationClaim:
                LOGGER.warning(
                    "generation lease heartbeat lost for %s", self._job_id, exc_info=True
                )
                return
            except Exception:
                # Transient database/network failures must not silently kill the
                # daemon thread; the next interval gets another renewal attempt.
                LOGGER.warning(
                    "generation lease heartbeat renewal failed for %s",
                    self._job_id,
                    exc_info=True,
                )
