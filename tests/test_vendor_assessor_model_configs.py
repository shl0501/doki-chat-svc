from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry

_MODELS_DIR = Path(__file__).resolve().parents[1] / "data" / "models"


@pytest.mark.parametrize(
    ("version", "provider", "base_url", "api_key_env", "model", "effort"),
    [
        (
            "assessor-openai-gpt-5-6-luna-low-v1",
            "openai",
            "https://api.openai.com/v1",
            "OPENAI_API_KEY",
            "gpt-5.6-luna",
            "low",
        ),
        (
            "assessor-xai-grok-4-5-v1",
            "xai",
            "https://api.x.ai/v1",
            "XAI_API_KEY",
            "grok-4.5",
            "none",
        ),
    ],
)
def test_vendor_assessor_configs_resolve_with_pinned_wire(
    version, provider, base_url, api_key_env, model, effort
):
    config = LocalModelConfigRegistry(_MODELS_DIR).resolve(version)
    assert config.provider == provider
    assert config.endpoint == "openai-chat-completions"
    assert config.base_url == base_url
    assert config.api_key_env == api_key_env
    assert config.model == model
    assert config.reasoning_effort == effort
    assert config.temperature is None
    assert config.max_output_tokens == 1200
    assert config.max_retries == 0
    assert config.store is False


def test_response_contract_judge_config_uses_luna_supported_default_temperature() -> None:
    config = LocalModelConfigRegistry(_MODELS_DIR).resolve(
        "response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1"
    )

    assert config.provider == "openai"
    assert config.endpoint == "openai-chat-completions"
    assert config.model == "gpt-5.6-luna"
    assert config.reasoning_effort == "low"
    assert config.temperature is None
    assert config.max_output_tokens == 4000
    assert config.max_retries == 0
    assert config.store is False
