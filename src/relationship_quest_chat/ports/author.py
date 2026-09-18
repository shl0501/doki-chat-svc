from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from relationship_quest_chat.domain.content.aggregates import GenerationProfile
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.models import ChatMessage


class AuthorClientError(RuntimeError):
    """Provider-neutral failure raised by structured author adapters."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        endpoint: str | None = None,
        retryable: bool | None = None,
        retry_after_seconds: float | None = None,
        failure_kind: str | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.endpoint = endpoint
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds
        self.failure_kind = failure_kind


class ProviderUnconfigured(AuthorClientError):
    """The process is missing the `apiKeyEnv` named by a model config."""


@dataclass(frozen=True, slots=True)
class StructuredAuthorRequest:
    messages: tuple[ChatMessage, ...]
    response_schema_version: str
    response_schema: dict[str, Any]
    model_config_version: str
    operation_name: str = "generate-character-turn"
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class StructuredAuthorCompletion:
    payload: dict[str, Any]
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    response_id: str | None = None
    streamed: bool = False
    time_to_first_token_ms: int | None = None
    provider_latency_ms: int | None = None
    endpoint: str | None = None
    chunk_count: int | None = None
    response_metadata: Mapping[str, object] | None = None


@runtime_checkable
class StructuredAuthorClient(Protocol):
    def complete_structured(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion: ...


@runtime_checkable
class AsyncStructuredAuthorClient(Protocol):
    async def complete_structured_async(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion: ...


class StreamingStructuredAuthorClient(Protocol):
    """Optional extension for adapters that can expose provider text deltas.

    The deltas are the raw structured-output JSON text. Application code owns
    extracting safe domain fields from that wire; adapters remain schema-agnostic.
    """

    def complete_structured_stream(
        self,
        request: StructuredAuthorRequest,
        on_text_delta: Callable[[str], None],
    ) -> StructuredAuthorCompletion: ...


@dataclass(frozen=True, slots=True)
class TextAuthorRequest:
    messages: tuple[ChatMessage, ...]
    model_config_version: str
    operation_name: str = "generate-character-dialogue"
    metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class TextAuthorCompletion:
    text: str
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    response_id: str | None = None
    streamed: bool = False
    time_to_first_token_ms: int | None = None
    provider_latency_ms: int | None = None
    endpoint: str | None = None
    chunk_count: int | None = None
    response_metadata: Mapping[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ProviderTextTelemetry:
    provider: str
    endpoint: str
    ttft_ms: int
    latency_ms: int
    chunk_count: int


@dataclass(frozen=True, slots=True)
class TextAuthorDelta:
    text: str


@dataclass(frozen=True, slots=True)
class TextAuthorCompleted:
    completion: TextAuthorCompletion


type TextAuthorStreamEvent = TextAuthorDelta | TextAuthorCompleted


@runtime_checkable
class AsyncTextStreamingAuthorClient(Protocol):
    def stream_text(self, request: TextAuthorRequest) -> AsyncIterator[TextAuthorStreamEvent]: ...


@runtime_checkable
class TextStreamingAuthorClient(Protocol):
    """Optional extension for adapters that expose plain-text dialogue deltas.

    Deltas are user-visible dialogue text, not JSON wire.
    """

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion: ...


type AuthorClient = (
    StructuredAuthorClient
    | AsyncStructuredAuthorClient
    | TextStreamingAuthorClient
    | AsyncTextStreamingAuthorClient
)

# Compatibility alias for callers that used the old name. Dialogue clients now need
# only the capability selected by the pinned output contract.
DialogueAuthorClient = AuthorClient


@dataclass(frozen=True, slots=True)
class RoleClients:
    """The independent split-role provider clients for one run.

    ``user_final`` is optional for compatibility with callers that construct this
    value directly. Environment-backed assembly supplies it explicitly because the
    user-final writer remains on the structured compatibility model.

    ``assessor`` and ``final`` are ``None`` for a chapter whose prompt bundle has no
    assessment / final-dialogue contract — such a run never reaches those roles.
    """

    dialogue: AuthorClient
    assessor: StructuredAuthorClient | None
    final: StructuredAuthorClient | None
    user_final: StructuredAuthorClient | None = None
    user_final_model_config_version: str | None = None


@runtime_checkable
class RoleClientFactory(Protocol):
    def clients_for(
        self,
        *,
        prompt_bundle: SplitPromptBundle,
        generation_profile: GenerationProfile,
    ) -> RoleClients: ...
