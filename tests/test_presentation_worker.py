from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.outbound.tts import TtsHttpError
from relationship_quest_chat.adapters.outbound.vod import VodHttpError
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    PresentationJob,
    PresentationStatus,
    TextSegment,
    TtsDispatchMode,
    tts_idempotency_key,
)
from relationship_quest_chat.ports.turn_output import (
    AudioResult,
    TtsUtterance,
    VideoResult,
    VoiceChannel,
)
from relationship_quest_chat.presentation_worker.loop import (
    PresentationWorker,
    _presentation_retryable,
)
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID, chapter_content
from tests.test_split_run_repository_contract import _commit, _created, postgres_contract_repository

VOICE_CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")


class _Repo:
    def __init__(self):
        self.renewals = 0
        self.completed = []
        self.failed = []

    def load_presentation_context(self, _run_id):
        return SimpleNamespace(
            character_uid=VOICE_CHARACTER_UID,
            user_id="user",
            voice_set="1-ai",
            transcript=(),
        )

    def load_run(self, _run_id):
        raise AssertionError("presentation must not materialize RunContentBundle")

    def renew_presentation_lease(self, *_args, **_kwargs):
        self.renewals += 1

    def complete_presentation(self, job_id, output, *, claim_version):
        self.completed.append((job_id, output, claim_version))

    def fail_presentation_job(self, job_id, **kwargs):
        self.failed.append((job_id, kwargs))


class _BlockingTts:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.keys = []

    def speak(self, utterance):
        self.keys.append(utterance.idempotency_key)
        self.started.set()
        self.release.wait(1)
        return AudioResult("audio")


class _RecordingTts:
    def __init__(self, audio_ref: str = "audio") -> None:
        self.audio_ref = audio_ref
        self.utterances: list[TtsUtterance] = []

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.utterances.append(utterance)
        return AudioResult(self.audio_ref)


class _Media:
    def __init__(self):
        self.keys = []

    def render_turn(self, *_args, idempotency_key=None, **_kwargs):
        self.keys.append(idempotency_key)
        return VideoResult("video")


def _job(*, attempts=1, created_at=None):
    return PresentationJob(
        "job",
        "run",
        1,
        1,
        (TextSegment("s1", "hello"),),
        "channel",
        None,
        PresentationStatus.RUNNING,
        attempts,
        1,
        created_at=created_at or time.time(),
    )


class _Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _committed_presentation_repository(clock: _Clock) -> tuple[InMemoryChapterRunRepository, str]:
    repository = InMemoryChapterRunRepository(
        clock,
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data"),
    )
    _created(repository, "run_reclaim", user_id="user_reclaim")
    started = repository.start_generation_attempt(
        "run_reclaim",
        "message_reclaim",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="client_reclaim",
        lease_seconds=30,
    )
    before = repository.load_run("run_reclaim")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message="hello",
        character_dialogue="validated first. validated second.",
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(
            TextSegment("segment-0", "validated first."),
            TextSegment("segment-1", "validated second."),
        ),
    )
    return repository, started.job.job_id


def test_real_adapter_error_classification() -> None:
    for error in (
        TtsHttpError("rate", status_code=429, retryable=True),
        TtsHttpError("server", status_code=503, retryable=True),
        VodHttpError("transport", retryable=True),
    ):
        assert _presentation_retryable(error) is True
    for error in (
        TtsHttpError("bad", status_code=400),
        TtsHttpError("missing", status_code=404),
        TtsHttpError("conflict", status_code=409),
        VodHttpError("config"),
    ):
        assert _presentation_retryable(error) is False


