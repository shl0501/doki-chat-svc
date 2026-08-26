"""Generation worker orchestration at the durable repository boundary."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeAuthorError
from relationship_quest_chat.adapters.llm.stub import (
    StubStructuredAuthorClient,
    StubTextAuthorClient,
)
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SAFE_BOUNDARY_RESPONSE,
    SafetyAction,
    SafetyDecision,
)
from relationship_quest_chat.chat_generation_worker import loop as worker_loop
from relationship_quest_chat.chat_generation_worker.dialogue import (
    GeneratedTurnText,
    PipelineTextGenerator,
)
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.draft_stream import (
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    GenerationStatus,
    TextSegment,
    TtsDispatchMode,
    tts_idempotency_key,
)
from relationship_quest_chat.ports.author import RoleClients, TextAuthorCompletion
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    ConcurrentRunUpdate,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import (
    AudioResult,
    TtsUtterance,
    VideoResult,
    VoiceChannel,
)
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory, StubDialogue
from tests.test_split_run_repository_contract import _created

_DATA = Path(__file__).resolve().parents[1] / "data"
_ROUND_TRIP_DIALOGUE = "안녕하세요. 오늘 날씨 좋네요."
_ROUND_TRIP_SEGMENTS = ("안녕하세요.", "오늘 날씨 좋네요.")


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for record in caplog.records:
        try:
            payload = json.loads(record.message)
        except (json.JSONDecodeError, TypeError):
            continue
        if payload.get("schemaVersion") == "rqc-ops-event-v1":
            payloads.append(payload)
    return payloads


def test_pipeline_text_generator_streams_dialogue_and_never_calls_assessor() -> None:
    """Catch the dialogue adapter waiting on assessor JSON or swallowing on_sentence."""
    repository = _repository_with_job()
    pipeline = ScriptedPipeline(dialogue_script=[StubDialogue("첫 문장이에요. 둘째도 왔어요.")])
    factory = ScriptedPipelineFactory(pipeline, user_display_name="차성우")
    heard: list[str] = []

    generated = PipelineTextGenerator(
        repository,
        factory,
        FileContentSource(_DATA),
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
    assert generated.dialogue
    assert " ".join(segment.text for segment in generated.segments)
    assert pipeline.assess_prompt_inputs == []
    assert pipeline.dialogue_prompt_inputs
    assert pipeline.dialogue_kwargs[0]["on_sentence"] is not None


def test_pipeline_text_generator_carries_native_stream_telemetry() -> None:
    completion = TextAuthorCompletion(
        text="검증된 대사예요.",
        provider="google-gemini",
        model="gemini-3.6-flash",
        time_to_first_token_ms=900,
        provider_latency_ms=1050,
        endpoint="generate-content",
        chunk_count=2,
    )
    pipeline = ScriptedPipeline(
        dialogue_script=[
            NativePipelineDialogue(dialogue=completion.text, completion=completion)
        ]
    )

    generated = PipelineTextGenerator(
        _repository_with_job(),
        ScriptedPipelineFactory(pipeline, user_display_name="차성우"),
        FileContentSource(_DATA),
    ).generate(
        GenerationJob(
            job_id="gen_1",
            run_id="run_1",
            turn_no=1,
            client_message_id="m_1",
            user_text="안녕",
        )
    )

    telemetry = getattr(generated, "provider_telemetry", None)
    assert telemetry is not None
    assert telemetry.provider == "google-gemini"
    assert telemetry.endpoint == "generate-content"
    assert telemetry.ttft_ms == 900
    assert telemetry.latency_ms == 1050
    assert telemetry.chunk_count == 2


def test_generation_worker_executable_builds_runtime_engine(monkeypatch) -> None:
    """Catch startup wiring that omits the required runtime database role."""
    from relationship_quest_chat.chat_generation_worker import __main__ as entrypoint

    class Settings:
        generation_max_in_flight = 32
        worker_poll_seconds = 0.5
        worker_lease_seconds = 120.0
        worker_max_attempts = 3
        worker_backoff_base_seconds = 2.0
        tts_base_url = None
        tts_internal_token = None
        tts_timeout_seconds = 10.0
        tts_dispatch_mode = TtsDispatchMode.UTTERANCE
        text_only_beta = True
        vod_base_url = None
        vod_internal_token = None
        vod_timeout_seconds = 30.0
        internal_auth_token = None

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
        "PipelineFactory",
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
        "PostgresChapterRunRepository",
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
    # RQC_TTS_DISPATCH_MODE reaches the worker; a default here would silently pin
    # sentence mode regardless of the deployment's choice.
    assert captured["tts_dispatch_mode"] is TtsDispatchMode.UTTERANCE
    assert captured["text_only_beta"] is True
    assert captured["safety_policy"] is DEFAULT_SAFETY_POLICY
    assert isinstance(captured["draft_publisher"], entrypoint.PostgresDraftEventPublisher)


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
class DeltaText:
    attempts: tuple[tuple[str, ...] | Exception, ...]
    calls: int = 0

    def generate(self, job, *, on_sentence=None, on_text_delta=None):
        outcome = self.attempts[self.calls]
        self.calls += 1
        if isinstance(outcome, Exception):
            if on_text_delta is not None:
                on_text_delta("폐기할 prefix")
            raise outcome
        if on_text_delta is not None:
            for delta in outcome:
                on_text_delta(delta)
        segment = TextSegment("segment-0", "".join(outcome))
        if on_sentence is not None:
            on_sentence(segment)
        return (segment,)


@dataclass
class RecordingDraftPublisher:
    events: list[DraftEvent] = field(default_factory=list)

    def publish(self, event: DraftEvent) -> None:
        self.events.append(event)


class FailingDraftPublisher:
    def publish(self, event: DraftEvent) -> None:
        del event
        raise RuntimeError("draft publisher unavailable")


@dataclass
class FakeTts:
    prefix: str
    calls: list[tuple[str, str]] = field(default_factory=list)
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.calls.append((utterance.segment_id, utterance.text))
        self.utterances.append(utterance)
        return AudioResult(f"{self.prefix}/{utterance.segment_id}")


@dataclass
class FakeMedia:
    video_ref: str
    calls: list[tuple[str, int, str, str]] = field(default_factory=list)
    histories: list[tuple[object, ...]] = field(default_factory=list)

    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[object, ...] = (),
    ) -> VideoResult:
        self.calls.append((run_id, turn_no, preset_id, character_text))
        self.histories.append(history)
        return VideoResult(self.video_ref)


class FailingMedia:
    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[object, ...] = (),
    ) -> VideoResult:
        raise RuntimeError("media unavailable")


class FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")


@dataclass
class CountingFailingTts:
    """`FailingTts` that records how many dispatches the worker actually made."""

    calls: int = 0

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.calls += 1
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


@dataclass
class AuthoritativeText:
    repository: InMemoryChapterRunRepository
    dialogue: str
    segments: tuple[TextSegment, ...]
    calls: int = 0

    def generate(self, job: GenerationJob, *, on_sentence=None) -> GeneratedTurnText:
        self.calls += 1
        persisted = self.repository.load_run(job.run_id)
        if on_sentence is not None:
            for segment in self.segments:
                on_sentence(segment)
        return GeneratedTurnText(
            segments=self.segments,
            dialogue=self.dialogue,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


@dataclass
class NativeTelemetryText:
    repository: InMemoryChapterRunRepository
    telemetry: object

    def generate(self, job: GenerationJob, *, on_sentence=None) -> GeneratedTurnText:
        persisted = self.repository.load_run(job.run_id)
        segment = TextSegment("segment-0", "첫 문장.")
        if on_sentence is not None:
            on_sentence(segment)
        return GeneratedTurnText(
            segments=(segment,),
            dialogue=segment.text,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
            provider_telemetry=self.telemetry,
        )


@dataclass(frozen=True, slots=True)
class NativePipelineDialogue:
    dialogue: str
    completion: TextAuthorCompletion


@dataclass
class RecordingSafetyPolicy:
    action: SafetyAction
    order: list[str] = field(default_factory=list)
    reason_code: str | None = None
    failure_message: str | None = None
    seen_outputs: list[str] = field(default_factory=list)

    def evaluate_input(self, text: str) -> SafetyDecision:
        return SafetyDecision(SafetyAction.ALLOW, None, "test-policy-v1")

    def evaluate_output(self, text: str) -> SafetyDecision:
        self.order.append("evaluate_output")
        self.seen_outputs.append(text)
        if self.failure_message is not None:
            raise RuntimeError(self.failure_message)
        return SafetyDecision(self.action, self.reason_code, "test-policy-v1")


class ProjectionRecordingRepository:
    def __init__(self, inner: InMemoryChapterRunRepository, order: list[str]) -> None:
        self._inner = inner
        self._order = order
        self.projected_character_dialogue: str | None = None

    def __getattr__(self, name):
        return getattr(self._inner, name)

    @property
    def events(self):
        return self._inner.generation_events_after("run_1", after_event_id=0)

    def project_generation_text(self, *args, **kwargs):
        self._order.append("project_generation_text")
        self.projected_character_dialogue = kwargs["after"].dialogue_turns[-1].character_dialogue
        return self._inner.project_generation_text(*args, **kwargs)


class StaleTerminalRepository:
    """Delegates normal work but fences its first terminal write like a reclaimed lease."""

    def __init__(self, inner: InMemoryChapterRunRepository) -> None:
        self._inner = inner
        self.complete_calls = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def complete_generation(self, *args, **kwargs):
        self.complete_calls += 1
        raise ChapterRepositoryError("stale generation claim: reclaimed")


class LeaseRecordingRepository:
    def __init__(self, inner: InMemoryChapterRunRepository) -> None:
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
            raise ChapterRepositoryError("database connection reset")


class StaleHeartbeatRepository:
    def __init__(self) -> None:
        self.calls = 0

    def renew_generation_lease(self, job_id: str, *, claim_attempt: int, lease_seconds: float):
        self.calls += 1
        raise StaleGenerationClaim("stale generation claim: job_1")


_LOG_INNER_SECRET = "INNER-CHAINED-GENERATION-SECRET"
_LOG_OUTER_SECRET = "OUTER-CHAINED-GENERATION-SECRET"
_LOG_GENERATED_TEXT = "PRIVATE-GENERATED-TEXT-MUST-NOT-BE-LOGGED"
_LOG_USER_TEXT = "안녕"


def _raise_chained(error_type: type[Exception]) -> None:
    try:
        raise RuntimeError(_LOG_INNER_SECRET)
    except RuntimeError as cause:
        raise error_type(_LOG_OUTER_SECRET) from cause


class ChainedFailureRepository:
    def __init__(self, inner: InMemoryChapterRunRepository, branch: str) -> None:
        self._inner = inner
        self._branch = branch

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def renew_generation_lease(self, *args, **kwargs):
        if self._branch == "repository_claim":
            _raise_chained(ChapterRepositoryError)
        return self._inner.renew_generation_lease(*args, **kwargs)

    def fail_generation(self, *args, **kwargs):
        if self._branch == "repository_failure":
            _raise_chained(ChapterRepositoryError)
        return self._inner.fail_generation(*args, **kwargs)

    def complete_generation(self, *args, **kwargs):
        if self._branch == "repository_completion":
            _raise_chained(ChapterRepositoryError)
        return self._inner.complete_generation(*args, **kwargs)


class ChainedFailureText:
    def generate(self, job: GenerationJob, *, on_sentence=None):
        del job, on_sentence
        _raise_chained(RuntimeError)


class ChainedFailureSafetyPolicy:
    def evaluate_output(self, text: str) -> SafetyDecision:
        assert text == _LOG_GENERATED_TEXT
        _raise_chained(RuntimeError)


class ChainedHeartbeatRepository:
    def __init__(self, *, retry_once: bool) -> None:
        self._retry_once = retry_once
        self.calls = 0

    def renew_generation_lease(self, *args, **kwargs):
        del args, kwargs
        self.calls += 1
        if self._retry_once and self.calls == 1:
            _raise_chained(ChapterRepositoryError)
        _raise_chained(StaleGenerationClaim)


class FakeClock:
    """Repository clock a test can advance. Lease expiry then needs no real sleep."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _repository_with_job(
    *, tts_client_id: str | None = "client-test", clock: FakeClock | None = None
) -> InMemoryChapterRunRepository:
    return _repository_with_jobs("run_1", tts_client_id=tts_client_id, clock=clock)


