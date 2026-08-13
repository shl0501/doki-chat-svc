"""POC generation assembly — quest 기반 revision 해석 → SplitModelPipeline.

`PocPipelineFactory`는 더 이상 캐릭터를 열거하지 않는다(§9.5) — 요청이 quest 해석으로
얻은 persona/relationship-profile revision을 그때그때 `ContentDefinitionSource`에서
읽고 revision 키로만 캐시한다. "누가 어떤 챕터를 겪는가"(quest)는
`domain.content.resolvers`/`domain.quest.models`가 소유하고, 이 모듈은 그 revision을
provider client·prompt compiler와 묶어 `SplitModelPipeline`을 조립하는 일만 한다.

`build_role_clients(source)` (§9.6) reads `.env`/environment only when called, never
at import time, so importing this module never touches the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from relationship_quest_chat.adapters.llm.factory import build_author_client
from relationship_quest_chat.application.split_generation import (
    R5SplitGenerationContext,
    SplitModelPipeline,
)
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.definitions import ChapterDefinition
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.resolvers import (
    resolve_model_config,
    resolve_persona_v5,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler
from relationship_quest_chat.ports.author import StructuredAuthorClient
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

_REPO_ROOT = Path(__file__).resolve().parents[3]

DIALOGUE_MODEL_CONFIG_VERSION = "dialogue-gemini-3-6-flash-minimal-v1"
ASSESSOR_MODEL_CONFIG_VERSION = "assessor-gemini-3-6-flash-low-v1"
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = "final-dialogue-gemini-3-6-flash-minimal-v1"

# writer-spoken-register-username design spec (2026-08-11): POC always compiles the r5
# dialogue/final writer in its v2 register (spoken-register norm — see
# `domain.prompting.split.SplitPromptCompiler`'s `writer_register` knob) and threads a
# partner display name into every dialogue/final prompt input. POC has no real
# user-profile lookup yet, so this constant stands in for it. It is the single seam a
# later real-profile lookup replaces: `PocPipelineFactory.__init__`'s
# `user_profile_display_name` parameter below defaults to it, and every call site reads
# the factory's `user_display_name` property rather than the literal — nothing
# downstream changes shape when the source of the value changes.
DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"


@dataclass(frozen=True, slots=True)
class PocRoleClients:
    """The three independent split-role provider clients for one POC run."""

    dialogue: StructuredAuthorClient
    assessor: StructuredAuthorClient
    final: StructuredAuthorClient


def build_role_clients(
    source: ContentDefinitionSource, bundle: SplitPromptBundle | None = None
) -> PocRoleClients:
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
    return PocRoleClients(
        dialogue=_role_client(source, revisions[0]),
        assessor=_role_client(source, revisions[1]),
        final=_role_client(source, revisions[2]),
    )


def _role_client(source: ContentDefinitionSource, config_version: str) -> StructuredAuthorClient:
    config = resolve_model_config(source, config_version)
    api_key = os.environ.get(config.api_key_env)
    if not api_key:
        raise RuntimeError(
            f"model config {config.config_version} requires environment variable "
            f"{config.api_key_env}; copy .env.example to .env and set it"
        )
    return build_author_client(config=config, api_key=api_key, langfuse_tracing=False)


class PocPipelineFactory:
    """revision 키로 persona·관계 프로필을 **지연 해석**해 run 하나의
    `SplitModelPipeline`을 조립한다.

    §9.5: 캐릭터 목록을 생성 시점에 열거하지 않는다. 예전 구현은 `R5_CHARACTER_PINS`를
    순회해 모든 캐릭터를 미리 로드했고, `app.py`의 lazy 프록시가 그 인스턴스를 영구
    캐시했다 — 그 구조에서는 새로 publish된 캐릭터가 프로세스 수명 동안 절대 나타나지
    않는다. 여기서는 요청이 준 revision으로 그때그때 해석하고 revision 키로만 캐시한다
    (`content_definitions` 행이 불변이므로 무효화가 필요 없다).
    """

    def __init__(
        self,
        clients: PocRoleClients | None,
        *,
        content_source: ContentDefinitionSource,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None:
        self._clients = clients
        self._source = content_source
        self._user_display_name = user_profile_display_name
        self._personas: dict[str, PersonaSpecV5] = {}
        self._profiles: dict[str, ChapterRelationshipProfileSpec] = {}
        # writer-spoken-register-username: POC는 언제나 r5 writer를 v2 register로
        # 컴파일한다. 컴파일러는 `contract.dialogue_policy_id`로 챕터를 내부 분기하므로
        # 인스턴스 하나를 모든 `make()`가 공유한다.
        self._legacy_compiler = SplitPromptCompiler(writer_register="v2")
        self._dynamic_clients: dict[tuple[str, str, str], PocRoleClients] = {}

    @property
    def user_display_name(self) -> str:
        return self._user_display_name

    def persona_for(self, persona_revision: str) -> PersonaSpecV5:
        persona = self._personas.get(persona_revision)
        if persona is None:
            persona = resolve_persona_v5(self._source, persona_revision)
            self._personas[persona_revision] = persona
        return persona

    def profile_for(self, profile_revision: str) -> ChapterRelationshipProfileSpec:
        profile = self._profiles.get(profile_revision)
        if profile is None:
            profile = resolve_relationship_profile(self._source, profile_revision)
            self._profiles[profile_revision] = profile
        return profile

    def make(
        self,
        *,
        persona_revision: str,
        profile_revision: str,
        chapter_id: str,
        assets: ChapterPromptAssets,
        prior_archives: tuple[ChapterDialogueArchive, ...],
        contract: ChapterContract | None = None,
        chapter_definition: ChapterDefinition | None = None,
        prompt_bundle: SplitPromptBundle | None = None,
    ) -> SplitModelPipeline:
        persona = self.persona_for(persona_revision)
        profile = self.profile_for(profile_revision)
        resolved_contract = (
            contract
            if contract is not None
            else chapter_module(chapter_id).contract_factory(assets=assets)
        )
        # publish 시점에도 검증하지만(§6.2-2), 여기서도 한 번 더 본다 — pin이 가리키는
        # 조합이 실제로 이 계약과 맞는지가 프롬프트 조립 직전의 마지막 방어선이다.
        profile.validate_for(persona=persona, contract=resolved_contract)
        carryover_policy = (
            NO_CARRYOVER_EVALUATION_POLICY
            if not prior_archives
            else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        clients = self._clients_for(prompt_bundle)
        compiler = (
            SplitPromptCompiler(
                writer_register=prompt_bundle.writer_register,
                assessor_vocabulary=prompt_bundle.assessor_vocabulary,
                assessor_model_config_version=(prompt_bundle.assessment.model_config_revision),
                bundle=prompt_bundle,
                chapter_definition=chapter_definition,
            )
            if prompt_bundle is not None
            else self._legacy_compiler
        )
        return SplitModelPipeline(
            dialogue_client=clients.dialogue,
            assessor_client=clients.assessor,
            final_dialogue_client=clients.final,
            contract=resolved_contract,
            assets=assets,
            prompt_compiler=compiler,
            r5_context=R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profile,
                prior_chapter_transcripts=prior_archives,
                carryover_policy=carryover_policy,
            ),
        )

    def _clients_for(self, bundle: SplitPromptBundle | None) -> PocRoleClients:
        if self._clients is not None:
            return self._clients
        if bundle is None:
            return build_role_clients(self._source)
        key = (
            bundle.dialogue.model_config_revision,
            bundle.assessment.model_config_revision,
            bundle.final_dialogue.model_config_revision,
        )
        clients = self._dynamic_clients.get(key)
        if clients is None:
            clients = build_role_clients(self._source, bundle)
            self._dynamic_clients[key] = clients
        return clients


__all__ = [
    "ASSESSOR_MODEL_CONFIG_VERSION",
    "DEFAULT_USER_PROFILE_DISPLAY_NAME",
    "DIALOGUE_MODEL_CONFIG_VERSION",
    "FINAL_DIALOGUE_MODEL_CONFIG_VERSION",
    "PocPipelineFactory",
    "PocRoleClients",
    "build_role_clients",
]
