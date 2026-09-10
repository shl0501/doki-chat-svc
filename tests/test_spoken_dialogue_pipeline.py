from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.application.chapter_generation import (
    DialogueCompleted,
    DialogueDraft,
)
from relationship_quest_chat.domain.chapter_output_contracts import SplitOutputValidationError
from tests.support.paths import REPO_ROOT
from tests.support.spoken_pipeline import (
    LEGACY_SPEECH_POLICY,
    StreamingTextClient,
    spoken_pipeline,
)

ROOT = REPO_ROOT


@pytest.mark.parametrize("policy", [None, LEGACY_SPEECH_POLICY])
@pytest.mark.parametrize("text", ["좀 의외네. 그래도 나쁘진 않아.", "하나. 둘. 셋. 넷. 다섯."])
def test_sync_streams_each_original_delta_before_completion_with_one_call(policy, text):
    client = StreamingTextClient(text)
    pipeline, persona, prompt_input = spoken_pipeline(client, policy=policy)
    deltas = []
    sentences = []

    def on_delta(delta):
        assert not client.done, "SSE must not wait for the completed draft"
        deltas.append(delta)

    def on_sentence(sentence):
        assert client.done, "existing final validation still precedes TTS"
        sentences.append(sentence)

    generated = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=prompt_input,
        on_text_delta=on_delta,
        on_sentence=on_sentence,
    )
    assert len(deltas) == 2
    assert "".join(deltas) == generated.dialogue == text
    assert "".join(sentences) == text
    assert len(client.requests) == generated.attempt_count == len(generated.completions) == 1
    assert not generated.repaired
    assert generated.completion.time_to_first_token_ms == 10


@pytest.mark.parametrize("policy", [None, LEGACY_SPEECH_POLICY])
@pytest.mark.parametrize("text", ["좀 의외네. 그래도 나쁘진 않아.", "하나. 둘. 셋. 넷. 다섯."])
def test_async_first_delta_does_not_wait_for_provider_completion(policy, text):
    async def scenario():
        client = StreamingTextClient(text)
        pipeline, persona, prompt_input = spoken_pipeline(client, policy=policy)
        stream = pipeline.stream_dialogue(persona=persona, prompt_input=prompt_input)
        try:
            first = await asyncio.wait_for(anext(stream), timeout=0.5)
            assert isinstance(first, DialogueDraft)
            assert first.text == text[: len(text) // 2]
            assert not client.done
            client.release.set()
            rest = [event async for event in stream]
            assert [type(event) for event in rest] == [DialogueDraft, DialogueCompleted]
            assert first.text + rest[0].text == text
            generated = rest[1].generated
            assert generated.dialogue == text
            assert generated.attempt_count == len(client.requests) == 1
        finally:
            client.release.set()
            await stream.aclose()

    asyncio.run(scenario())


def test_final_validation_failure_never_rewrites_already_streamed_text():
    text = "하나. 둘. 셋. 다음에 같이 뮤지컬 보러 갈래?"
    client = StreamingTextClient(text)
    pipeline, persona, prompt_input = spoken_pipeline(client)
    deltas = []
    sentences = []
    with pytest.raises(SplitOutputValidationError) as captured:
        pipeline.generate_dialogue(
            persona=persona,
            prompt_input=prompt_input,
            on_text_delta=deltas.append,
            on_sentence=sentences.append,
        )
    assert captured.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)
    assert "".join(deltas) == text
    assert len(deltas) == 2
    assert sentences == []
    assert len(client.requests) == 1


def test_async_cancel_during_actor_propagates_after_delivered_delta():
    async def scenario():
        client = StreamingTextClient("하나. 둘. 셋. 넷. 다섯.")
        pipeline, persona, prompt_input = spoken_pipeline(client)
        received = asyncio.Event()
        events = []

        async def consume():
            async for event in pipeline.stream_dialogue(persona=persona, prompt_input=prompt_input):
                events.append(event)
                received.set()

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(received.wait(), timeout=0.5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert len(events) == 1 and isinstance(events[0], DialogueDraft)
            assert not client.done and client.closed
            assert len(client.requests) == 1
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