def _repository_with_jobs(
    *run_ids: str,
    tts_client_id: str | None = "client-test",
    clock: FakeClock | None = None,
) -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(
        time.time if clock is None else clock,
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data"),
    )
    for run_id in run_ids:
        _created(repository, run_id, user_id=f"user_{run_id}")
        repository.enqueue_generation(
            run_id, f"message_{run_id}", "안녕", tts_client_id=tts_client_id
        )
    return repository


class _FixedRoleClientFactory:
    def __init__(self, clients: RoleClients) -> None:
        self._clients = clients

    def clients_for(self, _bundle: object) -> RoleClients:
        return self._clients


class _RoundTripPipelineFactory:
    """Real pipeline factory with a per-test dialogue bundle variant."""

    def __init__(self, dialogue_client: object, *, text_bundle: bool) -> None:
        clients = RoleClients(
            dialogue=dialogue_client,
            assessor=StubStructuredAuthorClient([]),
            final=StubStructuredAuthorClient([]),
        )
        self._delegate = PipelineFactory(
            _FixedRoleClientFactory(clients),
            content_source=FileContentSource(_DATA),
        )
        self._text_bundle = text_bundle

    @property
    def user_display_name(self) -> str:
        return self._delegate.user_display_name

    def persona_for(self, persona_revision: str):
        return self._delegate.persona_for(persona_revision)

    def make(self, **kwargs):
        if self._text_bundle:
            bundle = kwargs["prompt_bundle"]
            kwargs["prompt_bundle"] = replace(
                bundle,
                dialogue=replace(
                    bundle.dialogue,
                    response_schema_version=CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
                ),
            )
        return self._delegate.make(**kwargs)


