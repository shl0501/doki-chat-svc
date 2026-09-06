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
from relationship_quest_chat.adapters.llm.stub import (
    StubStructuredAuthorClient,
    StubTextAuthorClient,
)
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    DialogueCompleted,
    DialogueDraft,
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.spoken_dialogue import SpeechEditInvalidAfterRepair
from relationship_quest_chat.domain.chapter_output_contracts import SplitOutputValidationError
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy
from relationship_quest_chat.ports.author import (
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
)
from tests.content_contracts import archived_chapter_content

ROOT = Path(__file__).resolve().parents[1]
POLICY = SpeechEditPolicy(
    instruction="Keep the actor's voice and facts while shortening the spoken Korean dialogue.",
    target_sentence_count=3,
    target_characters=120,
    max_sentence_count=4,
    max_characters=400,
)


class _DualDialogueClient:
    def __init__(self, actor_text: str, edit_payloads: list[dict[str, object]]) -> None:
        self.actor_text = actor_text
        self.edit_payloads = edit_payloads
        self.text_requests: list[TextAuthorRequest] = []
        self.structured_requests: list[StructuredAuthorRequest] = []

    def _text_completion(self) -> TextAuthorCompletion:
        return TextAuthorCompletion(
            text=self.actor_text,
            provider="stub",
            model="dialogue-v1",
            streamed=True,
            endpoint="native",
            time_to_first_token_ms=10,
            provider_latency_ms=20,
            chunk_count=2,
        )

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self.text_requests.append(request)
        midpoint = len(self.actor_text) // 2
        for delta in (self.actor_text[:midpoint], self.actor_text[midpoint:]):
            if on_text_delta is not None:
                on_text_delta(delta)
        return self._text_completion()

    async def stream_text(self, request: TextAuthorRequest) -> AsyncIterator[object]:
        self.text_requests.append(request)
        midpoint = len(self.actor_text) // 2
        yield TextAuthorDelta(self.actor_text[:midpoint])
        yield TextAuthorDelta(self.actor_text[midpoint:])
        yield TextAuthorCompleted(self._text_completion())

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self.structured_requests.append(request)
        return self._structured_completion()

    async def complete_structured_async(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion:
        self.structured_requests.append(request)
        await asyncio.sleep(0)
        return self._structured_completion()

    def _structured_completion(self) -> StructuredAuthorCompletion:
        return StructuredAuthorCompletion(
            payload=self.edit_payloads.pop(0),
            provider="stub",
            model="dialogue-v1",
            streamed=True,
            endpoint="native",
            time_to_first_token_ms=30,
            provider_latency_ms=40,
            chunk_count=1,
        )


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


def test_sync_policy_buffers_actor_draft_and_delivers_only_validated_edit() -> None:
    actor = "그런 식으로 말하면 기분 나빠. 할 말 있으면 똑바로 해. 설명은 길어. 이제 됐어."
    final = "그런 식으로 말하면 기분 나빠. 할 말 있으면 똑바로 해."
    client = _DualDialogueClient(actor, [{"sentence_ids": [1, 2]}])
    pipeline, persona, prompt_input = _pipeline(client)
    deltas: list[str] = []
    sentences: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=prompt_input,
        on_text_delta=deltas.append,
        on_sentence=sentences.append,
    )

    assert generated.dialogue == final
    assert deltas == [final]
    assert "".join(sentences) == final
    assert actor not in "".join(deltas + sentences)
    assert len(client.text_requests) == 1
    assert len(client.structured_requests) == 1
    assert generated.attempt_count == 2
    assert len(generated.completions) == 2
    assert (
        generated.attempt_prompt_hashes[1]
        == dict(client.structured_requests[0].metadata)["promptHash"]
    )
    assert generated.delivery_telemetry is not None
    assert generated.delivery_telemetry.ttft_ms == 60
    assert generated.delivery_telemetry.latency_ms == 60
    assert generated.delivery_telemetry.chunk_count == 3


