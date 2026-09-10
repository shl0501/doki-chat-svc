from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


def test_response_contract_judge_config_selects_openai_chat_adapter() -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "response-contract-judge-openai-gpt-5-6-luna-low-defaulttemp-4k-v1"
    )

    client = build_author_client(config=config, api_key="test-key")

    assert isinstance(client, OpenAICompatibleChatAuthorClient)
    assert config.api_key_env == "OPENAI_API_KEY"
    assert config.temperature is None
