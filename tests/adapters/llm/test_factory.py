from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm import factory as factory_mod
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
    GeminiOpenAICompatibleAuthorClient,
)
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
)
from relationship_quest_chat.ports.author import (
    AsyncStructuredAuthorClient,
    AsyncTextStreamingAuthorClient,
    StructuredAuthorClient,
    TextStreamingAuthorClient,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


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


def test_native_model_config_selects_native_text_and_structured_adapter() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, GeminiNativeTextAuthorClient)
    assert isinstance(client, TextStreamingAuthorClient)
    assert isinstance(client, AsyncTextStreamingAuthorClient)
    assert isinstance(client, StructuredAuthorClient)
    assert isinstance(client, AsyncStructuredAuthorClient)


def test_native_model_supports_manual_langfuse_instrumentation(monkeypatch) -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    langfuse_client = object()
    monkeypatch.setattr(factory_mod, "_langfuse_client", lambda: langfuse_client)

    client = build_author_client(
        config=config,
        api_key="test-key",
        langfuse_tracing=True,
    )

    assert isinstance(client, GeminiNativeTextAuthorClient)
    assert client._langfuse_client is langfuse_client


def test_native_model_rejects_langfuse_prompt_linking() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )

    with pytest.raises(ValueError, match="does not support Langfuse prompt linking"):
        build_author_client(config=config, api_key="test-key", langfuse_prompt=object())