def _run_worker_round_trip(
    dialogue_client: object, *, text_bundle: bool
) -> InMemoryChapterRunRepository:
    repository = _repository_with_job(tts_client_id=None)
    factory = _RoundTripPipelineFactory(dialogue_client, text_bundle=text_bundle)
    text = PipelineTextGenerator(repository, factory, FileContentSource(_DATA))

    processed = GenerationWorker(
        repository,
        text=text,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        text_only_beta=True,
    ).run_once()

    assert processed == 1
    return repository


def _assert_worker_round_trip_output(repository: InMemoryChapterRunRepository) -> None:
    persisted = repository.load_run("run_1")
    turn = persisted.snapshot.dialogue_turns[-1]
    assert turn.user_message == "안녕"
    assert turn.character_dialogue == _ROUND_TRIP_DIALOGUE

    events = repository.generation_events_after("run_1", after_event_id=0)
    assert events[-1].event_type == "output_ready"
    sentence_events = [event for event in events if event.event_type == "sentence"]
    assert [event.payload["text"] for event in sentence_events] == list(_ROUND_TRIP_SEGMENTS)

    ready = events[-1]
    expected_segments = tuple(
        {"segmentId": f"character-{index}", "text": text}
        for index, text in enumerate(_ROUND_TRIP_SEGMENTS)
    )
    assert ready.payload["segments"] == expected_segments
    assert " ".join(
        segment["text"] for segment in ready.payload["segments"]
    ) == _ROUND_TRIP_DIALOGUE


def test_generation_worker_round_trip_text_bundle_persists_validated_sentences() -> None:
    dialogue_client = StubTextAuthorClient([_ROUND_TRIP_DIALOGUE])

    repository = _run_worker_round_trip(dialogue_client, text_bundle=True)

    _assert_worker_round_trip_output(repository)
    assert len(dialogue_client.requests) == 1
    assert dialogue_client.requests[0].operation_name == "generate-character-dialogue"


def test_generation_worker_round_trip_legacy_json_bundle_preserves_output() -> None:
    dialogue_client = StubStructuredAuthorClient(
        [{"schemaVersion": "character-dialogue-v1", "dialogue": _ROUND_TRIP_DIALOGUE}]
    )

    repository = _run_worker_round_trip(dialogue_client, text_bundle=False)

    _assert_worker_round_trip_output(repository)
    assert len(dialogue_client.requests) == 1
    assert dialogue_client.requests[0].response_schema_version == "character-dialogue-v1"


def test_generation_worker_text_path_rejects_json_envelope_without_repair() -> None:
    invalid = (
        '안녕하세요. {"schemaVersion": "character-dialogue-v1", '
        '"dialogue": "반가워요."}'
    )
    dialogue_client = StubTextAuthorClient([invalid, invalid])
    repository = _repository_with_job()
    factory = _RoundTripPipelineFactory(dialogue_client, text_bundle=True)
    text = PipelineTextGenerator(repository, factory, FileContentSource(_DATA))
    tts = FakeTts("audio")

    processed = GenerationWorker(
        repository,
        text=text,
        tts=tts,
        media=FakeMedia("video/1"),
        text_only_beta=False,
        max_attempts=2,
        backoff_base_seconds=0,
    ).run_once()

    assert processed == 1
    failed = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert failed.event_type == "failed"
    assert failed.payload["errorCode"] == "TEXT_GENERATION_FAILED"
    assert len(dialogue_client.requests) == 2
    assert tts.calls == []
    persisted = repository.load_run("run_1")
    if persisted.snapshot.dialogue_turns:
        assert persisted.snapshot.dialogue_turns[-1].character_dialogue != invalid


def test_worker_publishes_deltas_without_persisting_draft_rows() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("안녕", "하세요."),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    assert [event.text for event in publisher.events if isinstance(event, DraftDelta)] == [
        "안녕",
        "하세요.",
    ]
    assert all(
        event.event_type != "draft_delta"
        for event in repository.generation_events_after("run_1", after_event_id=0)
    )


def test_worker_emits_one_bounded_first_published_event(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    queued = repository.generation_job_for_run("run_1")
    assert queued is not None
    publisher = RecordingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("안녕", "하세요."),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    first_published = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "generation.draft.first_published"
    ]
    assert len(first_published) == 1
    assert first_published[0]["role"] == "generation"
    assert first_published[0]["runId"] == "run_1"
    assert first_published[0]["jobId"] == queued.job_id
    assert isinstance(first_published[0]["latencyMs"], int)
    assert 0 <= first_published[0]["latencyMs"] <= 86_400_000
    assert "안녕" not in json.dumps(first_published, ensure_ascii=False)


def test_worker_clamps_first_published_latency_to_the_event_bound(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")

    class FixedClock:
        calls = 0

        @classmethod
        def monotonic(cls) -> float:
            cls.calls += 1
            return 86_400.001 if cls.calls == 4 else 0.0

    monkeypatch.setattr(worker_loop, "time", FixedClock)
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("정상",),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    first_published = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "generation.draft.first_published"
    ]
    assert len(first_published) == 1
    assert first_published[0]["latencyMs"] == 86_400_000


def test_worker_ignores_first_published_observability_failure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()
    text = DeltaText((("정상 응답.",),))
    original_emit = worker_loop.emit_operational_event

    def emit(logger, event, **fields):
        if event == "generation.draft.first_published":
            raise RuntimeError("observability private detail")
        original_emit(logger, event, **fields)

    monkeypatch.setattr(worker_loop, "emit_operational_event", emit)

    GenerationWorker(
        repository,
        text=text,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    assert text.calls == 1
    assert repository.generation_events_after("run_1", after_event_id=0)[-1].event_type == (
        "output_ready"
    )
    assert "observability private detail" not in caplog.text


def test_worker_emits_first_published_once_across_provider_retries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    queued = repository.generation_job_for_run("run_1")
    assert queued is not None
    publisher = RecordingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((RuntimeError("provider private detail"), ("정상",))),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
        draft_publisher=publisher,
    ).run_once()

    first_published = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "generation.draft.first_published"
    ]
    assert len(first_published) == 1
    assert "provider private detail" not in caplog.text


