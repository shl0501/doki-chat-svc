from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    DialogueCompleted,
    DialogueDraft,
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter_output_contracts import SplitOutputValidationError
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy
from relationship_quest_chat.ports.author import (
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
)
from tests.content_contracts import archived_chapter_content

ROOT = Path(__file__).resolve().parents[1]
# Historical v25 policies must never re-enable buffering or additional calls.
POLICY = SpeechEditPolicy(
    instruction="Legacy selection policy",
    target_sentence_count=3,
    target_characters=120,
    max_sentence_count=4,
    max_characters=400,
)


class _StreamingClient:
    def __init__(self, text: str):
        self.text = text
        self.requests: list[TextAuthorRequest] = []
        self.done = False
        self.closed = False
        self.release = asyncio.Event()

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self.requests.append(request)
        midpoint = len(self.text) // 2
        for delta in (self.text[:midpoint], self.text[midpoint:]):
            if on_text_delta:
                on_text_delta(delta)
        self.done = True
        return self._completion()

    async def stream_text(self, request: TextAuthorRequest) -> AsyncIterator[object]:
        self.requests.append(request)
        midpoint = len(self.text) // 2
        try:
            yield TextAuthorDelta(self.text[:midpoint])
            await self.release.wait()
            yield TextAuthorDelta(self.text[midpoint:])
            self.done = True
            yield TextAuthorCompleted(self._completion())
        finally:
            self.closed = True

    def _completion(self) -> TextAuthorCompletion:
        return TextAuthorCompletion(
            text=self.text,
            provider="stub",
            model="dialogue-v1",
            streamed=True,
            endpoint="native",
            time_to_first_token_ms=10,
            provider_latency_ms=20,
            chunk_count=2,
        )

    def complete_structured(self, request):
        raise AssertionError("a dialogue turn must not make a second LLM call")

    async def complete_structured_async(self, request):
        raise AssertionError("a dialogue turn must not make a second LLM call")


def _pipeline(dialogue_client: object, *, policy: SpeechEditPolicy | None = POLICY):
    content = archived_chapter_content("han-seoyun-quest-v10", "FIRST_MEETING_CAFE")
    persona = LocalPersonaRegistry(ROOT / "data" / "personas").resolve("han-seoyun-musical-r5")
    profile = LocalRelationshipProfileRegistry(ROOT / "data" / "relationship_profiles").resolve(
        "han-seoyun-first-meeting-r1"
    )
    frame = replace(
        content.prompt_frame,
        writer=replace(content.prompt_frame.writer, speech_edit_policy=policy),
    )
    pipeline = ChapterModelPipeline(
        dialogue_client=dialogue_client,  # type: ignore[arg-type]
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        r5_context=R5SplitGenerationContext(
            persona=persona,
            relationship_profile=profile,
            required_predecessors=(),
        ),
        prompt_compiler=compiler_for_bundle(
            content.prompt_bundle,
            frame,
            chapter_definition=content.definition,
        ),
    )
    prompt_input = DialoguePromptInput(
        chapter_key=content.contract.chapter_key,
        scene_key=content.contract.scene_key,
        meeting_context=None,
        history=(),
        current_user_message="왜 그렇게 예민해?",
    )
    return pipeline, persona, prompt_input


@pytest.mark.parametrize("policy", [None, POLICY])
@pytest.mark.parametrize("text", ["좀 의외네. 그래도 나쁘진 않아.", "하나. 둘. 셋. 넷. 다섯."])
def test_sync_streams_each_original_delta_before_completion_with_one_call(policy, text):
    client = _StreamingClient(text)
    pipeline, persona, prompt_input = _pipeline(client, policy=policy)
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


@pytest.mark.parametrize("policy", [None, POLICY])
@pytest.mark.parametrize("text", ["좀 의외네. 그래도 나쁘진 않아.", "하나. 둘. 셋. 넷. 다섯."])
def test_async_first_delta_does_not_wait_for_provider_completion(policy, text):
    async def scenario():
        client = _StreamingClient(text)
        pipeline, persona, prompt_input = _pipeline(client, policy=policy)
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
    client = _StreamingClient(text)
    pipeline, persona, prompt_input = _pipeline(client)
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
        client = _StreamingClient("하나. 둘. 셋. 넷. 다섯.")
        pipeline, persona, prompt_input = _pipeline(client)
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
