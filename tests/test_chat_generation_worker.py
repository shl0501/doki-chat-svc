"""Generation worker orchestration at the durable repository boundary."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import InMemorySplitRunRepository
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment
from relationship_quest_chat.ports.turn_output import AudioResult, VideoResult
from tests.test_split_run_repository_contract import _created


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


class FailingText:
    def generate(self, job: GenerationJob) -> tuple[TextSegment, ...]:
        raise RuntimeError("text unavailable")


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
    assert media.calls == [
        ("run_1", 1, "preset/cafe", ("audio/segment-0", "audio/segment-1"))
    ]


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
