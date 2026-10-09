from __future__ import annotations

from collections.abc import Callable
from typing import Any

from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
    GeminiOpenAICompatibleAuthorClient,
)
from relationship_quest_chat.adapters.llm.langfuse_masking import install_observation_mask
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
)
from relationship_quest_chat.adapters.llm.openai_responses import (
    OpenAIResponsesAuthorClient,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.ports.author import AuthorClient

AuthorClientBuilder = Callable[[WriterModelConfig, str, bool, Any | None], AuthorClient]


def _langfuse_client() -> Any:
    # Imported only after dotenv and Langfuse client initialization by an opt-in caller.
    from langfuse import get_client

    return get_client()


def _openai_responses(
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool,
    langfuse_prompt: Any | None,
) -> AuthorClient:
    return OpenAIResponsesAuthorClient(config=config, api_key=api_key)


def _gemini_chat(
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool,
    langfuse_prompt: Any | None,
) -> AuthorClient:
    if not langfuse_tracing:
        return GeminiOpenAICompatibleAuthorClient(config=config, api_key=api_key)
    install_observation_mask()
    # Imported after dotenv and Langfuse client initialization by the CLI.
    from langfuse.openai import OpenAI as LangfuseOpenAI

    traced_client = LangfuseOpenAI(
        api_key=api_key,
        base_url=config.base_url,
        timeout=config.timeout_seconds,
        max_retries=0,
    )
    return GeminiOpenAICompatibleAuthorClient(
        config=config,
        client=traced_client,
        langfuse_instrumented=True,
        langfuse_prompt=langfuse_prompt,
    )


def _gemini_native(
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool,
    langfuse_prompt: Any | None,
) -> AuthorClient:
    if langfuse_prompt is not None:
        raise ValueError("Gemini native adapter does not support Langfuse prompt linking")
    langfuse_client = None
    if langfuse_tracing:
        install_observation_mask()
        langfuse_client = _langfuse_client()
    return GeminiNativeTextAuthorClient(
        config=config,
        api_key=api_key,
        langfuse_client=langfuse_client,
    )


def _openai_compatible_chat(
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool,
    langfuse_prompt: Any | None,
) -> AuthorClient:
    if not langfuse_tracing:
        return OpenAICompatibleChatAuthorClient(config=config, api_key=api_key)
    install_observation_mask()
    # Imported after dotenv and Langfuse client initialization by the CLI.
    from langfuse.openai import OpenAI as LangfuseOpenAI

    traced_client = LangfuseOpenAI(
        api_key=api_key,
        base_url=config.base_url,
        timeout=config.timeout_seconds,
        max_retries=0,
    )
    return OpenAICompatibleChatAuthorClient(
        config=config,
        client=traced_client,
        langfuse_instrumented=True,
        langfuse_prompt=langfuse_prompt,
    )


_AUTHOR_ADAPTERS: dict[tuple[str, str], AuthorClientBuilder] = {
    ("openai", "responses"): _openai_responses,
    ("google-gemini", "openai-chat-completions"): _gemini_chat,
    ("google-gemini", "generate-content"): _gemini_native,
    ("openai", "openai-chat-completions"): _openai_compatible_chat,
    ("xai", "openai-chat-completions"): _openai_compatible_chat,
}


def build_author_client(
    *,
    config: WriterModelConfig,
    api_key: str,
    langfuse_tracing: bool = False,
    langfuse_prompt: Any | None = None,
) -> AuthorClient:
    """Resolve a provider adapter without leaking provider branches into the pipeline."""

    key = (config.provider, config.endpoint)
    try:
        builder = _AUTHOR_ADAPTERS[key]
    except KeyError as error:
        raise ValueError(
            f"no author adapter registered for provider={key[0]}, endpoint={key[1]}"
        ) from error
    return builder(config, api_key, langfuse_tracing, langfuse_prompt)
