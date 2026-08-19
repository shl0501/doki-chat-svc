"""Prompt-compiler port consumed by `ChapterModelPipeline` (serving r5 compiler and the
eval legacy compiler both satisfy it structurally).
"""

from __future__ import annotations

from typing import Protocol

from relationship_quest_chat.domain.chapter.contract import ChapterContract, TerminalActionType
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
)
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.models import ChatMessage
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
    UserFinalMessagePrompt,
)


class SplitPromptCompilerPort(Protocol):
    """What `ChapterModelPipeline` needs from a compiler — nothing about which
    persona lineage (r5-only vs. legacy r3/r4-and-r5) it accepts underneath.
    """

    @property
    def frame(self) -> PromptFrame: ...

    @property
    def dialogue_model_config_version(self) -> str: ...

    @property
    def assessor_vocabulary(self) -> str: ...

    def compile_dialogue(
        self,
        *,
        # Typed as the r5 persona serving's concrete `SplitPromptCompiler` requires;
        # a legacy compiler still accepts a flat `PersonaSpec` at runtime (Python does
        # not enforce this at the call boundary), so `LegacySplitPromptCompiler`
        # satisfies this port structurally without narrowing its own signature.
        persona: PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        beat_variant: str | None = None,
        todays_activity: ActivityCandidate | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[str, ...] | None = None,
    ) -> SplitCompiledPrompt: ...

    def compile_assessment(
        self,
        *,
        persona: PersonaSpecV5,
        prompt_input: AssessmentPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[str, ...] | None = None,
    ) -> SplitCompiledPrompt: ...

    def compile_final_dialogue(
        self,
        *,
        persona: PersonaSpecV5,
        prompt_input: FinalDialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[str, ...] | None = None,
    ) -> SplitCompiledPrompt: ...

    def repair_messages(
        self,
        *,
        base_messages: tuple[ChatMessage, ...],
        invalid_payload: object,
        validation_details: tuple[tuple[str, str, str], ...],
    ) -> tuple[ChatMessage, ...]: ...

    def compile_user_final_message(
        self,
        *,
        history: tuple[ChatMessage, ...],
        terminal_action: TerminalActionType,
        character_display_name: str,
        activity_display_name: str | None,
    ) -> UserFinalMessagePrompt: ...


__all__ = ["SplitPromptCompilerPort"]
