from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime

from relationship_quest_chat.domain.turn_output import TtsDispatchMode, TurnOutput
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.presentation_repository import PresentationRepository
from relationship_quest_chat.ports.turn_output import (
    MediaClient,
    TtsClient,
    TtsUtterance,
    VoiceChannel,
)

LOGGER = logging.getLogger(__name__)


class PresentationWorker:
    def __init__(
        self,
        repository: PresentationRepository,
        *,
        tts: TtsClient,
        media: MediaClient,
        lease_seconds: float = 120,
        max_in_flight: int = 8,
        poll_seconds: float = 0.5,
        text_only_beta: bool = False,
        max_attempts: int = 3,
        backoff_base_seconds: float = 2.0,
        live_channel_ttl_seconds: float = 30.0,
        clock: Callable[[], float] = time.time,
        tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
    ) -> None:
        self._repository = repository
        self._tts = tts
        self._media = media
        self._lease = lease_seconds
        self._batch = max_in_flight
        self._poll = poll_seconds
        self._text_only = text_only_beta
        self._max_attempts = max_attempts
        self._backoff = backoff_base_seconds
        self._live_ttl = live_channel_ttl_seconds
        self._clock = clock
        self._tts_dispatch_mode = TtsDispatchMode(tts_dispatch_mode)

    async def run_once(self) -> int:
        recovered = await asyncio.to_thread(self._repository.recover_expired_presentation_leases)
        if recovered:
            emit_operational_event(
                LOGGER, "presentation.lease_recovered", recovered=min(recovered, 1_000_000)
            )
        jobs = await asyncio.to_thread(
            self._repository.claim_presentation_jobs, batch=self._batch, lease_seconds=self._lease
        )
        await asyncio.gather(*(self._process(job) for job in jobs))
        return len(jobs)

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if not await self.run_once():
                try:
                    await asyncio.wait_for(stop.wait(), self._poll)
                except TimeoutError:
                    pass

    async def _process(self, job) -> None:
        started = time.monotonic()
        heartbeat = asyncio.create_task(self._renew_lease(job))
        try:
            audio: list[str | None] = []
            context = await asyncio.to_thread(
                self._repository.load_presentation_context, job.run_id
            )
            channel = None
            if (
                job.tts_client_id
                and not self._text_only
                and self._age_seconds(job.created_at) <= self._live_ttl
            ):
                channel = VoiceChannel(
                    job.tts_client_id,
                    context.character_uid,
                    context.user_id,
                    voice_set=context.voice_set,
                )
            if channel is not None and self._tts_dispatch_mode is TtsDispatchMode.UTTERANCE:
                whole = "\n".join(item.text for item in job.segments)
                await self._renew_now(job)
                try:
                    result = await asyncio.to_thread(
                        self._tts.speak,
                        TtsUtterance.build(
                            channel=channel,
                            run_id=job.run_id,
                            turn_ref=str(job.turn_no),
                            seq=0,
                            segment_id="utterance",
                            text=whole,
                        ),
                    )
                except Exception as exc:
                    if _presentation_retryable(exc):
                        raise
                    self._emit_permanent_failure(job, started)
                    audio.extend(None for _ in job.segments)
                else:
                    audio.extend(result.audio_ref for _ in job.segments)
            else:
                for seq, segment in enumerate(job.segments):
                    if channel is None:
                        audio.append(None)
                        continue
                    await self._renew_now(job)
                    try:
                        result = await asyncio.to_thread(
                            self._tts.speak,
                            TtsUtterance.build(
                                channel=channel,
                                run_id=job.run_id,
                                turn_ref=str(job.turn_no),
                                seq=seq,
                                segment_id=segment.segment_id,
                                text=segment.text,
                            ),
                        )
                    except Exception as exc:
                        if _presentation_retryable(exc):
                            raise
                        self._emit_permanent_failure(job, started)
                        audio.append(None)
                    else:
                        audio.append(result.audio_ref)
            video_ref = None
            preset_ref = job.preset_id or "default"
            if not self._text_only:
                await self._renew_now(job)
                try:
                    character_text = " ".join(x.text for x in job.segments)
                    rendered = await asyncio.to_thread(
                        self._media.render_turn,
                        job.run_id,
                        job.turn_no,
                        preset_ref,
                        character_text,
                        history=_history_before_current(
                            context.transcript, generated_text=character_text
                        ),
                        idempotency_key=f"presentation:{job.job_id}:video",
                    )
                except Exception as exc:
                    if _presentation_retryable(exc):
                        raise
                    self._emit_permanent_failure(job, started)
                else:
                    video_ref = rendered.video_ref
            output = TurnOutput.ready(
                run_id=job.run_id,
                turn_no=job.turn_no,
                segments=job.segments,
                audio_refs=tuple(audio),
                preset_ref=None if video_ref else preset_ref,
                video_ref=video_ref,
            )
            await asyncio.to_thread(
                self._repository.complete_presentation,
                job.job_id,
                output,
                claim_version=job.claim_version,
            )
        except Exception as exc:
            retryable = _presentation_retryable(exc)
            delay = None
            if retryable and job.attempts < self._max_attempts:
                delay = self._backoff * (2 ** max(0, job.attempts - 1))
            await asyncio.to_thread(
                self._repository.fail_presentation_job,
                job.job_id,
                claim_version=job.claim_version,
                error_code=("PRESENTATION_RETRYABLE" if retryable else "PRESENTATION_PERMANENT"),
                retry_delay_seconds=delay,
            )
            emit_operational_event(
                LOGGER,
                "presentation.retry" if delay is not None else "presentation.failed",
                attempt=job.attempts,
                latencyMs=max(0, round((time.monotonic() - started) * 1000)),
                **({} if delay is not None else {"failureKind": "unknown"}),
            )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _renew_lease(self, job) -> None:
        interval = max(0.01, self._lease / 3)
        while True:
            await asyncio.sleep(interval)
            await asyncio.to_thread(
                self._repository.renew_presentation_lease,
                job.job_id,
                claim_version=job.claim_version,
                lease_seconds=self._lease,
            )

    async def _renew_now(self, job) -> None:
        await asyncio.to_thread(
            self._repository.renew_presentation_lease,
            job.job_id,
            claim_version=job.claim_version,
            lease_seconds=self._lease,
        )

    def _age_seconds(self, created_at) -> float:
        if created_at is None:
            return 0.0
        if isinstance(created_at, datetime):
            return max(0.0, self._clock() - created_at.timestamp())
        return max(0.0, self._clock() - float(created_at))

    @staticmethod
    def _emit_permanent_failure(job, started: float) -> None:
        emit_operational_event(
            LOGGER,
            "presentation.failed",
            failureKind="permanent",
            attempt=job.attempts,
            latencyMs=max(0, round((time.monotonic() - started) * 1000)),
        )


def _presentation_retryable(error: BaseException) -> bool:
    retryable = getattr(error, "retryable", None)
    if isinstance(retryable, bool):
        return retryable
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return False
    return not isinstance(error, (ValueError, TypeError))


def _history_before_current(
    transcript: tuple[dict[str, str], ...], *, generated_text: str
) -> tuple[dict[str, str], ...]:
    messages = list(transcript)
    if (
        messages
        and messages[-1]["role"] == "character"
        and _spoken(messages[-1]["text"]) == _spoken(generated_text)
    ):
        messages.pop()
    return tuple(messages)


def _spoken(text: str) -> str:
    return " ".join(text.split())
