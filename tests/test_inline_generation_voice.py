"""tests/test_inline_generation_voice.py — inline 커밋 직후 발화 규약."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.application.safety import DEFAULT_SAFETY_POLICY
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.turn_output import character_text_segments
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance
from tests.test_split_run_repository_contract import _created

_DATA = Path(__file__).resolve().parents[1] / "data"


class _Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _Lease:
    async def release(self):
        pass


class _Capacity:
    async def acquire(self):
        return _Lease()


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.utterances.append(utterance)
        return AudioResult(f"audio/{utterance.segment_id}")


class _FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")


class _OpeningText:
    def __init__(self, repository: InMemoryChapterRunRepository) -> None:
        self.repository = repository

    async def stream_opening(self, job):
        persisted = self.repository.load_run(job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments("생성된 오프닝 문장."),
            dialogue="생성된 오프닝 문장.",
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


def _repository() -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    _created(repository, "run-voice-inline")
    return repository


def _service(repository, tts, **overrides) -> InlineGenerationService:
    kwargs = dict(
        text=_OpeningText(repository),
        capacity=_Capacity(),
        calls=_Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
        safety_policy=DEFAULT_SAFETY_POLICY,
        generated_session_opening_enabled=True,
        tts=tts,
    )
    kwargs.update(overrides)
    return InlineGenerationService(repository, **kwargs)


async def _drain(session) -> list[str]:
    return [event.event for event in [e async for e in session.events()] if event.event]


async def _settle(service) -> None:
    await asyncio.gather(*service._speech_tasks, return_exceptions=True)


def test_fresh_opening_commit_dispatches_voice_and_yields_output_ready_first() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        assert events[-1] == "output_ready"
        await _settle(service)
        assert [u.turn_ref for u in tts.utterances] == ["0"]
        assert tts.utterances[0].channel.client_id == "client-1"
        assert tts.utterances[0].channel.voice_set == "1-ai"

    asyncio.run(scenario())


def test_terminal_replay_does_not_dispatch_again() -> None:
    async def scenario():
        tts = _RecordingTts()
        repository = _repository()
        service = _service(repository, tts)
        first = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        await _drain(first)
        await _settle(service)
        replay = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(replay)
        await _settle(service)
        assert events[-1] == "output_ready"
        assert len(tts.utterances) == 1

    asyncio.run(scenario())


def test_text_only_beta_and_missing_client_never_dispatch() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts, text_only_beta=True)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        await _drain(session)
        await _settle(service)
        assert tts.utterances == []

        quiet = _RecordingTts()
        service_no_client = _service(_repository(), quiet)
        session = await service_no_client.open_opening(
            "run-voice-inline", "open-2", tts_client_id=None
        )
        await _drain(session)
        await _settle(service_no_client)
        assert quiet.utterances == []

    asyncio.run(scenario())


def test_tts_failure_never_disturbs_output_ready() -> None:
    async def scenario():
        service = _service(_repository(), _FailingTts())
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        await _settle(service)
        assert events[-1] == "output_ready"

    asyncio.run(scenario())


def test_expired_live_channel_ttl_skips_dispatch() -> None:
    async def scenario():
        tts = _RecordingTts()
        service = _service(_repository(), tts, voice_live_channel_ttl_seconds=0.0)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        session._opened_at -= 1.0
        events = await _drain(session)
        await _settle(service)
        assert events[-1] == "output_ready"
        assert tts.utterances == []

    asyncio.run(scenario())