def test_sync_short_policy_passthrough_needs_only_plain_text_capability() -> None:
    actor = "좀 의외네. 그래도 나쁘진 않아."
    client = StubTextAuthorClient([actor])
    pipeline, persona, prompt_input = _pipeline(client)
    deltas: list[str] = []

    generated = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=prompt_input,
        on_text_delta=deltas.append,
    )

    assert generated.dialogue == actor
    assert deltas == [actor]
    assert len(client.requests) == 1
    assert generated.attempt_count == 1


def test_sync_failed_edit_leaks_no_draft_or_json_to_callbacks() -> None:
    client = _DualDialogueClient(
        "하나. 둘. 셋. 넷.",
        [
            {"sentence_ids": [2, 1]},
            {"sentence_ids": [1, 1]},
        ],
    )
    pipeline, persona, prompt_input = _pipeline(client)
    delivered: list[str] = []

    with pytest.raises(SpeechEditInvalidAfterRepair):
        pipeline.generate_dialogue(
            persona=persona,
            prompt_input=prompt_input,
            on_text_delta=delivered.append,
            on_sentence=delivered.append,
        )

    assert delivered == []
    assert len(client.structured_requests) == 2


def test_final_proposal_guard_checks_edited_text_before_any_delivery() -> None:
    client = _DualDialogueClient(
        "하나. 둘. 셋. 다음에 같이 뮤지컬 보러 갈래?",
        [{"sentence_ids": [4]}],
    )
    pipeline, persona, prompt_input = _pipeline(client)
    delivered: list[str] = []

    with pytest.raises(SplitOutputValidationError) as captured:
        pipeline.generate_dialogue(
            persona=persona,
            prompt_input=prompt_input,
            on_text_delta=delivered.append,
            on_sentence=delivered.append,
        )

    assert captured.value.codes == ("CHARACTER_FINAL_PROPOSAL_FORBIDDEN",)
    assert delivered == []


def test_async_policy_yields_only_final_validated_text_then_completion() -> None:
    async def scenario() -> None:
        final = "알겠어. 짧게 말할게."
        client = _DualDialogueClient(
            "알겠어. 짧게 말할게. 설명은 길어. 이제 됐어.",
            [{"sentence_ids": [1, 2]}],
        )
        pipeline, persona, prompt_input = _pipeline(client)
        events = [
            event
            async for event in pipeline.stream_dialogue(
                persona=persona,
                prompt_input=prompt_input,
            )
        ]

        assert [event.text for event in events if isinstance(event, DialogueDraft)] == [final]
        completed = [event for event in events if isinstance(event, DialogueCompleted)]
        assert len(completed) == 1
        assert completed[0].generated.dialogue == final
        assert len(client.text_requests) == 1
        assert len(client.structured_requests) == 1

    asyncio.run(scenario())


def test_async_failed_edit_yields_no_event() -> None:
    async def scenario() -> None:
        client = _DualDialogueClient(
            "하나. 둘. 셋. 넷.",
            [
                {"sentence_ids": [2, 1]},
                {"sentence_ids": [1, 1]},
            ],
        )
        pipeline, persona, prompt_input = _pipeline(client)
        delivered: list[object] = []
        with pytest.raises(SpeechEditInvalidAfterRepair):
            async for event in pipeline.stream_dialogue(
                persona=persona,
                prompt_input=prompt_input,
            ):
                delivered.append(event)
        assert delivered == []

    asyncio.run(scenario())


class _CancellingEditorClient(_DualDialogueClient):
    def __init__(self) -> None:
        super().__init__("하나. 둘. 셋. 넷.", [])
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def complete_structured_async(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion:
        self.structured_requests.append(request)
        self.started.set()
        await self.release.wait()
        raise AssertionError("cancelled editor must never be released")


def test_async_cancellation_during_editor_propagates_without_delivery() -> None:
    async def scenario() -> None:
        client = _CancellingEditorClient()
        pipeline, persona, prompt_input = _pipeline(client)
        delivered: list[object] = []

        async def consume() -> None:
            async for event in pipeline.stream_dialogue(
                persona=persona,
                prompt_input=prompt_input,
            ):
                delivered.append(event)

        task = asyncio.create_task(consume())
        await client.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert delivered == []

    asyncio.run(scenario())
