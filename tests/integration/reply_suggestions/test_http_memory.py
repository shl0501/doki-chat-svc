import asyncio
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.reply_suggestions import create_reply_suggestions_router
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.adapters.storage.reply_suggestions_memory import (
    InMemoryReplySuggestionRepository,
)
from relationship_quest_chat.application.reply_suggestions import ReplySuggestionService
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    OpeningSource,
    TextSegment,
)
from relationship_quest_chat.ports.reply_suggestion_repository import (
    PreparedReplySuggestion,
    ReplySuggestionPins,
)
from tests.support.run_scenarios import created_run


def test_http_ready_replay_and_next_admission_hide_without_second_provider():
    async def scenario():
        runs = InMemoryChapterRunRepository()
        runtime, snapshot, version = created_run(runs, "suggestions-e2e", user_id="owner")
        job = runs.start_opening_attempt(
            "suggestions-e2e",
            "opening",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        ).job
        runs.commit_opening_text(
            job.job_id,
            before=snapshot,
            after=runtime.pin_opening(snapshot, "반가워요."),
            expected_state_version=version,
            claim_attempt=job.attempts,
            segments=(TextSegment("s", "반가워요."),),
            source=OpeningSource.GENERATED,
        )
        repo = InMemoryReplySuggestionRepository(runs)
        # Transport/execution/storage integration; profile provenance is tested separately.
        repo._supported = lambda _: True
        count = 0

        class Client:
            async def complete_structured_async(self, request):
                nonlocal count
                count += 1
                return SimpleNamespace(
                    payload={
                        "replies": [
                            "저도 반가워요.",
                            "오늘 어떻게 지냈어요?",
                            "여기 분위기가 좋네요.",
                        ]
                    }
                )

        profile = runs.load_run("suggestions-e2e").content.ref.generation_profile_version_id
        prepared = PreparedReplySuggestion(
            SimpleNamespace(messages=(), response_schema={}),
            Client(),
            ReplySuggestionPins(profile, "p", "i", "m"),
        )
        calls = BoundedCallRunner(2, max_waiters=2, wait_timeout=0.1)
        service = ReplySuggestionService(repo, calls, prepare=lambda *_: prepared, enabled=True)
        app = FastAPI()
        app.include_router(
            create_reply_suggestions_router(lambda: service, internal_token=lambda: "test-internal")
        )
        headers = {"X-RQC-Internal-Token": "test-internal", "X-User-Id": "owner"}
        path = "/v1/runs/suggestions-e2e/reply-suggestions"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers
            ) as http:
                first = await http.post(path, json={"basedOnTurnNo": 0})
                assert first.status_code == 200 and first.json()["status"] == "ready"
                replay = await http.get(path, params={"basedOnTurnNo": 0})
                assert replay.json()["suggestions"] == first.json()["suggestions"]
                assert count == 1
                runs.start_generation_attempt(
                    "suggestions-e2e",
                    "new-user",
                    "안녕",
                    execution_mode=GenerationExecutionMode.INLINE,
                    tts_client_id=None,
                    lease_seconds=30,
                )
                stale = await http.get(path, params={"basedOnTurnNo": 0})
                assert stale.json()["status"] == "stale" and stale.json()["suggestions"] == []
                assert count == 1
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())
