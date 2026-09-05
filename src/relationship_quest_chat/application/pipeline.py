"""Build generation pipelines solely from one immutable run-content bundle."""

from __future__ import annotations

from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter_output_contracts import TurnAssessmentValidator
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClientFactory

DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION
ASSESSOR_MODEL_CONFIG_VERSION = DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION
FINAL_DIALOGUE_MODEL_CONFIG_VERSION = DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION
DEFAULT_USER_PROFILE_DISPLAY_NAME = "차성우"


class PipelineFactory:
    def __init__(
        self,
        role_clients: RoleClientFactory,
        *,
        user_profile_display_name: str = DEFAULT_USER_PROFILE_DISPLAY_NAME,
    ) -> None:
        self._role_clients = role_clients
        self._user_display_name = user_profile_display_name

    @property
    def user_display_name(self) -> str:
        return self._user_display_name

    def make(
        self,
        *,
        content: RunContentBundle,
        # 이 run이 pin한 배경. 배경마다 장면 자산이 다르므로 프롬프트 자산을 여기서
        # 고른다 — 배경을 쓰지 않는 챕터는 정의가 pin한 기본 자산 그대로다.
        background: str | None = None,
    ) -> ChapterModelPipeline:
        """콘텐츠 버전과 배경에만 의존하는 조립체를 만든다.

        선행 전사는 인자가 아니다 — 사용자별 값이 여기 들어오면 호출부의 파이프라인 캐시가
        사용자마다 갈려 히트하지 않는다. 아카이브는 생성 호출의 `prompt_input`으로 흐른다.
        """

        chapter = content.chapter
        generation = content.generation
        persona = content.character.persona
        profile = chapter.relationship_profile
        profile.validate_for(persona=persona, contract=chapter.contract)
        clients = self._role_clients.clients_for(
            prompt_bundle=chapter.prompt_bundle,
            generation_profile=generation,
        )
        assessor_config = generation.model_configs.get("assessor")
        compiler = SplitPromptCompiler(
            writer_register=chapter.prompt_bundle.writer_register,
            assessor_vocabulary=chapter.prompt_bundle.assessor_vocabulary,
            assessor_model_config_version=(
                assessor_config.config_version if assessor_config is not None else None
            ),
            bundle=chapter.prompt_bundle,
            frame=generation.prompt_frame,
            chapter_definition=chapter.definition,
        )
        # assessment 계약이 없는 챕터(자유 통화)는 검증할 assessment 자체가 없다.
        assessment_validator = (
            TurnAssessmentValidator(
                RelationshipRuleSet.for_version(
                    chapter.prompt_bundle.assessment.relationship_rule_set_version
                )
            )
            if chapter.prompt_bundle.assessment is not None
            else None
        )
        return ChapterModelPipeline(
            dialogue_client=clients.dialogue,
            assessor_client=clients.assessor,
            final_dialogue_client=clients.final,
            user_final_client=clients.user_final,
            user_final_model_config_version=clients.user_final_model_config_version,
            contract=chapter.contract,
            assets=chapter.assets_for(background),
            prompt_compiler=compiler,
            assessment_validator=assessment_validator,
            r5_context=R5SplitGenerationContext(
                persona=persona,
                relationship_profile=profile,
                required_predecessors=chapter.required_predecessors,
                chapter_uid=chapter.chapter_uid,
            ),
        )


__all__ = [
    "ASSESSOR_MODEL_CONFIG_VERSION",
    "DEFAULT_USER_PROFILE_DISPLAY_NAME",
    "DIALOGUE_MODEL_CONFIG_VERSION",
    "FINAL_DIALOGUE_MODEL_CONFIG_VERSION",
    "PipelineFactory",
]
