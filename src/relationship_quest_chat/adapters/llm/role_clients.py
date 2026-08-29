"""Environment-backed factory for the split-role author clients."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import resolve_model_config
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION,
)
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

# 역할별 모델 pin 기본값은 `domain.prompting.models` 가 소유하고(§9.6), 실제 사용값은
# `RuntimeSettings` 가 환경변수 override 를 얹어 정한다. 아래 네 이름은 기존 import 경로를
# 쓰는 호출부를 위한 기본값 alias 다 — override 가 적용된 값이 필요하면
# `RuntimeSettings.from_env()` 를 읽어야 한다.
DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION
ASSESSOR_MODEL_CONFIG_VERSION = DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION
USER_FINAL_MODEL_CONFIG_VERSION = DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION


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
        """세 역할 클라이언트를 코드가 고른 모델 설정으로 만든다.

        §9.6: revision 문자열은 코드 상수로 남고(quest는 모델을 소유하지 않는다) 본문만
        콘텐츠에서 온다. 어느 모델로 호출할지는 운영 결정이지 캐릭터 콘텐츠가 아니다 —
        박세라와 이서연이 다른 모델을 쓸 이유가 없고, 모델을 하나 바꾸려고 캐릭터 번들
        전부를 재발급해야 한다면 그 자체가 소유가 잘못됐다는 신호다.

        번들에도 `modelConfigRevision`이 있지만 읽지 않는다. 그 필드는 2026-08-12
        assessor vendor A/B 때 번들별로 다른 vendor를 물리려고 들어왔고, 실험이 끝난
        뒤에도 남아 사실상 코드 상수를 덮고 있었다. A/B가 다시 필요하면 콘텐츠가 아니라
        프로세스 환경으로 라우팅한다(§9.6의 원래 방향).

        설정 **본문**은 여전히 콘텐츠 registry에서 온다. 코드는 어느 revision을 쓸지만
        고르고, baseUrl·apiKeyEnv·토큰 상한 같은 값은 그 revision의 내용이 정한다.
        키도 `GEMINI_API_KEY` 하나가 아니다 — 각 설정의 `apiKeyEnv`가 지목하는 변수를
        읽으므로 콘텐츠만으로 vendor를 갈아끼워도 잘못된 키로 호출되지 않는다.

        `.env` 적재는 여기서(호출 시점에) 한다. import는 환경을 건드리지 않는다.
        """

        load_dotenv(_REPO_ROOT / ".env")
        # `.env` 를 읽은 뒤에 해석해야 override 가 반영된다.
        pins = RuntimeSettings.from_env()
        dialogue = _role_client(
            self._source,
            pins.dialogue_model_config_version,
            langfuse_tracing=self._langfuse_tracing,
        )
        assessor = _role_client(
            self._source,
            pins.assessor_model_config_version,
            langfuse_tracing=self._langfuse_tracing,
        )
        final = _role_client(
            self._source,
            pins.final_dialogue_model_config_version,
            langfuse_tracing=self._langfuse_tracing,
        )
        user_final = _role_client(
            self._source,
            pins.user_final_model_config_version,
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
            user_final_model_config_version=pins.user_final_model_config_version,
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
