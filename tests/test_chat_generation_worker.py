"""Generation worker orchestration at the durable repository boundary."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import InMemorySplitRunRepository
from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
from relationship_quest_chat.chat_generation_worker.loop import (
    GenerationWorker,
    _GenerationLeaseHeartbeat,
)
from relationship_quest_chat.domain.turn_output import GenerationJob, GenerationStatus, TextSegment
from relationship_quest_chat.ports.split_run_repository import (
    ConcurrentRunUpdate,
    SplitRepositoryError,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import AudioResult, VideoResult
from tests.test_split_run_repository_contract import _created


def test_generation_worker_executable_builds_runtime_engine(monkeypatch) -> None:
    """Catch startup wiring that omits the required runtime database role."""
    from relationship_quest_chat.chat_generation_worker import __main__ as entrypoint

    settings = object()
    engine = object()
    content_source = object()
    roles: list[object] = []
    repository_calls: list[tuple[object, object]] = []
    monkeypatch.setattr(entrypoint.RuntimeSettings, "from_env", lambda: settings)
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
    class Worker:
        def run_once(self) -> int:
            return 0

    monkeypatch.setattr(entrypoint, "GenerationWorker", lambda *args, **kwargs: Worker())

    assert entrypoint.main(["--once"]) == 0
    assert roles == [(settings, "runtime")]
    assert repository_calls == [(engine, content_source)]


@dataclass
class FakeText:
    values: tuple[str, ...]

    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        return tuple(
            TextSegment(f"segment-{index}", value) for index, value in enumerate(self.values)
        )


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
    calls: list[tuple[str, int, str, tuple[str, ...]]] = field(default_factory=list)

    def render_turn(
        self, run_id: str, turn_no: int, preset_id: str, audio_refs: tuple[str, ...]
    ) -> VideoResult:
        self.calls.append((run_id, turn_no, preset_id, audio_refs))
        return VideoResult(self.video_ref)


class FailingMedia:
    def render_turn(
        self, run_id: str, turn_no: int, preset_id: str, audio_refs: tuple[str, ...]
    ) -> VideoResult:
        raise RuntimeError("media unavailable")


class FailingTts:
    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        raise RuntimeError("tts unavailable")


class FailingText:
    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        raise RuntimeError("text unavailable")


@dataclass
class CountingText:
    values: tuple[str, ...]
    calls: int = 0

    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        self.calls += 1
        return tuple(
            TextSegment(f"segment-{index}", value) for index, value in enumerate(self.values)
        )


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

    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("temporary provider failure")
        return (TextSegment("segment-0", "재시도 성공."),)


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
    repository = InMemorySplitRunRepository(
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data")
    )
    _created(repository, "run_1")
    repository.enqueue_generation("run_1", "message_1", "안녕")
    return repository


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
    assert media.calls == [("run_1", 1, "preset/cafe", ("audio/segment-0", "audio/segment-1"))]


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
    assert media.calls == [("run_1", 1, "preset/cafe", ())]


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


def test_lease_heartbeat_retries_after_a_transient_renewal_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch a temporary renewal failure permanently stopping the lease heartbeat."""
    repository = TransientHeartbeatRepository()
    heartbeat = _GenerationLeaseHeartbeat(
        repository, job_id="job_1", claim_attempt=1, lease_seconds=0.03
    )

    heartbeat.start()
    deadline = time.monotonic() + 1
    while repository.calls < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    heartbeat.stop()

    assert repository.calls >= 2
    assert "generation lease heartbeat renewal failed" in caplog.text


def test_lease_heartbeat_stops_only_when_the_claim_is_fenced() -> None:
    """Catch stale claim renewal continuing to contend after the fence has been lost."""
    repository = StaleHeartbeatRepository()
    heartbeat = _GenerationLeaseHeartbeat(
        repository, job_id="job_1", claim_attempt=1, lease_seconds=0.03
    )

    heartbeat.start()
    deadline = time.monotonic() + 1
    while repository.calls == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)
    heartbeat.stop()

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
