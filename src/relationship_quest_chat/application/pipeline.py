"""Generation assembly — quest 기반 revision 해석 → ChapterModelPipeline.

`PipelineFactory`는 더 이상 캐릭터를 열거하지 않는다(§9.5) — 요청이 quest 해석으로
얻은 persona/relationship-profile revision을 그때그때 `ContentDefinitionSource`에서
읽고 revision 키로만 캐시한다. "누가 어떤 챕터를 겪는가"(quest)는
`domain.content.resolvers`/`domain.quest.models`가 소유하고, 이 모듈은 그 revision을
provider client·prompt compiler와 묶어 `ChapterModelPipeline`을 조립하는 일만 한다.

역할 클라이언트는 주입된 `RoleClientFactory`가 만든다. 이 모듈은 환경을 읽지 않고
provider adapter를 직접 만들지 않는다.
"""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.definitions import ChapterDefinition
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import TurnAssessmentValidator
from relationship_quest_chat.domain.content.resolvers import (
    resolve_persona_v5,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClientFactory, RoleClients
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

# 역할별 모델 pin 기본값은 `domain.prompting.models` 가 소유하고, 실제 사용값은
# `RuntimeSettings` 가 환경변수 override 를 얹어 정한다. 아래 세 이름은 기존 import
# 경로를 쓰는 호출부(`run_support.MODEL_CONFIGS` 등)를 위한 기본값 alias 다 — override 가
# 적용된 값이 필요하면 `RuntimeSettings.from_env()` 를 읽어야 한다.
DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION
ASSESSOR_MODEL_CONFIG_VERSION = DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION

# writer-spoken-register-username design spec (2026-08-11): POC always compiles the r5
# dialogue/final writer in its v2 register (spoken-register norm — see
# `domain.prompting.split.SplitPromptCompiler`'s `writer_register` knob) and threads a
# partner display name into every dialogue/final prompt input. POC has no real
# user-profile lookup yet, so this constant stands in for it. It is the single seam a
# later real-profile lookup replaces: `PipelineFactory.__init__`'s
# `user_profile_display_name` parameter below defaults to it, and every call site reads
# the factory's `user_display_name` property rather than the literal — nothing
# downstream changes shape when the source of the value changes.
DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"


class PipelineFactory:
    """revision 키로 persona·관계 프로필을 **지연 해석**해 run 하나의
    `ChapterModelPipeline`을 조립한다.

    §9.5: 캐릭터 목록을 생성 시점에 열거하지 않는다. 예전 구현은 `R5_CHARACTER_PINS`를
    순회해 모든 캐릭터를 미리 로드했고, `app.py`의 lazy 프록시가 그 인스턴스를 영구
    캐시했다 — 그 구조에서는 새로 publish된 캐릭터가 프로세스 수명 동안 절대 나타나지
    않는다. 여기서는 요청이 준 revision으로 그때그때 해석하고 revision 키로만 캐시한다
    (`content_definitions` 행이 불변이므로 무효화가 필요 없다).
    """

    def __init__(
        self,
        role_clients: RoleClientFactory,
        *,
        content_source: ContentDefinitionSource,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None:
        self._role_clients = role_clients
        self._source = content_source
        self._user_display_name = user_profile_display_name
        self._personas: dict[str, PersonaSpecV5] = {}
        self._profiles: dict[str, ChapterRelationshipProfileSpec] = {}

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
        character_uid: UUID,
        chapter_uid: UUID,
        chapter_key: str,
        assets: ChapterPromptAssets,
        prior_archives: tuple[ChapterDialogueArchive, ...],
        contract: ChapterContract | None = None,
        chapter_definition: ChapterDefinition | None = None,
        prompt_bundle: SplitPromptBundle | None = None,
        prompt_frame: PromptFrame | None = None,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> ChapterModelPipeline:
        if prompt_bundle is None or contract is None or prompt_frame is None:
            raise ValueError(
                "pipeline requires a chapter contract, prompt bundle and prompt frame "
                f"for {chapter_uid}"
            )
        persona = self.persona_for(persona_revision)
        profile = self.profile_for(profile_revision)
        # publish 시점에도 검증하지만(§6.2-2), 여기서도 한 번 더 본다 — pin이 가리키는
        # 조합이 실제로 이 계약과 맞는지가 프롬프트 조립 직전의 마지막 방어선이다.
        profile.validate_for(persona=persona, contract=contract)
        carryover_policy = (
            NO_CARRYOVER_EVALUATION_POLICY
            if not prior_archives
            else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        )
        clients = self._clients_for(prompt_bundle)
        compiler = SplitPromptCompiler(
            writer_register=prompt_bundle.writer_register,
            assessor_vocabulary=prompt_bundle.assessor_vocabulary,
            # 모델 선택은 코드가 소유한다(§9.6). 번들의 `modelConfigRevision`은 읽지 않으며,
            # 컴파일된 프롬프트에 찍히는 pin도 provider client를 만든 것과 같은 코드 상수여야
            # 한다 — 둘이 갈리면 기록은 A 모델, 호출은 B 모델이 된다.
            assessor_model_config_version=RuntimeSettings.from_env().assessor_model_config_version,
            bundle=prompt_bundle,
            frame=prompt_frame,
            chapter_definition=chapter_definition,
        )
        # 이 run의 validator와(런타임에 넘겨질) 엔진 규칙표는 pin한 번들의
        # relationshipRuleSetVersion 하나에서 나온다. 기본값(v1)에 맡기면 13코드 번들이
        # 8코드 validator와 조용히 짝지어진다.
        assessment_validator = TurnAssessmentValidator(
            RelationshipRuleSet.for_version(prompt_bundle.assessment.relationship_rule_set_version)
        )
        return ChapterModelPipeline(
            dialogue_client=clients.dialogue,
            assessor_client=clients.assessor,
            final_dialogue_client=clients.final,
            user_final_client=clients.user_final,
            user_final_model_config_version=clients.user_final_model_config_version,
            contract=contract,
            assets=assets,
            prompt_compiler=compiler,
            assessment_validator=assessment_validator,
            r5_context=R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profile,
                prior_chapter_transcripts=prior_archives,
                carryover_policy=carryover_policy,
                required_predecessors=required_predecessors,
            ),
        )

    def _clients_for(self, bundle: SplitPromptBundle | None) -> RoleClients:
        return self._role_clients.clients_for(bundle)


__all__ = [
    "ASSESSOR_MODEL_CONFIG_VERSION",
    "DEFAULT_USER_PROFILE_DISPLAY_NAME",
    "DIALOGUE_MODEL_CONFIG_VERSION",
    "FINAL_DIALOGUE_MODEL_CONFIG_VERSION",
    "PipelineFactory",
]
