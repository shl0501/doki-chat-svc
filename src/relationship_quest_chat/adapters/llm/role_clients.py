"""Environment-backed factory for the split-role author clients."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import resolve_model_config
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.ports.author import (
    AsyncTextStreamingAuthorClient,
    AuthorClient,
    ProviderUnconfigured,
    RoleClients,
    StructuredAuthorClient,
    TextStreamingAuthorClient,
)
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

# adapters/llm/role_clients.py → repo root (one level deeper than application/pipeline.py).
_REPO_ROOT = Path(__file__).resolve().parents[4]

DIALOGUE_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"
ASSESSOR_MODEL_CONFIG_VERSION = "assessor-gemini-3-6-flash-low-v1"
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = "final-dialogue-gemini-3-6-flash-minimal-v1"


class EnvRoleClientFactory:
    """Assemble dialogue / assessor / final clients from content + process env."""

    def __init__(
        self,
        source: ContentDefinitionSource,
        *,
        langfuse_tracing: bool = False,
        require_async_dialogue: bool = False,
    ) -> None:
        self._source = source
        self._langfuse_tracing = langfuse_tracing
        self._require_async_dialogue = require_async_dialogue

    def clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients:
        """세 역할 클라이언트를 콘텐츠 registry의 모델 설정으로 만든다.

        §9.6: revision 문자열은 코드 상수로 남고(quest는 모델을 소유하지 않는다) 본문만
        콘텐츠에서 온다. 키도 더 이상 `GEMINI_API_KEY` 하나가 아니다 — 각 설정의
        `apiKeyEnv`가 지목하는 변수를 읽으므로, 콘텐츠만으로 vendor를 갈아끼워도
        잘못된 키로 호출되지 않는다.

        `.env` 적재는 여기서(호출 시점에) 한다. import는 환경을 건드리지 않는다.
        """

        load_dotenv(_REPO_ROOT / ".env")
        revisions = (
            (
                bundle.dialogue.model_config_revision,
                bundle.assessment.model_config_revision,
                bundle.final_dialogue.model_config_revision,
            )
            if bundle is not None
            else (
                DIALOGUE_MODEL_CONFIG_VERSION,
                ASSESSOR_MODEL_CONFIG_VERSION,
                FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
            )
        )
        dialogue = _role_client(self._source, revisions[0], langfuse_tracing=self._langfuse_tracing)
        assessor = _role_client(self._source, revisions[1], langfuse_tracing=self._langfuse_tracing)
        final = _role_client(self._source, revisions[2], langfuse_tracing=self._langfuse_tracing)
        user_final = _role_client(
            self._source,
            DIALOGUE_MODEL_CONFIG_VERSION,
            langfuse_tracing=self._langfuse_tracing,
        )
        if (
            bundle is not None
            and bundle.dialogue.response_schema_version == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
        ):
            if not isinstance(dialogue, TextStreamingAuthorClient):
                raise ValueError("plain-text dialogue requires TextStreamingAuthorClient")
            if self._require_async_dialogue and not isinstance(
                dialogue, AsyncTextStreamingAuthorClient
            ):
                raise ProviderUnconfigured(
                    "inline plain-text dialogue requires async provider streaming"
                )
        elif not isinstance(dialogue, StructuredAuthorClient):
            raise ValueError("structured dialogue requires StructuredAuthorClient")
        if not isinstance(assessor, StructuredAuthorClient):
            raise ValueError("assessment requires StructuredAuthorClient")
        if not isinstance(final, StructuredAuthorClient):
            raise ValueError("final dialogue requires StructuredAuthorClient")
        if not isinstance(user_final, StructuredAuthorClient):
            raise ValueError("user final message requires StructuredAuthorClient")
        return RoleClients(
            dialogue=dialogue,
            assessor=assessor,
            final=final,
            user_final=user_final,
            user_final_model_config_version=DIALOGUE_MODEL_CONFIG_VERSION,
        )


def _role_client(
    source: ContentDefinitionSource,
    config_version: str,
    *,
    langfuse_tracing: bool,
) -> AuthorClient:
    config = resolve_model_config(source, config_version)
    api_key = os.environ.get(config.api_key_env)
    if not api_key:
        raise ProviderUnconfigured(
            f"model config {config.config_version} requires environment variable "
            f"{config.api_key_env}; copy .env.example to .env and set it"
        )
    return build_author_client(
        config=config,
        api_key=api_key,
        langfuse_tracing=langfuse_tracing,
    )
