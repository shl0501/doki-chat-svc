"""Environment-backed factory for the split-role author clients."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.adapters.llm.fallback import routed_client
from relationship_quest_chat.adapters.llm.model_routes import ModelRoutes, resolve_model_routes
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.aggregates import GenerationProfile
from relationship_quest_chat.domain.model_config import WriterModelConfig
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

# adapters/llm/role_clients.py → repo root (one level deeper than application/pipeline.py).
_REPO_ROOT = Path(__file__).resolve().parents[4]

# Compatibility aliases for callers that import the authored default revision names.
DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION
ASSESSOR_MODEL_CONFIG_VERSION = DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION
USER_FINAL_MODEL_CONFIG_VERSION = DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION


class EnvRoleClientFactory:
    """Assemble dialogue / assessor / final clients from content + process env.

    어느 모델을 부를지는 콘텐츠가 아니라 프로세스 환경의 model route가 정한다
    (`adapters/llm/model_routes.py`). 역할마다 route의 모델을 순서대로 시도하는 client를
    조립한다. 발행된 generation profile은 번들과의 정합성 검사에만 쓴다.
    """

    def __init__(
        self,
        *,
        langfuse_tracing: bool | None = None,
        require_async_dialogue: bool = False,
        model_routes: ModelRoutes | None = None,
    ) -> None:
        """`langfuse_tracing=None` resolves from the environment at assembly time.

        The service and worker entry points construct this factory with no
        arguments, so a hardcoded default is the difference between a traced
        deployment and a blind one. Resolution happens inside `clients_for`
        because `.env` is only loaded there.

        `model_routes=None` resolves the routes from the environment on first use
        (after `.env` is loaded) and keeps them for the life of the factory — a
        route change takes effect when the process restarts.
        """

        self._langfuse_tracing = langfuse_tracing
        self._require_async_dialogue = require_async_dialogue
        self._model_routes = model_routes

    def _routes(self) -> ModelRoutes:
        if self._model_routes is None:
            self._model_routes = resolve_model_routes(
                os.environ,
                Path(os.environ["RQC_MODEL_CONFIG_DIR"])
                if os.environ.get("RQC_MODEL_CONFIG_DIR", "").strip()
                else _REPO_ROOT / "data" / "models",
            )
        return self._model_routes

    def _tracing_enabled(self) -> bool:
        if self._langfuse_tracing is not None:
            return self._langfuse_tracing
        if os.environ.get("LANGFUSE_TRACING_ENABLED", "").strip().lower() == "false":
            return False
        return bool(
            os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")
        )

    def clients_for(
        self,
        *,
        prompt_bundle: SplitPromptBundle,
        generation_profile: GenerationProfile,
    ) -> RoleClients:
        """Check bundle ↔ profile provenance, then build each role from its model route."""

        expected = {"dialogue": prompt_bundle.dialogue.model_config_revision}
        # 계약이 없는 역할은 프로필 대조도 클라이언트 조립도 하지 않는다(자유 통화).
        if prompt_bundle.assessment is not None:
            expected["assessor"] = prompt_bundle.assessment.model_config_revision
        if prompt_bundle.final_dialogue is not None:
            expected["final"] = prompt_bundle.final_dialogue.model_config_revision
        for role, revision in expected.items():
            config = generation_profile.model_configs.get(role)
            if config is None or config.config_version != revision:
                raise ValueError(f"{role} prompt provenance differs from model config")

        load_dotenv(_REPO_ROOT / ".env")
        routes = self._routes()
        langfuse_tracing = self._tracing_enabled()

        def _routed(role: str) -> AuthorClient:
            return routed_client(
                role,
                tuple(
                    (config, _role_client(config, langfuse_tracing=langfuse_tracing))
                    for config in routes[role]
                ),
            )

        dialogue = _routed("dialogue")
        assessor = _routed("assessor") if prompt_bundle.assessment is not None else None
        final = _routed("final") if prompt_bundle.final_dialogue is not None else None
        user_final = _routed("user_final")
        if (
            prompt_bundle.dialogue.response_schema_version
            == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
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
        # 계약이 없어 조립하지 않은 역할(자유 통화)은 검사 대상이 아니다.
        if assessor is not None and not isinstance(assessor, StructuredAuthorClient):
            raise ValueError("assessment requires StructuredAuthorClient")
        if final is not None and not isinstance(final, StructuredAuthorClient):
            raise ValueError("final dialogue requires StructuredAuthorClient")
        if not isinstance(user_final, StructuredAuthorClient):
            raise ValueError("user final message requires StructuredAuthorClient")
        return RoleClients(
            dialogue=dialogue,
            assessor=assessor,
            final=final,
            user_final=user_final,
            user_final_model_config_version=routes["user_final"][0].config_version,
        )


def _role_client(
    config: WriterModelConfig,
    *,
    langfuse_tracing: bool,
) -> AuthorClient:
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
