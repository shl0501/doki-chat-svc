"""서비스 전제(콘텐츠 pin·저장소 불변식)가 깨진 턴은 retryable=false terminal 로 닫힌다.

2026-10-22 dev 에서 en run 의 텍스트 턴이 ContentReleaseInvalid 로 접수 직후 끝났는데 terminal 이
없어 Platform API 가 4번 재시도하고 60초 폴백 뒤 502 를 냈다. 같은 결과가 반복될 실패는 바로
`failed(retryable=false)` 로 알려야 한다.
"""

from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError
from tests.support.inline_fakes import Calls, Capacity, OpeningText, opening_repository


class Text(OpeningText):
    """일반 턴도 오프닝 fake 와 같은 모양으로 — outcome 이 예외면 첫 조각 전에 던진다."""

    stream = OpeningText.stream_opening


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ContentReleaseInvalid("pinned membership invalid"), "CONTENT_RELEASE_INVALID"),
        (ChapterRepositoryError("dialogue incomplete"), "GENERATION_STATE_INVALID"),
    ],
    ids=["content_pin", "persistence"],
)
def test_precondition_failure_closes_with_a_non_retryable_terminal(error, code) -> None:
    async def scenario():
        repo = opening_repository()
        service = InlineGenerationService(
            repo,
            text=Text(repo, error),
            calls=Calls(),
            capacity=Capacity(),
            lease_seconds=5,
            provider_timeout_seconds=5,
        )
        session = await service.open("run-opening-inline", "message", "hi")
        events = [event async for event in session.events()]
        assert [event.event for event in events if event.event] == ["accepted", "failed"]
        failed = events[-1].durable
        assert failed.payload["errorCode"] == code
        assert failed.payload["retryable"] is False
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "failed"
        assert terminal.payload["errorCode"] == code

    asyncio.run(scenario())
