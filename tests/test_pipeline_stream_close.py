"""Every forwarding generator closes its child while suspended on a yielded draft."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_generation import DialogueDraft
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from tests.test_inline_generation import _job
from tests.test_split_run_repository_contract import _created
from tests.test_spoken_dialogue_pipeline import _pipeline, _StreamingClient


def test_chapter_model_pipeline_closes_author_while_suspended_after_draft():
    async def scenario():
        client = _StreamingClient("draft that never finishes")
        pipeline, persona, prompt = _pipeline(client)
        stream = pipeline.stream_dialogue(persona=persona, prompt_input=prompt)
        assert isinstance(await anext(stream), DialogueDraft)
        await stream.aclose()
        assert client.closed
        assert not client.done

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_text_generator_closes_model_pipeline_while_suspended_after_draft(opening):
    async def scenario():
        closed = False

        class Pipeline:
            async def stream_dialogue(self, **kwargs):
                nonlocal closed
                try:
                    yield DialogueDraft("draft")
                    await asyncio.Future()
                finally:
                    closed = True

            stream_opening = stream_dialogue

        repository = InMemoryChapterRunRepository()
        _created(repository, "close-run")
        persisted = repository.load_run("close-run")
        text = PipelineTextGenerator(repository, SimpleNamespace(user_display_name="User"))

        async def prepare(job):
            return persisted, (), Pipeline(), None

        text._prepare_async = prepare
        stream = text.stream_opening(_job()) if opening else text.stream(_job())
        assert await anext(stream) == "draft"
        await stream.aclose()
        assert closed

    asyncio.run(scenario())