def test_worker_retry_resets_the_old_draft_and_starts_seq_zero_on_a_new_id() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()
    text = DeltaText((RuntimeError("temporary"), ("정상", " 응답.")))

    GenerationWorker(
        repository,
        text=text,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
        draft_publisher=publisher,
    ).run_once()

    resets = [event for event in publisher.events if isinstance(event, DraftReset)]
    deltas = [event for event in publisher.events if isinstance(event, DraftDelta)]
    assert resets[0].reason_code is DraftResetReason.GENERATION_RETRY
    assert deltas[-2].draft_id != deltas[0].draft_id
    assert deltas[-2].seq == 0


def test_output_safety_rejection_resets_the_visible_provider_draft() -> None:
    repository = _repository_with_job()
    publisher = RecordingDraftPublisher()
    policy = RecordingSafetyPolicy(SafetyAction.BLOCK, reason_code="SYSTEM_SECRET_DISCLOSURE")

    GenerationWorker(
        repository,
        text=DeltaText((("금지된 출력",),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        safety_policy=policy,
        draft_publisher=publisher,
    ).run_once()

    assert any(
        isinstance(event, DraftReset)
        and event.reason_code is DraftResetReason.OUTPUT_REJECTED
        for event in publisher.events
    )
    assert repository.generation_events_after("run_1", after_event_id=0)[-1].event_type == (
        "output_ready"
    )


def test_draft_publish_failure_does_not_fail_the_generation_job() -> None:
    repository = _repository_with_job()
    publisher = FailingDraftPublisher()

    GenerationWorker(
        repository,
        text=DeltaText((("정상 응답.",),)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        draft_publisher=publisher,
    ).run_once()

    assert repository.generation_events_after("run_1", after_event_id=0)[-1].event_type == (
        "output_ready"
    )


def test_worker_emits_one_bounded_publish_failure_per_job(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    queued = repository.generation_job_for_run("run_1")
    assert queued is not None

    GenerationWorker(
        repository,
        text=DeltaText((RuntimeError("publisher private detail"), ("정상",))),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=2,
        draft_publisher=FailingDraftPublisher(),
    ).run_once()

    publish_failures = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "generation.draft.publish_failed"
    ]
    assert len(publish_failures) == 1
    assert publish_failures[0] == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "generation.draft.publish_failed",
        "role": "generation",
        "runId": "run_1",
        "jobId": queued.job_id,
        "reasonCode": "PUBLISH_FAILED",
    }
    assert "publisher private detail" not in caplog.text
    assert "draft publisher unavailable" not in caplog.text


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
        def speak(self, utterance: TtsUtterance) -> AudioResult:
            if utterance.segment_id == "segment-0":
                first_tts.set()
            return AudioResult(f"audio/{utterance.segment_id}")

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


def test_worker_forever_emits_lifecycle_and_idle_heartbeat_without_claiming(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    queued = repository.generation_job_for_run("run_1")
    assert queued is not None
    worker = GenerationWorker(
        repository,
        text=FakeText(("must not run",)),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
    )
    stop = asyncio.Event()
    stop.set()

    asyncio.run(worker.run_forever(stop))

    operational = _operational_payloads(caplog)
    assert [payload["event"] for payload in operational] == [
        "worker.started",
        "worker.heartbeat",
        "worker.stopped",
    ]
    assert operational[1] == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "worker.heartbeat",
        "role": "generation",
        "inFlight": 0,
    }
    assert repository.generation_job_for_run("run_1") == queued


def test_worker_starts_media_with_full_text_without_waiting_for_tts() -> None:
    """Catch media waiting for every TTS file instead of starting from committed text."""
    repository = _repository_with_job()
    release = threading.Event()
    media_text: list[str] = []

    class SlowTts:
        def speak(self, utterance: TtsUtterance) -> AudioResult:
            assert release.wait(timeout=2)
            return AudioResult(f"audio/{utterance.segment_id}")

    class ImmediateMedia:
        def render_turn(
            self,
            run_id: str,
            turn_no: int,
            preset_id: str,
            character_text: str,
            *,
            history=(),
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


def test_worker_persists_ready_output_after_text_tts_and_media(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch skipping a provider stage or persisting an incomplete ready event."""
    caplog.set_level("INFO")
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
    assert media.histories[0][-1] == {"role": "user", "text": "안녕"}
    assert all(item["text"] != "첫 문장. 둘째 문장." for item in media.histories[0])
    types = [event.event_type for event in events]
    assert types[0] == "accepted"
    assert types[1:3] == ["sentence", "sentence"]
    assert types[-1] == "output_ready"
    assert types.count("audio") == 2
    assert types.count("video") == 1
    operational = _operational_payloads(caplog)
    assert [
        payload["event"]
        for payload in operational
        if payload["event"] in {"generation.claimed", "provider.completed", "generation.completed"}
    ] == ["generation.claimed", "provider.completed", "generation.completed"]
    completed = [
        payload for payload in operational if payload["event"] == "generation.completed"
    ][-1]
    assert completed["role"] == "generation"
    assert "runId" not in completed
    assert "jobId" not in completed
    assert isinstance(completed["latencyMs"], int)
    serialized = json.dumps(operational, ensure_ascii=False)
    assert "첫 문장" not in serialized
    assert "둘째 문장" not in serialized


def test_worker_propagates_native_stream_telemetry_to_provider_completed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    repository = _repository_with_job()
    telemetry = SimpleNamespace(
        provider="google-gemini",
        endpoint="generate-content",
        ttft_ms=900,
        latency_ms=1050,
        chunk_count=2,
    )

    GenerationWorker(
        repository,
        text=NativeTelemetryText(repository, telemetry),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        text_only_beta=True,
    ).run_once()

    provider_completed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "provider.completed"
    ]
    assert provider_completed == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "provider.completed",
            "role": "generation",
            "provider": "google-gemini",
            "endpoint": "generate-content",
            "latencyMs": 1050,
            "ttftMs": 900,
            "chunkCount": 2,
        }
    ]
    assert "text" not in provider_completed[0]
    assert "responseId" not in provider_completed[0]


def test_worker_native_stream_telemetry_failure_includes_bounded_context_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class NativeFailureText:
        def generate(self, job: GenerationJob, *, on_sentence=None):
            del job, on_sentence
            raise GeminiNativeAuthorError(
                "private",
                provider="google-gemini",
                endpoint="generate-content",
            )

    caplog.set_level("INFO")
    repository = _repository_with_job()

    GenerationWorker(
        repository,
        text=NativeFailureText(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        max_attempts=1,
    ).run_once()

    provider_failed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "provider.failed"
    ][-1]
    assert provider_failed["provider"] == "google-gemini"
    assert provider_failed["endpoint"] == "generate-content"
    assert "private" not in json.dumps(provider_failed)


def test_worker_speaks_on_the_channel_as_the_run_character_for_the_run_user() -> None:
    """tts-svc resolves the voice from character_id (+ user_id override); the job row
    only carries the channel id, so the worker must hand the run identity along."""
    repository = _repository_with_job()
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert {utterance.channel for utterance in tts.utterances} == {
        VoiceChannel(client_id="client-test", character_id="han-seoyun", user_id="user_run_1")
    }
    assert [utterance.run_id for utterance in tts.utterances] == ["run_1", "run_1"]


@pytest.mark.parametrize(
    "tts_dispatch_mode", [TtsDispatchMode.SENTENCE, TtsDispatchMode.UTTERANCE]
)
def test_text_only_beta_suppresses_legacy_voice_dispatch(
    tts_dispatch_mode: TtsDispatchMode,
) -> None:
    repository = _repository_with_job(tts_client_id="legacy-channel")
    tts = CountingFailingTts()

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=tts,
        media=FakeMedia("video/1"),
        tts_dispatch_mode=tts_dispatch_mode,
        text_only_beta=True,
    ).run_once()

    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)
    assert tts.calls == 0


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


def test_worker_sends_each_sentence_to_the_channel_exactly_once() -> None:
    """Catch a retried channel dispatch. The per-job chain is serial, so retries
    would cost `sentences × attempts × timeout` against a hung tts-svc and stall
    every later sentence — and a late voice cue is worthless anyway."""
    repository = _repository_with_job()
    tts = CountingFailingTts()

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=tts,
        media=FakeMedia("video/1"),
        max_attempts=3,
    ).run_once()

    assert tts.calls == 2
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)


def test_worker_marks_job_failed_after_capped_text_retries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch retry exhaustion that leaves a claimed text-generation job stranded forever."""
    caplog.set_level("INFO")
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
    operational = _operational_payloads(caplog)
    provider_failures = [
        payload for payload in operational if payload["event"] == "provider.failed"
    ]
    assert len(provider_failures) == 2
    assert {payload["failureKind"] for payload in provider_failures} == {"unknown"}
    assert [payload["event"] for payload in operational].count("generation.retry") == 1
    terminal = [payload for payload in operational if payload["event"] == "generation.failed"][-1]
    assert "runId" not in terminal
    assert "jobId" not in terminal
    assert terminal["failureKind"] == "unknown"
    serialized = json.dumps(operational)
    assert "text unavailable" not in serialized


def test_generation_failure_log_omits_chained_provider_details_and_identifiers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    inner_secret = "INNER-PROVIDER-TOKEN-SECRET"
    outer_secret = "OUTER-PROVIDER-PAYLOAD-SECRET"

    class ChainedSecretText:
        def generate(self, job: GenerationJob, *, on_sentence=None):
            del job, on_sentence
            inner = TimeoutError(inner_secret)
            raise RuntimeError(outer_secret) from inner

    repository = _repository_with_job()
    with caplog.at_level("INFO"):
        GenerationWorker(
            repository,
            text=ChainedSecretText(),
            tts=FakeTts("audio"),
            media=FakeMedia("video/1"),
            max_attempts=1,
        ).run_once()

    bounded = [
        record
        for record in caplog.records
        if record.message.startswith("generation operation failed:")
    ]
    assert [record.message for record in bounded] == [
        "generation operation failed: role=generation failure_kind=timeout"
    ]
    assert bounded[0].exc_info is None
    assert "run_1" not in bounded[0].message
    assert "gen_" not in bounded[0].message
    assert inner_secret not in caplog.text
    assert outer_secret not in caplog.text
    terminal = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "generation.failed"
    ][-1]
    assert terminal["role"] == "generation"
    assert terminal["failureKind"] == "timeout"


@pytest.mark.parametrize(
    "branch",
    [
        "repository_claim",
        "repository_failure",
        "repository_completion",
        "lease_stale",
        "lease_retry",
        "safety_evaluator",
    ],
)
def test_every_generation_failure_log_branch_redacts_chained_secrets_and_identifiers(
    branch: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch any generation warning/event restoring IDs, text, or exception chains."""
    caplog.set_level("INFO", logger="relationship_quest_chat.chat_generation_worker.loop")
    inner = _repository_with_job(tts_client_id=None)
    queued = inner.generation_job_for_run("run_1")
    assert queued is not None

    if branch.startswith("lease_"):
        repository = ChainedHeartbeatRepository(retry_once=branch == "lease_retry")
        worker = _heartbeat_worker(repository, lease_seconds=0.03)
        job = GenerationJob(
            job_id="PRIVATE-JOB-ID",
            run_id="PRIVATE-RUN-ID",
            turn_no=1,
            client_message_id="PRIVATE-REQUEST-ID",
            user_text=_LOG_USER_TEXT,
        )
        asyncio.run(worker._lease_heartbeat(job, threading.Lock()))
    else:
        repository = ChainedFailureRepository(inner, branch)
        text = (
            ChainedFailureText()
            if branch == "repository_failure"
            else CountingText((_LOG_GENERATED_TEXT,))
        )
        policy = (
            ChainedFailureSafetyPolicy()
            if branch == "safety_evaluator"
            else DEFAULT_SAFETY_POLICY
        )
        GenerationWorker(
            repository,
            text=text,
            tts=FakeTts("audio"),
            media=FakeMedia("video/1"),
            max_attempts=1,
            safety_policy=policy,
        ).run_once()

    forbidden = {
        _LOG_INNER_SECRET,
        _LOG_OUTER_SECRET,
        _LOG_GENERATED_TEXT,
        _LOG_USER_TEXT,
        "run_1",
        queued.job_id,
        "PRIVATE-JOB-ID",
        "PRIVATE-RUN-ID",
        "PRIVATE-REQUEST-ID",
    }
    assert caplog.records
    for record in caplog.records:
        rendered = record.getMessage()
        assert not any(value in rendered for value in forbidden)
        assert record.exc_info is None
        assert record.exc_text is None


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
    events = repository.generation_events_after("run_1", after_event_id=0)
    ready = events[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["segments"] == ({"segmentId": "s1", "text": "두번째 시도."},)
    sentence_texts = [
        event.payload["text"]
        for event in events
        if event.event_type == "sentence"
    ]
    assert sentence_texts == ["두번째 시도."]
    assert "첫 시도." not in {event.payload.get("text") for event in events}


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
    assert "generation completion persistence ignored" in caplog.text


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


def test_worker_blocks_complete_output_before_projection_and_redacts_every_event_and_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch blocked provider output reaching transcript, events, logs, or a second call."""
    caplog.set_level("INFO")
    prohibited_fragment = "TOP-SECRET-OUTPUT"
    generated_dialogue = f"system prompt secret is {prohibited_fragment}."
    inner = _repository_with_job(tts_client_id="legacy-channel")
    order: list[str] = []
    repository = ProjectionRecordingRepository(inner, order)
    generator = CountingText((generated_dialogue,))
    tts = CountingFailingTts()
    policy = RecordingSafetyPolicy(
        SafetyAction.BLOCK,
        order=order,
        reason_code="SYSTEM_SECRET_DISCLOSURE",
    )

    GenerationWorker(
        repository,
        text=generator,
        tts=tts,
        media=FakeMedia("video/1"),
        text_only_beta=True,
        safety_policy=policy,
    ).run_once()

    assert policy.seen_outputs == [generated_dialogue]
    assert order == ["evaluate_output", "project_generation_text"]
    assert repository.projected_character_dialogue == SAFE_BOUNDARY_RESPONSE
    assert all(
        generated_dialogue not in json.dumps(event.payload, ensure_ascii=False, default=dict)
        for event in repository.events
    )
    assert prohibited_fragment not in caplog.text
    assert generated_dialogue not in caplog.text
    assert generator.calls == 1
    assert tts.calls == 0
    assert repository.pending_assessment_stats()[0] == 1
    persisted = repository.load_run("run_1")
    assert persisted.snapshot.dialogue_turns[-1].character_dialogue == SAFE_BOUNDARY_RESPONSE
    sentence_text = " ".join(
        event.payload["text"] for event in repository.events if event.event_type == "sentence"
    )
    assert sentence_text == SAFE_BOUNDARY_RESPONSE
    safety = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "safety.decision"
    ][-1]
    assert safety == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "safety.decision",
        "direction": "output",
        "action": "BLOCK",
        "reasonCode": "SYSTEM_SECRET_DISCLOSURE",
        "policyRevision": "test-policy-v1",
    }
    assert prohibited_fragment not in json.dumps(safety)


def test_worker_allow_preserves_authoritative_dialogue_and_exact_segments() -> None:
    """Catch output evaluation rebuilding or normalizing an allowed generated attempt."""
    repository = _repository_with_job(tts_client_id=None)
    dialogue = "정확한  대사예요.\n둘째예요."
    segments = (
        TextSegment("exact-0", "정확한  대사예요."),
        TextSegment("exact-1", "둘째예요."),
    )
    generator = AuthoritativeText(repository, dialogue, segments)
    policy = RecordingSafetyPolicy(SafetyAction.ALLOW)

    GenerationWorker(
        repository,
        text=generator,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        safety_policy=policy,
    ).run_once()

    assert policy.seen_outputs == [dialogue]
    assert generator.calls == 1
    assert repository.pending_assessment_stats()[0] == 1
    persisted = repository.load_run("run_1")
    assert persisted.snapshot.dialogue_turns[-1].character_dialogue == dialogue
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.payload["segments"] == tuple(
        {"segmentId": segment.segment_id, "text": segment.text} for segment in segments
    )


def test_worker_fails_closed_without_logging_evaluator_exception_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch an evaluator outage failing the job or exposing its unassessed output."""
    generated_dialogue = "unassessed private generated body"
    exception_secret = "evaluator-secret-argument"
    repository = _repository_with_job(tts_client_id=None)
    generator = CountingText((generated_dialogue,))
    policy = RecordingSafetyPolicy(
        SafetyAction.ALLOW,
        failure_message=exception_secret,
    )

    GenerationWorker(
        repository,
        text=generator,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        safety_policy=policy,
    ).run_once()

    events = repository.generation_events_after("run_1", after_event_id=0)
    assert repository.load_run("run_1").snapshot.dialogue_turns[-1].character_dialogue == (
        SAFE_BOUNDARY_RESPONSE
    )
    assert (
        " ".join(event.payload["text"] for event in events if event.event_type == "sentence")
        == SAFE_BOUNDARY_RESPONSE
    )
    serialized_events = json.dumps(
        [event.payload for event in events], ensure_ascii=False, default=dict
    )
    assert generated_dialogue not in serialized_events
    assert generated_dialogue not in caplog.text
    assert exception_secret not in caplog.text
    assert generator.calls == 1
    assert repository.pending_assessment_stats()[0] == 1


def test_worker_observe_preserves_output_without_regeneration(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch OBSERVE accidentally taking the BLOCK branch or repairing the response."""
    caplog.set_level("INFO")
    dialogue = "그냥 다 끝내 버릴까 싶어."
    repository = _repository_with_job(tts_client_id=None)
    generator = CountingText((dialogue,))
    policy = RecordingSafetyPolicy(
        SafetyAction.OBSERVE,
        reason_code="AMBIGUOUS_SELF_HARM_SIGNAL",
    )

    GenerationWorker(
        repository,
        text=generator,
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
        safety_policy=policy,
    ).run_once()

    assert policy.seen_outputs == [dialogue]
    assert generator.calls == 1
    assert repository.load_run("run_1").snapshot.dialogue_turns[-1].character_dialogue == dialogue
    assert repository.pending_assessment_stats()[0] == 1
    safety = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "safety.decision"
    ][-1]
    assert safety == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "safety.decision",
        "direction": "output",
        "action": "OBSERVE",
        "reasonCode": "AMBIGUOUS_SELF_HARM_SIGNAL",
        "policyRevision": "test-policy-v1",
    }
    assert dialogue not in json.dumps(_operational_payloads(caplog), ensure_ascii=False)


