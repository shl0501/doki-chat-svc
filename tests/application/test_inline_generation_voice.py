"""tests/test_inline_generation_voice.py — inline 커밋 직후 발화 규약."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.application.safety import DEFAULT_SAFETY_POLICY
from relationship_quest_chat.domain.prompting.modular_frames import render_fixed_persona
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV6
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.ports.turn_output import EmotionContext
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    start_kwargs,
)
from tests.support.inline_fakes import Calls, Capacity, OpeningText
from tests.support.paths import DATA_DIR
from tests.support.role_clients import run_content as active_run_content
from tests.support.run_scenarios import created_run, new_contract_run
from tests.support.tts_fakes import FailingTts, RecordingTts

_DATA = DATA_DIR
_PINNED_OPENING = "여기 처음 와봐.\n오래 기다렸어?"


def _repository() -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    created_run(repository, "run-voice-inline")
    return repository


def _pinned_repository(run_id: str = "run-voice-pinned") -> InMemoryChapterRunRepository:
    """저작 첫 마디를 pin 한 run — 생성 시도 없이 output_ready 하나로 끝나는 turn 0."""
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    snapshot = ChapterRuntime().start(run_id, opening_dialogue=_PINNED_OPENING, **start_kwargs())
    repository.create_run(new_contract_run(run_id), initial_snapshot=snapshot)
    return repository


def _service(repository, tts, **overrides) -> InlineGenerationService:
    kwargs = dict(
        text=OpeningText(repository, "생성된 오프닝 문장."),
        capacity=Capacity(),
        calls=Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
        safety_policy=DEFAULT_SAFETY_POLICY,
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
        tts = RecordingTts()
        service = _service(_repository(), tts)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        assert events[-1] == "output_ready"
        await _settle(service)
        assert [u.turn_ref for u in tts.utterances] == ["0"]
        assert tts.utterances[0].channel.client_id == "client-1"
        assert tts.utterances[0].channel.voice_id == "1-ai"

    asyncio.run(scenario())


def test_terminal_replay_does_not_dispatch_again() -> None:
    async def scenario():
        tts = RecordingTts()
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
        tts = RecordingTts()
        service = _service(_repository(), tts, text_only_beta=True)
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        await _drain(session)
        await _settle(service)
        assert tts.utterances == []

        quiet = RecordingTts()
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
        service = _service(_repository(), FailingTts())
        session = await service.open_opening(
            "run-voice-inline", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        await _settle(service)
        assert events[-1] == "output_ready"

    asyncio.run(scenario())


def test_expired_live_channel_ttl_skips_dispatch() -> None:
    async def scenario():
        tts = RecordingTts()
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




def _active_pinned_repository(run_id: str = "run-voice-active") -> InMemoryChapterRunRepository:
    """활성 캐릭터(persona v6·frame v40) 위에 저작 첫 마디를 pin 한 run."""
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(_DATA))
    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    snapshot = ChapterRuntime().start(
        run_id,
        opening_dialogue=_PINNED_OPENING,
        contract=content.contract,
        assets=content.assets,
        initial_state=RelationshipState(stage=content.contract.entry_stage),
    )
    # 계약 fixture 릴리스에는 활성 캐릭터가 없다 — 저장소 data/ 를 컴파일한 번들을 pin 한다.
    new_run = replace(
        new_contract_run(run_id),
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        content=active_run_content(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID),
    )
    repository.create_run(new_run, initial_snapshot=snapshot)
    return repository


def test_utterance_carries_the_persona_rendered_with_the_pinned_frame(caplog) -> None:
    """감정 맥락의 캐릭터 글은 run 이 pin 한 frame 으로 그린 persona 다 — writer 가 보는 글과 같다.

    활성 persona 는 v6 라 기본 frame(v5 섹션만)으로는 못 그린다. 서빙 경로가 기본 frame 으로
    되돌아가면 이 테스트가 None 과 ERROR 로그로 잡는다.
    """

    async def scenario():
        tts = RecordingTts()
        repository = _active_pinned_repository()
        service = _service(repository, tts, tts_dispatch_mode="utterance")
        session = await service.open_opening(
            "run-voice-active", "open-1", tts_client_id="client-1"
        )
        assert await _drain(session) == ["output_ready"]
        await _settle(service)
        persisted = repository.load_run("run-voice-active")
        assert isinstance(persisted.content.character.persona, PersonaSpecV6)
        expected = render_fixed_persona(
            persisted.content.character.persona,
            templates=persisted.content.generation.prompt_frame.context.character_context,
        )
        assert [u.emotion_context for u in tts.utterances] == [
            EmotionContext(character=expected, user="")
        ]
        assert "persona render failed" not in caplog.text

    with caplog.at_level(logging.ERROR):
        asyncio.run(scenario())


def test_pinned_opening_commit_dispatches_the_authored_text_once() -> None:
    """저작 첫 마디도 다른 턴처럼 회선으로 나간다 — 발행본이 있으면 voice-svc 가 그것을 흘린다.

    배포는 utterance 모드(전체 대사를 seq 0 한 요청)다 — voice-svc 가 그 문장 전체로
    발행본을 찾는다. 문장 모드면 줄마다 따로 나가 발행본과 맞지 않는다(그때는 합성된다).
    """

    async def scenario():
        tts = RecordingTts()
        service = _service(_pinned_repository(), tts, tts_dispatch_mode="utterance")
        session = await service.open_opening(
            "run-voice-pinned", "open-1", tts_client_id="client-1"
        )
        events = await _drain(session)
        assert events == ["output_ready"]
        await _settle(service)
        assert [u.turn_ref for u in tts.utterances] == ["0"]
        assert tts.utterances[0].channel.client_id == "client-1"
        # 문장은 pin 한 그대로(줄바꿈 포함) — voice-svc 가 이 문장으로 발행본을 찾는다.
        assert tts.utterances[0].text == _PINNED_OPENING

    asyncio.run(scenario())


def test_pinned_opening_replay_does_not_dispatch_again() -> None:
    async def scenario():
        tts = RecordingTts()
        repository = _pinned_repository()
        service = _service(repository, tts, tts_dispatch_mode="utterance")
        first = await service.open_opening("run-voice-pinned", "open-1", tts_client_id="client-1")
        await _drain(first)
        await _settle(service)
        for client_message_id in ("open-1", "open-2"):
            replay = await service.open_opening(
                "run-voice-pinned", client_message_id, tts_client_id="client-1"
            )
            assert await _drain(replay) == ["output_ready"]
            await _settle(service)
        assert len(tts.utterances) == 1

    asyncio.run(scenario())


def test_pinned_opening_without_a_line_never_dispatches() -> None:
    async def scenario():
        tts = RecordingTts()
        service = _service(_pinned_repository(), tts, tts_dispatch_mode="utterance")
        session = await service.open_opening("run-voice-pinned", "open-1", tts_client_id=None)
        assert await _drain(session) == ["output_ready"]
        await _settle(service)
        assert tts.utterances == []

    asyncio.run(scenario())


def test_new_line_replay_dispatches_the_ready_opening_again() -> None:
    """다음 통화(새 회선)가 준비된 첫 마디를 다시 열면 그 회선으로 다시 읽어 준다 — 생성·저작 모두.

    옛 mp3 방식은 통화마다 첫 마디 소리가 있었다. 같은 회선의 재요청(재시도)은 두 번 나지 않는다.
    """

    async def scenario():
        cases = ((_repository(), "run-voice-inline"), (_pinned_repository(), "run-voice-pinned"))
        for repository, run_id in cases:
            tts = RecordingTts()
            service = _service(repository, tts, tts_dispatch_mode="utterance")
            first = await service.open_opening(run_id, "open-1", tts_client_id="client-1")
            assert (await _drain(first))[-1] == "output_ready"
            await _settle(service)
            same_line = await service.open_opening(run_id, "open-2", tts_client_id="client-1")
            assert (await _drain(same_line))[-1] == "output_ready"
            await _settle(service)
            assert [u.channel.client_id for u in tts.utterances] == ["client-1"], run_id
            new_line = await service.open_opening(run_id, "open-3", tts_client_id="client-2")
            assert (await _drain(new_line))[-1] == "output_ready"
            await _settle(service)
            assert [u.channel.client_id for u in tts.utterances] == ["client-1", "client-2"], run_id
            assert tts.utterances[0].text == tts.utterances[1].text
            no_line = await service.open_opening(run_id, "open-4", tts_client_id=None)
            assert (await _drain(no_line))[-1] == "output_ready"
            await _settle(service)
            assert len(tts.utterances) == 2, run_id

    asyncio.run(scenario())
