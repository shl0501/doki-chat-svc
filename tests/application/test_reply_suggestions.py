import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from relationship_quest_chat.application.reply_suggestion_execution import ReplySuggestionExecution
from relationship_quest_chat.application.reply_suggestions import (
    PreparedReplySuggestion,
    ReplySuggestionService,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef
from relationship_quest_chat.ports.reply_suggestion_repository import (
    ReplySuggestionContext,
    ReplySuggestionPins,
)


class Calls:
    async def run(self, fn, **kwargs):
        return fn(**kwargs)


class Repository:
    def __init__(self):
        self.ctx = ReplySuggestionContext(
            run_id="run",
            user_id="owner",
            based_on_turn_no=0,
            current_turn_no=0,
            status=ChapterStatus.ACTIVE,
            response_digest=__import__("hashlib").sha256(b"hello").hexdigest(),
            content_ref=AggregateVersionRef("release", 1, 2, 3),
            admission_closed=False,
            supported=True,
        )
        self.record = None
        self.source_calls = 0
        self.failures = []

    def context(self, **kwargs):
        return self.ctx

    def read(self, **kwargs):
        return self.record

    def source(self, **kwargs):
        self.source_calls += 1
        return SimpleNamespace(character_reply="hello", content=None)

    def claim(self, **kwargs):
        from datetime import UTC, datetime, timedelta

        from relationship_quest_chat.ports.reply_suggestion_repository import ReplySuggestionClaim

        return ReplySuggestionClaim(
            "run",
            "set",
            0,
            1,
            "token",
            __import__("hashlib").sha256(b"hello").hexdigest(),
            kwargs["input_digest"],
            datetime.now(UTC) + timedelta(seconds=10),
        )

    def finish(self, **kwargs):
        self.finished = kwargs["replies"]
        return True

    def fail(self, **kwargs):
        self.failures.append(kwargs["failure_code"])
        return True


def test_get_never_builds_prompt_or_calls_provider():
    async def scenario():
        repo = Repository()
        service = ReplySuggestionService(
            repo, Calls(), prepare=lambda *_: pytest.fail("prepare"), enabled=True
        )
        result = await service.get(run_id="run", user_id="owner", based_on_turn_no=0)
        assert result.status == "not_requested"
        assert repo.source_calls == 0
        repo.ctx = replace(repo.ctx, supported=False)
        assert (
            await service.get(run_id="run", user_id="owner", based_on_turn_no=0)
        ).status == "disabled"
        await service.aclose()

    asyncio.run(scenario())


def test_closed_or_superseded_context_is_hidden_even_without_record():
    async def scenario():
        repo = Repository()
        service = ReplySuggestionService(repo, Calls(), prepare=lambda *_: None, enabled=True)
        repo.ctx = replace(repo.ctx, admission_closed=True)
        assert (
            await service.get(run_id="run", user_id="owner", based_on_turn_no=0)
        ).status == "stale"
        assert repo.source_calls == 0
        await service.aclose()

    asyncio.run(scenario())


def test_timeout_marks_failed_without_waiting_for_sdk_cleanup():
    async def scenario():
        repo = Repository()
        cleanup = asyncio.Event()

        class Client:
            async def complete_structured_async(self, request):
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    await cleanup.wait()

        prepared = PreparedReplySuggestion(
            SimpleNamespace(messages=(), response_schema={}, model_config_version="m"),
            Client(),
            ReplySuggestionPins(3, "p", "i", "m"),
        )
        owner = ReplySuggestionExecution()
        service = ReplySuggestionService(
            repo,
            Calls(),
            prepare=lambda *_: prepared,
            enabled=True,
            execution=owner,
            provider_timeout=0.01,
        )
        task = owner.start(
            ("run", 0), lambda: service.generate(run_id="run", user_id="owner", based_on_turn_no=0)
        )
        await task
        assert repo.failures == ["TIMEOUT"]
        assert not hasattr(repo, "finished")
        assert owner.pending == 1
        cleanup.set()
        await service.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "pending,turn,status", [(True, 0, "ACTIVE"), (False, 1, "ACTIVE"), (False, 0, "RESOLVING")]
)
def test_next_admission_and_resolving_hide_previous_suggestions(pending, turn, status):
    async def scenario():
        repo = Repository()
        repo.ctx = replace(
            repo.ctx, generation_pending=pending, current_turn_no=turn, status=ChapterStatus(status)
        )
        service = ReplySuggestionService(
            repo, Calls(), prepare=lambda *_: pytest.fail("prepare"), enabled=True
        )
        assert (
            await service.get(run_id="run", user_id="owner", based_on_turn_no=0)
        ).status == "stale"
        await service.generate(run_id="run", user_id="owner", based_on_turn_no=0)
        assert repo.source_calls == 0
        await service.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"replies": ["좋아요.", "좋아요.", "그래요."]}, "INVALID_OUTPUT"),
        ({"replies": ["one", "two"]}, "INVALID_OUTPUT"),
        ({"replies": ["CODE_SECRET", "two", "three"]}, "INVALID_OUTPUT"),
    ],
)
def test_invalid_candidate_never_reaches_ready(payload, code):
    async def scenario():
        repo = Repository()

        class Client:
            async def complete_structured_async(self, request):
                return SimpleNamespace(payload=payload)

        prepared = PreparedReplySuggestion(
            SimpleNamespace(messages=(), response_schema={}),
            Client(),
            ReplySuggestionPins(3, "p", "i", "m"),
            frozenset({"CODE_SECRET"}),
        )
        service = ReplySuggestionService(repo, Calls(), prepare=lambda *_: prepared, enabled=True)
        await service.generate(run_id="run", user_id="owner", based_on_turn_no=0)
        assert repo.failures == [code]
        assert not hasattr(repo, "finished")
        await service.aclose()

    asyncio.run(scenario())


def test_valid_three_candidates_are_committed_once():
    async def scenario():
        repo = Repository()

        class Client:
            async def complete_structured_async(self, request):
                return SimpleNamespace(
                    payload={
                        "replies": [
                            "어떤 점이 좋았어요?",
                            "저도 한번 가보고 싶어요.",
                            "같이 이야기해 줘서 고마워요.",
                        ]
                    }
                )

        prepared = PreparedReplySuggestion(
            SimpleNamespace(messages=(), response_schema={}),
            Client(),
            ReplySuggestionPins(3, "p", "i", "m"),
        )
        service = ReplySuggestionService(repo, Calls(), prepare=lambda *_: prepared, enabled=True)
        await service.generate(run_id="run", user_id="owner", based_on_turn_no=0)
        assert len(repo.finished) == 3
        assert repo.failures == []
        await service.aclose()

    asyncio.run(scenario())


def test_unexpected_provider_failure_persists_terminal_without_escaping():
    async def scenario():
        repo = Repository()

        class Client:
            async def complete_structured_async(self, request):
                raise RuntimeError("unexpected transport failure")

        prepared = PreparedReplySuggestion(
            SimpleNamespace(messages=(), response_schema={}),
            Client(),
            ReplySuggestionPins(3, "p", "i", "m"),
        )
        service = ReplySuggestionService(repo, Calls(), prepare=lambda *_: prepared, enabled=True)
        await service.generate(run_id="run", user_id="owner", based_on_turn_no=0)
        assert repo.failures == ["PROVIDER_UNAVAILABLE"]
        await service.aclose()

    asyncio.run(scenario())