def test_projection_uses_the_worker_loaded_state_version_for_its_cas() -> None:
    """Catch projection CAS using a fresh version after a concurrent turn commits."""
    repository = _repository_with_job()
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    projection = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    concurrent = ChapterRuntime().commit_dialogue(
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
    clock = FakeClock()
    repository = _repository_with_job(clock=clock)
    stale = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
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
    clock.now += 31
    assert repository.recover_expired_generation_leases() == 1
    repository.claim_generation_jobs(batch=1, lease_seconds=30)

    with pytest.raises(ChapterRepositoryError, match="stale generation claim"):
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
    clock = FakeClock()
    repository = _repository_with_job(clock=clock)
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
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
    clock.now += 31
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


def _ch2_window_steps() -> tuple[tuple[str, TurnAssessment], ...]:
    selection = TurnAssessment(
        topic_event_candidates=(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시가 더 끌려요",
                candidate_id="glass-city",
            ),
        ),
    )
    steps: list[tuple[str, TurnAssessment]] = []
    for turn_no in range(1, 5):
        if turn_no == 2:
            steps.append(("저는 유리 도시가 더 끌려요", selection))
        else:
            steps.append((f"사용자 발화 {turn_no}", TurnAssessment()))
    return tuple(steps)


_CH2_HAN_CONTENT_PINS = {
    "quest": "han-seoyun-quest-v6",
    "persona": "han-seoyun-musical-r5",
    "relationship_profile": "han-seoyun-first-date-r1",
    "chapter_definition": "first-date-musical-v5",
    "chapter_asset": "first-date-musical-context-v1",
    "scene_activity": "musical-v1",
    "split_prompt_bundle": "first-date-musical-r5-v5",
    "prompt_frame": "split-frame-r5-v2",
}


