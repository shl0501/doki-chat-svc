"""Generation worker orchestration at the durable repository boundary."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import InMemorySplitRunRepository
from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.domain.turn_output import GenerationJob, GenerationStatus, TextSegment
from relationship_quest_chat.ports.split_run_repository import (
    ConcurrentRunUpdate,
    SplitRepositoryError,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import AudioResult, VideoResult
from tests.test_split_run_repository_contract import _created


def test_pipeline_text_generator_streams_dialogue_and_never_calls_assessor() -> None:
    """Catch the dialogue adapter waiting on assessor JSON or swallowing on_sentence."""
    from tests.test_poc_live_generation import (
        ScriptedPipeline,
        ScriptedPipelineFactory,
        StubDialogue,
    )

    repository = _repository_with_job()
    pipeline = ScriptedPipeline(dialogue_script=[StubDialogue("첫 문장이에요. 둘째도 왔어요.")])
    factory = ScriptedPipelineFactory(pipeline, user_display_name="차성우")
    heard: list[str] = []

    segments = PipelineTextGenerator(
        repository,
        factory,
        FileContentSource(Path(__file__).resolve().parents[1] / "data"),
    ).generate(
        GenerationJob(
            job_id="gen_1",
            run_id="run_1",
            turn_no=1,
            client_message_id="m_1",
            user_text="안녕",
        ),
        on_sentence=lambda segment: heard.append(segment.text),
    )

    assert heard
    assert " ".join(segment.text for segment in segments)
    assert pipeline.assess_prompt_inputs == []
    assert pipeline.dialogue_prompt_inputs
    assert pipeline.dialogue_kwargs[0]["on_sentence"] is not None


def test_generation_worker_executable_builds_runtime_engine(monkeypatch) -> None:
    """Catch startup wiring that omits the required runtime database role."""
    from relationship_quest_chat.chat_generation_worker import __main__ as entrypoint

    class Settings:
        generation_max_in_flight = 32
        worker_poll_seconds = 0.5
        worker_lease_seconds = 120.0
        worker_max_attempts = 3
        worker_backoff_base_seconds = 2.0

        def validate_generation(self) -> None:
            return None

    settings = Settings()
    engine = object()
    content_source = object()
    roles: list[object] = []
    repository_calls: list[tuple[object, object]] = []
    captured: dict[str, object] = {}
    monkeypatch.setattr(entrypoint.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(
        entrypoint,
        "PocPipelineFactory",
        lambda *args, **kwargs: object(),
    )
    monkeypatch.setattr(
        entrypoint,
        "PipelineTextGenerator",
        lambda *args, **kwargs: object(),
    )
    monkeypatch.setattr(
        entrypoint,
        "build_postgres_engine",
        lambda received, *, role: roles.append((received, role)) or engine,
    )
    monkeypatch.setattr(entrypoint, "PostgresContentSource", lambda received: content_source)
    monkeypatch.setattr(
        entrypoint,
        "PostgresSplitRunRepository",
        lambda received, *, content_source: repository_calls.append((received, content_source))
        or object(),
    )

    def fake_worker(*args, **kwargs):
        captured.update(kwargs)

        class Worker:
            def run_once(self) -> int:
                return 0

            async def run_forever(self, stop):
                return None

            async def _drain_claimed(self) -> int:
                return 0

        return Worker()

    monkeypatch.setattr(entrypoint, "GenerationWorker", fake_worker)

    assert entrypoint.main(["--once"]) == 0
    assert roles == [(settings, "runtime")]
    assert repository_calls == [(engine, content_source)]
    assert captured["max_in_flight"] == 32


@dataclass
class FakeText:
    values: tuple[str, ...]

    def generate(
        self, job: GenerationJob, *, on_sentence=None
    ) -> tuple[TextSegment, ...]:
        segments = tuple(
            TextSegment(f"segment-{index}", value) for index, value in enumerate(self.values)
        )
        if on_sentence is not None:
            for segment in segments:
                on_sentence(segment)
        return segments


@dataclass
class FakeTts:
    prefix: str
    calls: list[tuple[str, str]] = field(default_factory=list)

    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        self.calls.append((segment_id, text))
        return AudioResult(f"{self.prefix}/{segment_id}")


@dataclass
class FakeMedia:
    video_ref: str
    calls: list[tuple[str, int, str, str]] = field(default_factory=list)

    def render_turn(
        self, run_id: str, turn_no: int, preset_id: str, character_text: str
    ) -> VideoResult:
        self.calls.append((run_id, turn_no, preset_id, character_text))
        return VideoResult(self.video_ref)


class FailingMedia:
    def render_turn(
        self, run_id: str, turn_no: int, preset_id: str, character_text: str
    ) -> VideoResult:
        raise RuntimeError("media unavailable")


class FailingTts:
    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        raise RuntimeError("tts unavailable")


class FailingText:
    def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
        raise RuntimeError("text unavailable")


@dataclass
class CountingText:
    values: tuple[str, ...]
    calls: int = 0

    def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
        self.calls += 1
        segments = tuple(
            TextSegment(f"segment-{index}", value) for index, value in enumerate(self.values)
        )
        if on_sentence is not None:
            for segment in segments:
                on_sentence(segment)
        return segments


class StaleTerminalRepository:
    """Delegates normal work but fences its first terminal write like a reclaimed lease."""

    def __init__(self, inner: InMemorySplitRunRepository) -> None:
        self._inner = inner
        self.complete_calls = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def complete_generation(self, *args, **kwargs):
        self.complete_calls += 1
        raise SplitRepositoryError("stale generation claim: reclaimed")


class LeaseRecordingRepository:
    def __init__(self, inner: InMemorySplitRunRepository) -> None:
        self._inner = inner
        self.renewals: list[tuple[str, int, float]] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def renew_generation_lease(self, job_id: str, *, claim_attempt: int, lease_seconds: float):
        self.renewals.append((job_id, claim_attempt, lease_seconds))
        return self._inner.renew_generation_lease(
            job_id, claim_attempt=claim_attempt, lease_seconds=lease_seconds
        )


class FlakyText:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("temporary provider failure")
        segment = TextSegment("segment-0", "재시도 성공.")
        if on_sentence is not None:
            on_sentence(segment)
        return (segment,)


class TransientHeartbeatRepository:
    def __init__(self) -> None:
        self.calls = 0

    def renew_generation_lease(self, job_id: str, *, claim_attempt: int, lease_seconds: float):
        self.calls += 1
        if self.calls == 1:
            raise SplitRepositoryError("database connection reset")


class StaleHeartbeatRepository:
    def __init__(self) -> None:
        self.calls = 0

    def renew_generation_lease(self, job_id: str, *, claim_attempt: int, lease_seconds: float):
        self.calls += 1
        raise StaleGenerationClaim("stale generation claim: job_1")


def _repository_with_job() -> InMemorySplitRunRepository:
    return _repository_with_jobs("run_1")


def _repository_with_jobs(*run_ids: str) -> InMemorySplitRunRepository:
    repository = InMemorySplitRunRepository(
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data")
    )
    for run_id in run_ids:
        _created(repository, run_id, user_id=f"user_{run_id}")
        repository.enqueue_generation(run_id, f"message_{run_id}", "안녕")
    return repository


def test_worker_starts_tts_on_the_first_sentence_before_later_text_exists() -> None:
    """Catch holding the first sentence until the writer finishes the whole turn."""
    repository = _repository_with_job()
    first_tts = threading.Event()

    class StreamingText:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            first = TextSegment("segment-0", "첫 문장.")
            if on_sentence is not None:
                on_sentence(first)
            assert first_tts.wait(timeout=2)
            second = TextSegment("segment-1", "둘째 문장.")
            if on_sentence is not None:
                on_sentence(second)
            return (first, second)

    class FirstSentenceTts:
        def synthesize(self, segment_id: str, text: str) -> AudioResult:
            if segment_id == "segment-0":
                first_tts.set()
            return AudioResult(f"audio/{segment_id}")

    GenerationWorker(
        repository,
        text=StreamingText(),
        tts=FirstSentenceTts(),
        media=FakeMedia("video/1"),
    ).run_once()

    types = [
        event.event_type
        for event in repository.generation_events_after("run_1", after_event_id=0)
    ]
    assert types[0] == "accepted"
    assert types[1] == "sentence"
    assert "audio" in types
    assert types[-1] == "output_ready"
    assert [job.turn_no for job in repository.claim_assessment_jobs(batch=2, lease_seconds=30)] == [
        1
    ]


def test_worker_starts_media_with_full_text_without_waiting_for_tts() -> None:
    """Catch media waiting for every TTS file instead of starting from committed text."""
    repository = _repository_with_job()
    release = threading.Event()
    media_text: list[str] = []

    class SlowTts:
        def synthesize(self, segment_id: str, text: str) -> AudioResult:
            assert release.wait(timeout=2)
            return AudioResult(f"audio/{segment_id}")

    class ImmediateMedia:
        def render_turn(
            self, run_id: str, turn_no: int, preset_id: str, character_text: str
        ) -> VideoResult:
            media_text.append(character_text)
            release.set()
            return VideoResult("video/1")

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=SlowTts(),
        media=ImmediateMedia(),
    ).run_once()

    assert media_text == ["첫 문장. 둘째 문장."]
    jobs = repository.claim_assessment_jobs(batch=2, lease_seconds=30)
    assert [job.turn_no for job in jobs] == [1]


def test_worker_persists_ready_output_after_text_tts_and_media() -> None:
    """Catch skipping a provider stage or persisting an incomplete ready event."""
    repository = _repository_with_job()
    tts = FakeTts("audio")
    media = FakeMedia("video/1")

    claimed = GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=media
    ).run_once()

    events = repository.generation_events_after("run_1", after_event_id=0)
    ready = events[-1]
    assert claimed == 1
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == ("audio/segment-0", "audio/segment-1")
    assert ready.payload["videoRef"] == "video/1"
    assert tts.calls == [("segment-0", "첫 문장."), ("segment-1", "둘째 문장.")]
    assert media.calls == [("run_1", 1, "preset/cafe", "첫 문장. 둘째 문장.")]
    types = [event.event_type for event in events]
    assert types[0] == "accepted"
    assert types[1:3] == ["sentence", "sentence"]
    assert types[-1] == "output_ready"
    assert types.count("audio") == 2
    assert types.count("video") == 1


def test_worker_uses_static_preset_when_media_fails() -> None:
    """Catch turning a recoverable media outage into a failed turn instead of a static output."""
    repository = _repository_with_job()

    GenerationWorker(
        repository, text=FakeText(("첫 문장.",)), tts=FakeTts("audio"), media=FailingMedia()
    ).run_once()

    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["presetRef"] == "preset/cafe"
    assert ready.payload["videoRef"] is None


def test_worker_keeps_text_output_when_tts_fails() -> None:
    """Catch a TTS outage discarding usable text instead of emitting a null audio fallback."""
    repository = _repository_with_job()
    media = FakeMedia("video/1")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.",)), tts=FailingTts(), media=media
    ).run_once()

    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["segments"] == ({"segmentId": "segment-0", "text": "첫 문장."},)
    assert ready.payload["audioRefs"] == (None,)
    assert ready.payload["videoRef"] == "video/1"
    assert media.calls == [("run_1", 1, "preset/cafe", "첫 문장.")]


def test_worker_marks_job_failed_after_capped_text_retries() -> None:
    """Catch retry exhaustion that leaves a claimed text-generation job stranded forever."""
    repository = _repository_with_job()

    GenerationWorker(
        repository,
        text=FailingText(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
    ).run_once()

    failed = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert failed.event_type == "failed"
    assert failed.payload["errorCode"] == "TEXT_GENERATION_FAILED"


def test_text_retry_commits_only_the_successful_attempt() -> None:
    """Catch a failed streamed attempt leaking sentences into the committed transcript."""
    repository = _repository_with_job()

    class StreamThenFailThenReplace:
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            self.calls += 1
            if self.calls == 1:
                if on_sentence is not None:
                    on_sentence(TextSegment("s0", "첫 시도."))
                raise RuntimeError("temporary provider failure")
            segment = TextSegment("s1", "두번째 시도.")
            if on_sentence is not None:
                on_sentence(segment)
            return (segment,)

    GenerationWorker(
        repository,
        text=StreamThenFailThenReplace(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
    ).run_once()

    persisted = repository.load_run("run_1")
    assert persisted.snapshot.dialogue_turns[-1].character_dialogue == "두번째 시도."
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["segments"] == ({"segmentId": "s1", "text": "두번째 시도."},)


def test_worker_renews_the_claim_before_each_provider_retry() -> None:
    """Catch provider retries outliving a lease without extending its fence."""
    inner = _repository_with_job()
    repository = LeaseRecordingRepository(inner)
    text = FlakyText()

    GenerationWorker(
        repository,
        text=text,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
        lease_seconds=30,
    ).run_once()

    assert text.calls == 2
    # Text attempts, TTS, and media each renew the same fenced claim.
    assert len(repository.renewals) >= 4
    assert {attempt for _, attempt, _ in repository.renewals} == {1}


def _heartbeat_job() -> GenerationJob:
    return GenerationJob(
        job_id="job_1",
        run_id="run_1",
        turn_no=1,
        client_message_id="m_1",
        user_text="안녕",
    )


def _heartbeat_worker(repository, *, lease_seconds: float) -> GenerationWorker:
    return GenerationWorker(
        repository,
        text=FakeText(("x",)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        lease_seconds=lease_seconds,
    )


def test_lease_heartbeat_retries_after_a_transient_renewal_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch a temporary renewal failure permanently stopping the lease heartbeat."""
    repository = TransientHeartbeatRepository()
    worker = _heartbeat_worker(repository, lease_seconds=0.03)
    lock = threading.Lock()

    async def run() -> None:
        task = asyncio.create_task(worker._lease_heartbeat(_heartbeat_job(), lock))
        deadline = time.monotonic() + 1
        while repository.calls < 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())

    assert repository.calls >= 2
    assert "generation lease heartbeat renewal failed" in caplog.text


