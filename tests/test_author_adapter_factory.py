from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
    GeminiOpenAICompatibleAuthorClient,
)
from relationship_quest_chat.domain.model_config import LocalModelConfigRegistry

PROJECT_ROOT = Path(__file__).parents[1]


def test_model_config_selects_provider_adapter_and_key_name() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, GeminiOpenAICompatibleAuthorClient)
    assert config.api_key_env == "GEMINI_API_KEY"


def test_unregistered_provider_fails_at_factory_boundary() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )

    with pytest.raises(ValueError, match="no author adapter registered"):
        build_author_client(
            config=replace(config, provider="unregistered-provider"),
            api_key="test-key",
        )