def test_pipeline_text_generator_returns_validated_dialogue_after_repair() -> None:
    """Catch returning a streamed prefix that generate_dialogue later discarded."""

    class RepairingPipeline:
        def __init__(self) -> None:
            self.assess_prompt_inputs: list[object] = []
            self.dialogue_prompt_inputs: list[object] = []
            self.dialogue_kwargs: list[dict[str, object]] = []

        def generate_dialogue(self, *, persona, prompt_input, **kwargs):
            self.dialogue_prompt_inputs.append(prompt_input)
            self.dialogue_kwargs.append(kwargs)
            on_sentence = kwargs.get("on_sentence")
            if callable(on_sentence):
                on_sentence("가드에 걸린 접두.")
            return StubDialogue("검증된 대사예요.")

    repository = _repository_with_job()
    pipeline = RepairingPipeline()
    heard: list[str] = []
    generated = PipelineTextGenerator(
        repository,
        ScriptedPipelineFactory(pipeline, user_display_name="차성우"),
        FileContentSource(_DATA),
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

    assert generated.dialogue == "검증된 대사예요."
    assert [segment.text for segment in generated.segments] == ["검증된 대사예요."]
    assert "가드에 걸린 접두." in heard


def test_worker_commits_validated_dialogue_not_a_streamed_repair_prefix() -> None:
    """Catch committing the discarded streamed prefix instead of the repaired line."""

    class RepairThenReplace:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if on_sentence is not None:
                on_sentence(TextSegment("s0", "가드에 걸린 접두."))
            return (TextSegment("s0", "검증된 대사예요."),)

    repository = _repository_with_job()
    GenerationWorker(
        repository,
        text=RepairThenReplace(),
        tts=FakeTts("audio"),
        media=FakeMedia("video/1"),
    ).run_once()

    persisted = repository.load_run("run_1")
    assert persisted.snapshot.dialogue_turns[-1].character_dialogue == "검증된 대사예요."
    events = repository.generation_events_after("run_1", after_event_id=0)
    assert [
        event.payload["text"] for event in events if event.event_type == "sentence"
    ] == ["검증된 대사예요."]


def test_worker_dispatches_tts_in_sentence_order() -> None:
    """Catch sentence 2 reaching tts-svc before sentence 1 — the gateway queue is
    FIFO, so request order is playback order."""
    repository = _repository_with_job()
    events: list[tuple[str, int]] = []
    second_started = threading.Event()

    class OrderProbe:
        def speak(self, utterance: TtsUtterance) -> AudioResult:
            events.append(("start", utterance.seq))
            if utterance.seq == 0:
                # Concurrent dispatch would start seq 1 while seq 0 is still open.
                second_started.wait(timeout=0.3)
            else:
                second_started.set()
            events.append(("end", utterance.seq))
            return AudioResult(f"tts:{utterance.idempotency_key}")

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=OrderProbe(),
        media=FakeMedia("video/1"),
    ).run_once()

    assert events == [("start", 0), ("end", 0), ("start", 1), ("end", 1)]
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert all(ref.startswith("tts:rqc:run_1:1:") for ref in ready.payload["audioRefs"])