def test_sentence_dispatch_records_complete_utterance_identity_and_order() -> None:
    async def scenario() -> None:
        repo = _Repo()
        tts = _RecordingTts()
        job = PresentationJob(
            "job",
            "run",
            7,
            3,
            (TextSegment("segment-a", "first line."), TextSegment("segment-b", "second line.")),
            "client-voice",
            "preset/cafe",
            PresentationStatus.RUNNING,
            1,
            4,
            created_at=time.time(),
        )
        await PresentationWorker(repo, tts=tts, media=_Media())._process(job)

        assert tts.utterances == [
            TtsUtterance(
                channel=VoiceChannel("client-voice", VOICE_CHARACTER_UID, "user", voice_set="1-ai"),
                run_id="run",
                turn_ref="7",
                seq=0,
                segment_id="segment-a",
                text="first line.",
                idempotency_key=tts_idempotency_key("run", "7", 0, "first line."),
            ),
            TtsUtterance(
                channel=VoiceChannel("client-voice", VOICE_CHARACTER_UID, "user", voice_set="1-ai"),
                run_id="run",
                turn_ref="7",
                seq=1,
                segment_id="segment-b",
                text="second line.",
                idempotency_key=tts_idempotency_key("run", "7", 1, "second line."),
            ),
        ]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_text_only_and_absent_channel_skip_voice_in_sentence_order() -> None:
    class OrderedTts:
        def __init__(self):
            self.sequences = []

        def speak(self, utterance):
            self.sequences.append(utterance.seq)
            return AudioResult(f"audio-{utterance.seq}")

    async def scenario():
        for text_only, channel in ((True, "channel"), (False, None)):
            repo = _Repo()
            tts = OrderedTts()
            media = _Media()
            worker = PresentationWorker(repo, tts=tts, media=media, text_only_beta=text_only)
            job = _job()
            job = PresentationJob(
                job.job_id,
                job.run_id,
                job.turn_no,
                job.generation_attempt,
                (TextSegment("s1", "first"), TextSegment("s2", "second")),
                channel,
                job.preset_id,
                job.status,
                job.attempts,
                job.claim_version,
                created_at=job.created_at,
            )
            await worker._process(job)
            assert tts.sequences == []
            assert repo.completed[0][1].audio_refs == (None, None)

        repo = _Repo()
        tts = OrderedTts()
        await PresentationWorker(repo, tts=tts, media=_Media())._process(
            PresentationJob(
                "job",
                "run",
                1,
                1,
                (TextSegment("s1", "first"), TextSegment("s2", "second")),
                "channel",
                None,
                PresentationStatus.RUNNING,
                1,
                1,
                created_at=time.time(),
            )
        )
        assert tts.sequences == [0, 1]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_permanent_tts_and_media_failures_use_committed_fallbacks() -> None:
    class PermanentTts:
        def speak(self, _utterance):
            raise TtsHttpError("bad request", status_code=400)

    class PermanentMedia:
        def render_turn(self, *_args, **_kwargs):
            raise VodHttpError("missing preset", status_code=404)

    async def scenario():
        repo = _Repo()
        await PresentationWorker(repo, tts=PermanentTts(), media=PermanentMedia())._process(_job())
        output = repo.completed[0][1]
        assert output.segments == (TextSegment("s1", "hello"),)
        assert output.audio_refs == (None,)
        assert output.video_ref is None
        assert output.preset_ref == "default"
        assert repo.failed == []

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_utterance_mode_permanent_tts_failure_nulls_every_audio_ref() -> None:
    class PermanentTts:
        def __init__(self) -> None:
            self.utterances: list[TtsUtterance] = []

        def speak(self, utterance: TtsUtterance) -> AudioResult:
            self.utterances.append(utterance)
            raise TtsHttpError("rejected", status_code=400)

    async def scenario() -> None:
        repo = _Repo()
        tts = PermanentTts()
        job = PresentationJob(
            "job",
            "run",
            2,
            1,
            (TextSegment("s1", "first"), TextSegment("s2", "second")),
            "client",
            None,
            PresentationStatus.RUNNING,
            1,
            1,
            created_at=time.time(),
        )
        await PresentationWorker(
            repo,
            tts=tts,
            media=_Media(),
            tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
        )._process(job)

        assert tts.utterances == [
            TtsUtterance(
                channel=VoiceChannel("client", VOICE_CHARACTER_UID, "user", voice_set="1-ai"),
                run_id="run",
                turn_ref="2",
                seq=0,
                segment_id="utterance",
                text="first\nsecond",
                idempotency_key=tts_idempotency_key("run", "2", 0, "first\nsecond"),
            )
        ]
        assert repo.completed[0][1].audio_refs == (None, None)
        assert repo.failed == []

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_utterance_mode_without_channel_never_dispatches_voice() -> None:
    async def scenario() -> None:
        repo = _Repo()
        tts = _RecordingTts()
        job = PresentationJob(
            "job",
            "run",
            2,
            1,
            (TextSegment("s1", "first"), TextSegment("s2", "second")),
            None,
            None,
            PresentationStatus.RUNNING,
            1,
            1,
            created_at=time.time(),
        )
        await PresentationWorker(
            repo,
            tts=tts,
            media=_Media(),
            tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
        )._process(job)
        assert tts.utterances == []
        assert repo.completed[0][1].audio_refs == (None, None)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_transient_adapter_failure_retries_with_bound_and_stable_duplicate_keys() -> None:
    class TransientTts:
        def __init__(self):
            self.keys = []

        def speak(self, utterance):
            self.keys.append(utterance.idempotency_key)
            raise TtsHttpError("busy", status_code=503, retryable=True)

    async def scenario():
        repo = _Repo()
        tts = TransientTts()
        worker = PresentationWorker(repo, tts=tts, media=_Media(), max_attempts=2)
        job = _job(attempts=1)
        await worker._process(job)
        await worker._process(job)
        assert tts.keys == [tts.keys[0], tts.keys[0]]
        assert all(item[1]["retry_delay_seconds"] == 2 for item in repo.failed)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_repair_contract_uses_only_committed_segments_and_reclaim_keeps_keys() -> None:
    class RecordingTts:
        def __init__(self):
            self.items = []

        def speak(self, utterance):
            self.items.append((utterance.text, utterance.idempotency_key))
            return AudioResult("audio")

    async def scenario():
        repo = _Repo()
        tts = RecordingTts()
        worker = PresentationWorker(repo, tts=tts, media=_Media())
        repaired = PresentationJob(
            "job",
            "run",
            1,
            2,
            (TextSegment("repaired", "validated line"),),
            "channel",
            None,
            PresentationStatus.RUNNING,
            2,
            2,
            created_at=time.time(),
        )
        await worker._process(repaired)
        await worker._process(repaired)
        assert [text for text, _key in tts.items] == ["validated line", "validated line"]
        assert tts.items[0][1] == tts.items[1][1]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_real_reclaim_dispatches_committed_segments_with_stable_keys_once() -> None:
    async def scenario() -> None:
        clock = _Clock()
        repository, job_id = _committed_presentation_repository(clock)
        stale = repository.claim_presentation_jobs(batch=1, lease_seconds=1)[0]
        clock.now += 2
        assert repository.recover_expired_presentation_leases() == 1
        tts = _RecordingTts()
        media = _Media()
        worker = PresentationWorker(
            repository,
            tts=tts,
            media=media,
            lease_seconds=30,
            clock=clock,
        )

        assert await worker.run_once() == 1
        assert stale.claim_version == 1
        assert [item.idempotency_key for item in tts.utterances] == [
            tts_idempotency_key("run_reclaim", "1", 0, "validated first."),
            tts_idempotency_key("run_reclaim", "1", 1, "validated second."),
        ]
        assert [item.text for item in tts.utterances] == [
            "validated first.",
            "validated second.",
        ]
        assert all(
            item.channel
            == VoiceChannel(
                "client_reclaim",
                VOICE_CHARACTER_UID,
                "user_reclaim",
                voice_set="1-ai",
            )
            for item in tts.utterances
        )
        assert media.keys == [f"presentation:{job_id}:video"]
        assert await worker.run_once() == 0
        durable = repository.generation_events_after("run_reclaim", after_event_id=0)
        assert [event.event_type for event in durable].count("audio") == 2
        assert [event.event_type for event in durable].count("video") == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_lease_renews_during_tts_and_side_effect_keys_are_stable() -> None:
    async def scenario():
        repo = _Repo()
        tts = _BlockingTts()
        media = _Media()
        worker = PresentationWorker(repo, tts=tts, media=media, lease_seconds=0.03)
        task = asyncio.create_task(worker._process(_job()))
        try:
            assert await asyncio.to_thread(tts.started.wait, 1)
            await asyncio.sleep(0.04)
            assert repo.renewals >= 1
        finally:
            tts.release.set()
            await asyncio.wait_for(task, timeout=2)
        assert len(repo.completed) == 1
        assert tts.keys == [tts.keys[0]]
        assert media.keys == ["presentation:job:video"]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_retry_is_bounded_and_expired_live_channel_is_not_spoken() -> None:
    class FailingMedia(_Media):
        def render_turn(self, *_args, **_kwargs):
            raise RuntimeError("temporary")

    async def scenario():
        repo = _Repo()
        tts = _BlockingTts()
        tts.release.set()
        worker = PresentationWorker(
            repo,
            tts=tts,
            media=FailingMedia(),
            max_attempts=3,
            backoff_base_seconds=2,
            live_channel_ttl_seconds=1,
        )
        await worker._process(_job(attempts=2, created_at=time.time() - 10))
        assert tts.keys == []
        assert repo.failed[0][1]["retry_delay_seconds"] == 4
        repo.failed.clear()
        await worker._process(_job(attempts=3))
        assert repo.failed[0][1]["retry_delay_seconds"] is None

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_utterance_mode_speaks_committed_text_once_with_run_identity() -> None:
    async def scenario():
        repo = _Repo()
        tts = _BlockingTts()
        tts.release.set()
        media = _Media()
        worker = PresentationWorker(
            repo,
            tts=tts,
            media=media,
            tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
        )
        job = PresentationJob(
            "job",
            "run",
            1,
            1,
            (TextSegment("s1", "first"), TextSegment("s2", "second")),
            "channel",
            None,
            PresentationStatus.RUNNING,
            1,
            1,
            created_at=time.time(),
        )
        await worker._process(job)
        assert len(tts.keys) == 1
        assert len(repo.completed[0][1].audio_refs) == 2

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