def test_lease_heartbeat_stops_only_when_the_claim_is_fenced() -> None:
    """Catch stale claim renewal continuing to contend after the fence has been lost."""
    repository = StaleHeartbeatRepository()
    worker = _heartbeat_worker(repository, lease_seconds=0.03)
    lock = threading.Lock()

    async def run() -> None:
        task = asyncio.create_task(worker._lease_heartbeat(_heartbeat_job(), lock))
        deadline = time.monotonic() + 1
        while repository.calls == 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            await task

    asyncio.run(run())

    assert repository.calls == 1


def test_worker_logs_a_stale_terminal_write_without_crashing_run_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch a fenced completion escaping run_once instead of being logged and ignored."""
    first = _repository_with_job()
    repository = StaleTerminalRepository(first)

    processed = GenerationWorker(
        repository,
        text=FakeText(("첫 문장.",)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
    ).run_once()

    assert processed == 1
    assert repository.complete_calls == 1
    assert "stale generation claim" in caplog.text


def test_worker_projects_canonical_turn_and_enqueues_its_assessment_before_ready_output() -> None:
    """Catch presentation readiness that bypasses the canonical transcript and assessor outbox."""
    repository = _repository_with_job()

    GenerationWorker(
        repository, text=FakeText(("정식 대사.",)), tts=FakeTts("audio"), media=FakeMedia("video/1")
    ).run_once()

    persisted = repository.load_run("run_1")
    assert persisted.snapshot.dialogue_turns[-1].user_message == "안녕"
    assert persisted.snapshot.dialogue_turns[-1].character_dialogue == "정식 대사."
    assert [job.turn_no for job in repository.claim_assessment_jobs(batch=2, lease_seconds=30)] == [
        1
    ]


def test_projection_uses_the_worker_loaded_state_version_for_its_cas() -> None:
    """Catch projection CAS using a fresh version after a concurrent turn commits."""
    repository = _repository_with_job()
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    projection = SplitChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    concurrent = SplitChapterRuntime().commit_dialogue(
        before.snapshot, user_message="다른 입력", character_dialogue="다른 대사"
    )
    repository.commit_turn(
        "run_1",
        expected_state_version=before.state_version,
        before=before.snapshot,
        after=concurrent,
        client_message_id="other-message",
        enqueue_assessment=True,
    )

    with pytest.raises(ConcurrentRunUpdate):
        repository.project_generation_text(
            claimed.job_id,
            expected_state_version=before.state_version,
            before=before.snapshot,
            after=projection,
            claim_attempt=claimed.attempts,
            segments=(TextSegment("segment-0", "정식 대사."),),
        )


def test_stale_worker_cannot_resume_a_committed_job_after_reclaim() -> None:
    """Catch stale claims returning committed text and repeating presentation work."""
    repository = _repository_with_job()
    stale = repository.claim_generation_jobs(batch=1, lease_seconds=0.001)[0]
    before = repository.load_run("run_1")
    after = SplitChapterRuntime().commit_dialogue(
        before.snapshot, user_message=stale.user_text, character_dialogue="정식 대사."
    )
    repository.project_generation_text(
        stale.job_id,
        expected_state_version=before.state_version,
        before=before.snapshot,
        after=after,
        claim_attempt=stale.attempts,
        segments=(TextSegment("segment-0", "정식 대사."),),
    )
    time.sleep(0.01)
    assert repository.recover_expired_generation_leases() == 1
    repository.claim_generation_jobs(batch=1, lease_seconds=30)

    with pytest.raises(SplitRepositoryError, match="stale generation claim"):
        repository.project_generation_text(
            stale.job_id,
            expected_state_version=before.state_version,
            before=before.snapshot,
            after=after,
            claim_attempt=stale.attempts,
            segments=(TextSegment("segment-0", "정식 대사."),),
        )


def test_reclaimed_text_committed_job_does_not_regenerate_or_reenqueue() -> None:
    """Catch a recovered job replaying text generation or its assessment enqueue."""
    repository = _repository_with_job()
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=0.001)[0]
    before = repository.load_run("run_1")
    after = SplitChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    committed = repository.project_generation_text(
        claimed.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("segment-0", "정식 대사."),),
    )
    assert committed.status is GenerationStatus.TEXT_COMMITTED
    time.sleep(0.01)
    assert repository.recover_expired_generation_leases() == 1
    text = CountingText(("다시 생성되면 안 됨",))

    GenerationWorker(
        repository, text=text, tts=FakeTts("audio"), media=FakeMedia("video/1")
    ).run_once()

    assert text.calls == 0
    assert len(repository.load_run("run_1").snapshot.dialogue_turns) == 1
    assert [job.turn_no for job in repository.claim_assessment_jobs(batch=2, lease_seconds=30)] == [
        1
    ]


def test_two_jobs_start_generate_before_either_finishes() -> None:
    """Catch a sequential drain that starts the second generate only after the first ends."""
    repository = _repository_with_jobs("run_1", "run_2")
    first_started = threading.Event()
    second_started = threading.Event()
    release = threading.Event()

    class GatedText:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if job.run_id == "run_1":
                first_started.set()
            else:
                second_started.set()
            assert release.wait(timeout=2)
            segment = TextSegment("s0", "대사.")
            if on_sentence is not None:
                on_sentence(segment)
            return (segment,)

    def release_after_both_start() -> None:
        assert first_started.wait(timeout=2)
        assert second_started.wait(timeout=2)
        release.set()

    watcher = threading.Thread(target=release_after_both_start)
    watcher.start()
    claimed = GenerationWorker(
        repository,
        text=GatedText(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_in_flight=2,
    ).run_once()
    watcher.join(timeout=5)

    assert claimed == 2
    assert first_started.is_set()
    assert second_started.is_set()
    assert release.is_set()


def test_third_job_waits_until_an_in_flight_slot_is_free() -> None:
    """Catch claiming past K while the first two generates are still held."""
    repository = _repository_with_jobs("run_1", "run_2", "run_3")
    first_started = threading.Event()
    second_started = threading.Event()
    third_started = threading.Event()
    release = threading.Event()

    class GatedText:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if job.run_id == "run_1":
                first_started.set()
            elif job.run_id == "run_2":
                second_started.set()
            else:
                third_started.set()
            assert release.wait(timeout=2)
            segment = TextSegment("s0", "대사.")
            if on_sentence is not None:
                on_sentence(segment)
            return (segment,)

    def release_after_cap() -> None:
        assert first_started.wait(timeout=2)
        assert second_started.wait(timeout=2)
        third = repository.generation_job_for_run("run_3")
        assert third is not None
        assert third.status is GenerationStatus.PENDING
        assert not third_started.is_set()
        release.set()

    watcher = threading.Thread(target=release_after_cap)
    watcher.start()
    claimed = GenerationWorker(
        repository,
        text=GatedText(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_in_flight=2,
    ).run_once()
    watcher.join(timeout=5)

    assert claimed == 2
    assert not third_started.is_set()
    third = repository.generation_job_for_run("run_3")
    assert third is not None
    assert third.status is GenerationStatus.PENDING


def test_one_failed_job_does_not_block_a_sibling_output_ready() -> None:
    """Catch one Task failure cancelling or blocking a sibling's output_ready."""
    repository = _repository_with_jobs("run_1", "run_2")

    class MixedText:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if job.run_id == "run_1":
                raise RuntimeError("text unavailable")
            segment = TextSegment("s0", "대사.")
            if on_sentence is not None:
                on_sentence(segment)
            return (segment,)

    claimed = GenerationWorker(
        repository,
        text=MixedText(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_in_flight=2,
    ).run_once()

    assert claimed == 2
    failed = repository.generation_events_after("run_1", after_event_id=0)[-1]
    ready = repository.generation_events_after("run_2", after_event_id=0)[-1]
    assert failed.event_type == "failed"
    assert failed.payload["errorCode"] == "TEXT_GENERATION_FAILED"
    assert ready.event_type == "output_ready"
