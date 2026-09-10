"""A real `ChapterModelPipeline` over a streaming text client double."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import replace

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, compiler_for_bundle
from relationship_quest_chat.domain.prompting.spoken_dialogue import SpeechEditPolicy
from relationship_quest_chat.ports.author import (
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
)
from tests.support.content import ARCHIVED_HAN_QUEST_REVISION, archived_chapter_content
from tests.support.paths import REPO_ROOT

# Historical v25 policies must never re-enable buffering or additional calls.
LEGACY_SPEECH_POLICY = SpeechEditPolicy(
    instruction="Legacy selection policy",
    target_sentence_count=3,
    target_characters=120,
    max_sentence_count=4,
    max_characters=400,
)


class StreamingTextClient:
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


def spoken_pipeline(
    dialogue_client: object, *, policy: SpeechEditPolicy | None = LEGACY_SPEECH_POLICY
):
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    persona = LocalPersonaRegistry(REPO_ROOT / "data" / "personas").resolve("han-seoyun-musical-r5")
    profile = LocalRelationshipProfileRegistry(
        REPO_ROOT / "data" / "relationship_profiles"
    ).resolve("han-seoyun-first-meeting-r1")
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