class _SnapshotRepo(_Repo):
    def __init__(self, snapshot):
        super().__init__()
        self._snapshot = snapshot

    def load_presentation_context(self, _run_id):
        transcript = []
        if self._snapshot.opening_dialogue:
            transcript.append(
                {"role": "character", "text": self._snapshot.opening_dialogue}
            )
        for turn in self._snapshot.dialogue_turns:
            transcript.append({"role": "user", "text": turn.user_message})
            transcript.append(
                {"role": "character", "text": turn.character_dialogue}
            )
        return SimpleNamespace(
            character_uid=VOICE_CHARACTER_UID,
            user_id="user",
            voice_set="1-ai",
            transcript=tuple(transcript),
        )


class _HistoryMedia:
    def __init__(self) -> None:
        self.history = None

    def render_turn(self, *_args, history=(), **_kwargs):
        self.history = history
        return VideoResult("video")


def _snapshot_with_opening(text: str):
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run_opening",
        contract=content.contract,
        initial_state=content.definition.initial_state,
        assets=content.assets,
    )
    return runtime, replace(snapshot, opening_dialogue=text)


def _rendered_history(snapshot, *, turn_no: int, text: str):
    media = _HistoryMedia()
    job = PresentationJob(
        "job",
        "run",
        turn_no,
        1,
        (TextSegment("s1", text),),
        "channel",
        None,
        PresentationStatus.RUNNING,
        1,
        1,
        created_at=time.time(),
    )

    async def scenario() -> None:
        await PresentationWorker(
            _SnapshotRepo(snapshot),
            tts=_RecordingTts(),
            media=media,
        )._process(job)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    assert media.history is not None
    return media.history


