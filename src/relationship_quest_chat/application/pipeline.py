"""Build generation pipelines solely from one immutable run-content bundle."""

from __future__ import annotations

from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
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
        prior_archives: tuple[ChapterDialogueArchive, ...],
        # 이 run이 pin한 배경. 배경마다 장면 자산이 다르므로 프롬프트 자산을 여기서
        # 고른다 — 배경을 쓰지 않는 챕터는 정의가 pin한 기본 자산 그대로다.
        background: str | None = None,
    ) -> ChapterModelPipeline:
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
        carryover_policy = (
            NO_CARRYOVER_EVALUATION_POLICY
            if not prior_archives
            else SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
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
                prior_chapter_transcripts=prior_archives,
                carryover_policy=carryover_policy,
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