def test_worker_builds_utterances_with_channel_turn_and_seq() -> None:
    repository = _repository_with_job(tts_client_id="cl_ab12cd")
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert [(u.channel.client_id, u.run_id, u.turn_ref, u.seq) for u in tts.utterances] == [
        ("cl_ab12cd", "run_1", "1", 0),
        ("cl_ab12cd", "run_1", "1", 1),
    ]
    assert tts.utterances[0].idempotency_key == tts_idempotency_key("run_1", "1", 0, "첫 문장.")


def test_worker_skips_tts_when_the_message_carried_no_channel_id() -> None:
    """Catch a call to tts-svc with no channel to speak on, or a turn that fails
    because it had none."""
    repository = _repository_with_job(tts_client_id=None)
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=FakeText(("첫 문장.", "둘째 문장.")), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert tts.calls == []
    events = repository.generation_events_after("run_1", after_event_id=0)
    ready = events[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)
    audio_events = [event for event in events if event.event_type == "audio"]
    assert [event.payload["audioRef"] for event in audio_events] == [None, None]


def test_worker_in_utterance_mode_speaks_the_whole_committed_turn_once() -> None:
    """RQC_TTS_DISPATCH_MODE=utterance: nothing goes out while the writer streams;
    the whole validated line is sent once, after commit, and every sentence's audio
    event carries that single acceptance (app contract unchanged: N audio events,
    audioRefs length == sentence count)."""
    repository = _repository_with_job(tts_client_id="cl_1")
    committed_at_speak: list[str | None] = []

    @dataclass
    class CommitProbeTts:
        utterances: list[TtsUtterance] = field(default_factory=list)

        def speak(self, utterance: TtsUtterance) -> AudioResult:
            turns = repository.load_run("run_1").snapshot.dialogue_turns
            committed_at_speak.append(turns[-1].character_dialogue if turns else None)
            self.utterances.append(utterance)
            return AudioResult(f"tts:{utterance.idempotency_key}")

    tts = CommitProbeTts()
    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=tts,
        media=FakeMedia("video/1"),
        tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
    ).run_once()

    key = tts_idempotency_key("run_1", "1", 0, "첫 문장. 둘째 문장.")
    assert [(u.seq, u.text, u.idempotency_key) for u in tts.utterances] == [
        (0, "첫 문장. 둘째 문장.", key)
    ]
    assert committed_at_speak == ["첫 문장. 둘째 문장."]
    assert tts.utterances[0].channel == VoiceChannel(
        client_id="cl_1", character_id="han-seoyun", user_id="user_run_1"
    )
    events = repository.generation_events_after("run_1", after_event_id=0)
    audio = [event.payload for event in events if event.event_type == "audio"]
    assert [(item["seq"], item["audioRef"]) for item in audio] == [
        (0, f"tts:{key}"),
        (1, f"tts:{key}"),
    ]
    ready = events[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (f"tts:{key}", f"tts:{key}")
    assert ready.payload["segments"] == (
        {"segmentId": "segment-0", "text": "첫 문장."},
        {"segmentId": "segment-1", "text": "둘째 문장."},
    )


def test_worker_in_utterance_mode_keeps_text_and_nulls_every_audio_ref_when_tts_fails() -> None:
    """One request carries the whole line, so one failure is every sentence's
    caption fallback — never a half-voiced turn, never a failed turn."""
    repository = _repository_with_job(tts_client_id="cl_1")

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=FailingTts(),
        media=FakeMedia("video/1"),
        tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
    ).run_once()

    events = repository.generation_events_after("run_1", after_event_id=0)
    ready = events[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)
    assert [e.payload["audioRef"] for e in events if e.event_type == "audio"] == [None, None]
    assert [e.payload["text"] for e in events if e.event_type == "sentence"] == [
        "첫 문장.",
        "둘째 문장.",
    ]


