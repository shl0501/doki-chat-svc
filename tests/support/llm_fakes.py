"""Provider SDK fakes for the Gemini/OpenAI adapters and their request builders."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
)
from relationship_quest_chat.ports.author import (
    RoleClients,
    StructuredAuthorRequest,
    TextAuthorRequest,
)
from tests.support.paths import REPO_ROOT


class GeminiFakeModels:
    def __init__(self, chunks: list[object], error: Exception | None = None) -> None:
        self.chunks = chunks
        self.error = error
        self.calls: list[dict[str, object]] = []

    def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return iter(self.chunks)


class GeminiFakeClient:
    def __init__(self, chunks: list[object], error: Exception | None = None) -> None:
        self.models = GeminiFakeModels(chunks, error=error)


class GeminiFakeAsyncStream:
    def __init__(self, chunks: list[object]) -> None:
        self._iterator = iter(chunks)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._iterator)
        except StopIteration as error:
            raise StopAsyncIteration from error

    async def aclose(self) -> None:
        self.closed = True


class GeminiFakeAsyncModels:
    def __init__(self, stream: object) -> None:
        self.stream = stream
        self.calls: list[dict[str, object]] = []

    async def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        return self.stream


class GeminiFakeAsyncClient(GeminiFakeClient):
    def __init__(self, chunks: list[object]) -> None:
        super().__init__([])
        self.async_stream = GeminiFakeAsyncStream(chunks)
        self.aio = SimpleNamespace(models=GeminiFakeAsyncModels(self.async_stream))


class GeminiBlockingAsyncStream:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.started.set()
        await asyncio.Future()

    async def aclose(self) -> None:
        self.closed = True


class GeminiBlockingAsyncClient(GeminiFakeClient):
    def __init__(self) -> None:
        super().__init__([])
        self.async_stream = GeminiBlockingAsyncStream()
        self.aio = SimpleNamespace(models=GeminiFakeAsyncModels(self.async_stream))


def gemini_part(text: str | None = None, *, thought: bool = False) -> object:
    return SimpleNamespace(text=text, thought=thought)


def gemini_chunk(
    *parts: object,
    usage: object | None = None,
    finish_reason: str | None = None,
) -> object:
    candidates = [
        SimpleNamespace(
            content=SimpleNamespace(parts=list(parts)),
            finish_reason=finish_reason,
        )
    ]
    return SimpleNamespace(candidates=candidates, usage_metadata=usage)


def gemini_answer_chunk(text: str, *, finish_reason: str | None = None) -> object:
    return gemini_chunk(gemini_part(text), finish_reason=finish_reason)


def gemini_usage(
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    *,
    thoughts_tokens: int | None = None,
    cached_tokens: int | None = None,
) -> object:
    return SimpleNamespace(
        prompt_token_count=input_tokens,
        candidates_token_count=output_tokens,
        total_token_count=total_tokens,
        thoughts_token_count=thoughts_tokens,
        cached_content_token_count=cached_tokens,
    )


def gemini_native_config():
    return LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )


def gemini_text_request(
    messages: tuple[ChatMessage, ...] | None = None,
    *,
    model_config_version: str | None = None,
) -> TextAuthorRequest:
    return TextAuthorRequest(
        messages=messages
        or (ChatMessage(ChatRole.USER, "오늘은 어때요?"),),
        model_config_version=model_config_version or gemini_native_config().config_version,
    )


class ChatCompletionsFake:
    def __init__(self, response: object) -> None:
        self._response = response
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._response


class ChatCompletionsFakeClient:
    def __init__(self, response: object) -> None:
        self.chat = SimpleNamespace(completions=ChatCompletionsFake(response))


def chat_chunk(
    content: str | None = None,
    *,
    finish_reason: str | None = None,
    usage: object | None = None,
    refusal: str | None = None,
    id: str = "openai-response-1",
    model: str = "gpt-5.6-luna-2026-08-01",
) -> object:
    choices = []
    if content is not None or finish_reason is not None or refusal is not None:
        choices = [
            SimpleNamespace(
                finish_reason=finish_reason,
                delta=SimpleNamespace(content=content, refusal=refusal),
            )
        ]
    return SimpleNamespace(id=id, model=model, choices=choices, usage=usage)


def openai_chat_config():
    return LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve(
        "assessor-openai-gpt-5-6-luna-low-v1"
    )


def openai_text_request(model_config_version: str) -> TextAuthorRequest:
    return TextAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써줘."),),
        model_config_version=model_config_version,
    )


def gemini_openai_config():
    return LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )


def openai_responses_config():
    return LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve("writer-model-dev-v1")


def openai_responses_request() -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "구조화된 응답을 작성해."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema=CORE_TURN_PROPOSAL_JSON_SCHEMA,
        model_config_version="writer-model-dev-v1",
    )


class FixedRoleClientFactory:
    def __init__(self, clients: RoleClients) -> None:
        self._clients = clients

    def clients_for(self, **_kwargs: object) -> RoleClients:
        return self._clients


class NeverCalledClient:
    """Assembly-only double: any provider call is a test failure."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline assembly")

    def complete_text_stream(self, request, on_text_delta=None):
        raise AssertionError("provider must not be called during pipeline assembly")
