"""Durably drain character-turn generation jobs outside HTTP and DB transactions."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment, TurnOutput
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
    """

    def __init__(
        self,
        repository: SplitRunRepository,
        *,
        text: TextGenerator,
        tts: TtsClient,
        media: MediaClient,
        batch_size: int = 1,
        lease_seconds: float = 120.0,
        max_attempts: int = 3,
        backoff_base_seconds: float = 0.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        self._repository = repository
        self._text = text
        self._tts = tts
        self._media = media
        self._batch_size = batch_size
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._sleep = sleep
        self._runtime = SplitChapterRuntime()

    def run_once(self) -> int:
        """Recover expired work, claim available jobs, and process the claimed batch."""
        recovered = self._repository.recover_expired_generation_leases()
        if recovered:
            LOGGER.warning("recovered %d expired generation lease(s)", recovered)
        jobs = self._repository.claim_generation_jobs(
            batch=self._batch_size, lease_seconds=self._lease_seconds
        )
        for job in jobs:
            try:
                self._process(job)
            except SplitRepositoryError:
                # A recovered claim is fenced by the repository. It must not stop
                # the remaining batch or turn a successful provider result into a
                # second terminal event.
                LOGGER.warning("stale generation claim ignored for %s", job.job_id, exc_info=True)
        return len(jobs)

    def _process(self, job: GenerationJob) -> None:
        heartbeat = _GenerationLeaseHeartbeat(
            self._repository,
            job_id=job.job_id,
            claim_attempt=job.attempts,
            lease_seconds=self._lease_seconds,
        )
        heartbeat.start()
        try:
            if job.committed_turn_no is None:
                segments = self._retry(job, lambda: self._text.generate(job))
                if not segments or any(not segment.text.strip() for segment in segments):
                    raise ValueError("text generator returned no usable dialogue segments")
                persisted = self._repository.load_run(job.run_id)
                after = self._runtime.commit_dialogue(
                    persisted.snapshot,
                    user_message=job.user_text,
                    character_dialogue=" ".join(segment.text for segment in segments),
                )
                job = self._repository.project_generation_text(
                    job.job_id,
                    before=persisted.snapshot,
                    after=after,
                    expected_state_version=persisted.state_version,
                    claim_attempt=job.attempts,
                    segments=segments,
                )
            segments = job.committed_segments
        except SplitRepositoryError:
            LOGGER.warning("stale generation claim ignored for %s", job.job_id, exc_info=True)
            heartbeat.stop()
            return
        except Exception:
            LOGGER.exception("text generation failed for %s", job.job_id)
            try:
                self._repository.fail_generation(
                    job.job_id,
                    error_code="TEXT_GENERATION_FAILED",
                    retryable=False,
                    message="Character response generation failed. Please try again.",
                    claim_attempt=job.attempts,
                )
            except SplitRepositoryError:
                LOGGER.warning("stale generation failure ignored for %s", job.job_id, exc_info=True)
            heartbeat.stop()
            return

        try:
            audio_refs = tuple(self._synthesize_or_fallback(job, segment) for segment in segments)
            preset_ref = job.preset_id or DEFAULT_PRESET_ID
            video_ref = self._render_or_fallback(job, preset_ref, audio_refs)
            output = TurnOutput.ready(
                run_id=job.run_id,
                turn_no=job.turn_no,
                segments=segments,
                audio_refs=audio_refs,
                preset_ref=None if video_ref is not None else preset_ref,
                video_ref=video_ref,
            )
            self._repository.complete_generation(
                job.job_id,
                output,
                correlation_id=job.client_message_id,
                claim_attempt=job.attempts,
            )
        except SplitRepositoryError:
            LOGGER.warning("stale generation completion ignored for %s", job.job_id, exc_info=True)
        finally:
            heartbeat.stop()

    def _synthesize_or_fallback(self, job: GenerationJob, segment: TextSegment) -> str | None:
        try:
            return self._retry(
                job,
                lambda: self._tts.synthesize(segment.segment_id, segment.text).audio_ref
            )
        except Exception:
            LOGGER.exception("TTS failed for segment %s; using text fallback", segment.segment_id)
            return None

    def _render_or_fallback(
        self,
        job: GenerationJob,
        preset_id: str,
        audio_refs: tuple[str | None, ...],
    ) -> str | None:
        try:
            # The media port only accepts concrete audio assets. If one segment
            # fell back to text, it receives the remaining playable segments.
            return self._retry(
                job,
                lambda: (
                    self._media.render_turn(
                        job.run_id,
                        job.turn_no,
                        preset_id,
                        tuple(ref for ref in audio_refs if ref is not None),
                    ).video_ref
                )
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
    """Extends a claim while a provider call is blocking in the worker thread."""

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