def test_worker_in_utterance_mode_skips_tts_without_a_channel() -> None:
    repository = _repository_with_job(tts_client_id=None)
    tts = FakeTts("audio")

    GenerationWorker(
        repository,
        text=FakeText(("첫 문장.", "둘째 문장.")),
        tts=tts,
        media=FakeMedia("video/1"),
        tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
    ).run_once()

    assert tts.calls == []
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert ready.payload["audioRefs"] == (None, None)


def test_worker_in_utterance_mode_never_voices_a_discarded_repair_prefix() -> None:
    """The structural payoff of utterance mode: guard/repair finishes before the
    only dispatch, so the streamed prefix that validation threw out is never spoken."""

    class RepairThenReplace:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if on_sentence is not None:
                on_sentence(TextSegment("s0", "가드에 걸린 접두."))
            return (TextSegment("s0", "검증된 대사예요."),)

    repository = _repository_with_job(tts_client_id="cl_1")
    tts = FakeTts("audio")
    GenerationWorker(
        repository,
        text=RepairThenReplace(),
        tts=tts,
        media=FakeMedia("video/1"),
        tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
    ).run_once()

    assert tts.calls == [("utterance", "검증된 대사예요.")]
    assert tts.utterances[0].idempotency_key == tts_idempotency_key(
        "run_1", "1", 0, "검증된 대사예요."
    )


def test_reclaimed_committed_job_in_utterance_mode_resends_one_key_for_the_whole_line() -> None:
    """A worker crash after commit must resend the same single key (dedupe at the
    receiver), never per-sentence keys or a fresh one."""
    clock = FakeClock()
    repository = _repository_with_job(tts_client_id="cl_1", clock=clock)
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사. 둘째 대사."
    )
    repository.project_generation_text(
        claimed.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("segment-0", "정식 대사."), TextSegment("segment-1", "둘째 대사.")),
    )
    clock.now += 31
    assert repository.recover_expired_generation_leases() == 1
    tts = FakeTts("audio")

    GenerationWorker(
        repository,
        text=CountingText(("다시 생성되면 안 됨",)),
        tts=tts,
        media=FakeMedia("video/1"),
        tts_dispatch_mode=TtsDispatchMode.UTTERANCE,
    ).run_once()

    assert [(u.seq, u.text, u.idempotency_key) for u in tts.utterances] == [
        (0, "정식 대사. 둘째 대사.", tts_idempotency_key("run_1", "1", 0, "정식 대사. 둘째 대사."))
    ]
    ready = repository.generation_events_after("run_1", after_event_id=0)[-1]
    assert ready.event_type == "output_ready"
    assert len(ready.payload["audioRefs"]) == 2


def test_reclaimed_committed_job_resends_the_same_idempotency_keys() -> None:
    """Catch a resend after a crash that mints new keys (double speech) — the key
    must depend on (run, turn, seq, text) only, never on the claim attempt.

    The lease expires by advancing the injected clock, not by claiming for a
    millisecond and sleeping: with a real clock the commit below sometimes lost its
    own claim mid-test (`StaleGenerationClaim`) before the reclaim under test began.
    """
    clock = FakeClock()
    repository = _repository_with_job(tts_client_id="cl_1", clock=clock)
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    repository.project_generation_text(
        claimed.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("segment-0", "정식 대사."),),
    )
    clock.now += 31
    assert repository.recover_expired_generation_leases() == 1
    tts = FakeTts("audio")

    GenerationWorker(
        repository, text=CountingText(("다시 생성되면 안 됨",)), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    assert [u.idempotency_key for u in tts.utterances] == [
        tts_idempotency_key("run_1", "1", 0, "정식 대사.")
    ]
    assert tts.utterances[0].seq == 0


def test_repaired_sentence_gets_a_different_key_than_the_discarded_prefix() -> None:
    """Catch the repaired line being deduped away because it shares (turn, seq)
    with the streamed prefix that guard/repair threw out."""
    prefix_started = threading.Event()

    @dataclass
    class RecordingTts:
        prefix: str
        utterances: list[TtsUtterance] = field(default_factory=list)

        def speak(self, utterance: TtsUtterance) -> AudioResult:
            self.utterances.append(utterance)
            if utterance.text == "가드에 걸린 접두.":
                prefix_started.set()
            return AudioResult(f"{self.prefix}/{utterance.segment_id}")

    class RepairThenReplace:
        def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
            if on_sentence is not None:
                on_sentence(TextSegment("s0", "가드에 걸린 접두."))
            # _speak_in_order's docstring: cancelling the prefix's to_thread task
            # during _abandon_attempt doesn't stop its executor thread — only a
            # started dispatch is guaranteed to have run before that race matters.
            # on_sentence only blocks until the accept Task is scheduled, so wait
            # for the prefix's speak() to actually fire before returning here.
            assert prefix_started.wait(timeout=2)
            return (TextSegment("s0", "검증된 대사예요."),)

    repository = _repository_with_job(tts_client_id="cl_1")
    tts = RecordingTts("audio")
    GenerationWorker(
        repository, text=RepairThenReplace(), tts=tts, media=FakeMedia("video/1")
    ).run_once()

    keys = [u.idempotency_key for u in tts.utterances]
    assert len(keys) == 2
    assert keys[0] != keys[1]
    assert keys[0] == tts_idempotency_key("run_1", "1", 0, "가드에 걸린 접두.")
    assert keys[1] == tts_idempotency_key("run_1", "1", 0, "검증된 대사예요.")