def test_turn_zero_render_history_is_empty() -> None:
    _runtime, snapshot = _snapshot_with_opening("여기 처음 와봐.")
    history = _rendered_history(snapshot, turn_no=0, text="여기 처음 와봐.")
    assert history == ()


def test_turn_one_render_history_starts_with_opening_character_line() -> None:
    runtime, snapshot = _snapshot_with_opening("여기 처음 와봐.")
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="안녕, 오늘 날씨 좋다.",
        character_dialogue="응, 바람 좋다.",
    )
    history = _rendered_history(snapshot, turn_no=1, text="응, 바람 좋다.")
    assert history[0] == {"role": "character", "text": "여기 처음 와봐."}


@pytest.mark.pg
def test_postgres_presentation_projection_reads_only_voice_and_transcript(pg_clean) -> None:
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresPresentationRepository,
    )

    run_id = "run_presentation_projection"
    repository = postgres_contract_repository(pg_clean)
    runtime, snapshot, version = _created(
        repository,
        run_id,
        user_id="presentation-user",
        voice_set="presentation-voice",
    )
    _commit(
        repository,
        runtime,
        run_id,
        snapshot,
        version,
        user_message="hello",
        character_dialogue="welcome",
        enqueue=False,
    )

    projection = PostgresPresentationRepository(pg_clean)
    context = projection.load_presentation_context(run_id)

    assert not hasattr(projection, "_content_repository")
    assert context.character_uid == VOICE_CHARACTER_UID
    assert context.user_id == "presentation-user"
    assert context.voice_set == "presentation-voice"
    assert context.transcript[-2:] == (
        {"role": "user", "text": "hello"},
        {"role": "character", "text": "welcome"},
    )
