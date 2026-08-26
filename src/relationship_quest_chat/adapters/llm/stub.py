from __future__ import annotations

import json
from collections.abc import Callable, Iterable

from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompletion,
    TextAuthorRequest,
)


class StubStructuredAuthorClient:
    """Deterministic queued provider used by unit tests and offline replay."""

    def __init__(
        self,
        payloads: Iterable[dict[str, object]],
        *,
        streamed: bool = False,
        time_to_first_token_ms: int | None = None,
        provider_latency_ms: int | None = None,
    ) -> None:
        self._payloads = list(payloads)
        self.requests: list[StructuredAuthorRequest] = []
        self._streamed = streamed
        self._time_to_first_token_ms = time_to_first_token_ms
        self._provider_latency_ms = provider_latency_ms

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self.requests.append(request)
        if not self._payloads:
            raise AuthorClientError("stub has no queued structured payload")
        payload = self._payloads.pop(0)
        return StructuredAuthorCompletion(
            payload=payload,
            provider="stub",
            model="stub-writer-v1",
            usage=None,
            streamed=self._streamed,
            time_to_first_token_ms=self._time_to_first_token_ms,
            provider_latency_ms=self._provider_latency_ms,
        )

    def complete_structured_stream(
        self,
        request: StructuredAuthorRequest,
        on_text_delta: Callable[[str], None],
    ) -> StructuredAuthorCompletion:
        completion = self.complete_structured(request)
        on_text_delta(json.dumps(completion.payload, ensure_ascii=False))
        return completion

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self.requests.append(request)  # type: ignore[arg-type]
        if not self._payloads:
            raise AuthorClientError("stub has no queued structured payload")
        payload = self._payloads.pop(0)
        text = ""
        if isinstance(payload, dict) and isinstance(payload.get("dialogue"), str):
            text = payload["dialogue"]
        elif isinstance(payload, str):
            text = payload
        if on_text_delta is not None:
            on_text_delta(text)
        return TextAuthorCompletion(
            text=text,
            provider="stub",
            model="stub-writer-v1",
            streamed=True,
            time_to_first_token_ms=self._time_to_first_token_ms,
            provider_latency_ms=self._provider_latency_ms,
        )


class StubTextAuthorClient:
    """Deterministic queued plain-text provider for unit tests."""

    def __init__(self, texts: Iterable[str], *, delta_chunks: int = 3) -> None:
        self._texts = list(texts)
        self._delta_chunks = max(1, delta_chunks)
        self.requests: list[TextAuthorRequest] = []

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self.requests.append(request)
        if not self._texts:
            raise AuthorClientError("stub has no queued text")
        text = self._texts.pop(0)
        if on_text_delta is not None:
            step = max(1, len(text) // self._delta_chunks)
            for start in range(0, len(text), step):
                on_text_delta(text[start : start + step])
        return TextAuthorCompletion(
            text=text, provider="stub", model="stub-writer-v1", streamed=True
        )
