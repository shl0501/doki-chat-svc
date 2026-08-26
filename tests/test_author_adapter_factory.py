from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
    GeminiOpenAICompatibleAuthorClient,
)
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
)
from relationship_quest_chat.ports.author import (
    StructuredAuthorClient,
    TextStreamingAuthorClient,
)

PROJECT_ROOT = Path(__file__).parents[1]


def test_model_config_selects_provider_adapter_and_key_name() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, GeminiOpenAICompatibleAuthorClient)
    assert config.api_key_env == "GEMINI_API_KEY"


def test_openai_model_config_selects_openai_compatible_adapter_and_key_name() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "assessor-openai-gpt-5-6-luna-low-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, OpenAICompatibleChatAuthorClient)
    assert config.api_key_env == "OPENAI_API_KEY"


def test_xai_model_config_selects_openai_compatible_adapter_and_key_name() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "assessor-xai-grok-4-5-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, OpenAICompatibleChatAuthorClient)
    assert config.api_key_env == "XAI_API_KEY"


def test_unregistered_provider_fails_at_factory_boundary() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )

    with pytest.raises(ValueError, match="no author adapter registered"):
        build_author_client(
            config=replace(config, provider="unregistered-provider"),
            api_key="test-key",
        )


def test_native_model_config_selects_native_text_adapter() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, GeminiNativeTextAuthorClient)
    assert isinstance(client, TextStreamingAuthorClient)
    assert not isinstance(client, StructuredAuthorClient)


@pytest.mark.parametrize(
    "kwargs",
    (
        {"langfuse_tracing": True},
        {"langfuse_prompt": object()},
    ),
)
def test_native_model_rejects_langfuse_openai_instrumentation(kwargs) -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )

    with pytest.raises(
        ValueError,
        match="Gemini native adapter does not use Langfuse OpenAI instrumentation",
    ):
        build_author_client(config=config, api_key="test-key", **kwargs)
