"""Prompt-compiler port consumed by `ChapterModelPipeline` (serving r5 compiler and the
eval legacy compiler both satisfy it structurally).

Two typed asymmetries on `SplitPromptCompilerPort`'s `compile_*` methods are
intentional — both are documented here, in one place, instead of repeated per call site:

1. `persona: PersonaSpecV5` — this port is typed r5-only because the serving-only
   `SplitPromptCompiler` requires a `PersonaSpecV5`. The eval-only
   `LegacySplitPromptCompiler` (`relationship_quest_eval.legacy.split_compiler`) accepts
   a flat r3/r4 `PersonaSpec` too at runtime — Python does not enforce parameter types at
   the call boundary, so it still satisfies this port structurally without narrowing its
   own signature.
2. `relationship_profile: ChapterRelationshipProfileSpec | None` — required in practice
   by the serving compiler, but typed `| None` because `LegacySplitPromptCompiler`
   passes `None` for its legacy (r3/r4) compile branches, which predate relationship
   profiles.

`application/chapter_generation.py`'s `ChapterModelPipeline` — the port's only consumer —
keeps the wider `PersonaSpec | PersonaSpecV5` union on its own methods (spec §2 결정 4),
precisely so it can hold either compiler behind this one port.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract, TerminalActionType
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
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
    OpeningPromptInput,
    SplitCompiledPrompt,
    UserFinalMessagePrompt,
)


class SplitPromptCompilerPort(Protocol):
    """What `ChapterModelPipeline` needs from a compiler — nothing about which
    persona lineage (r5-only vs. legacy r3/r4-and-r5) it accepts underneath. See the
    module docstring above for the two typed asymmetries this implies for callers.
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
        # See the module docstring for why this is typed r5-only.
        persona: PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[str, ...] | None = None,
        # FREE_CHAT 챕터의 archive 계보 검증에만 쓰인다(writer 경로 전용).
        chapter_uid: UUID | None = None,
    ) -> SplitCompiledPrompt: ...

    def compile_opening(
        self,
        *,
        # See the module docstring for why this is typed r5-only.
        persona: PersonaSpecV5,
        prompt_input: OpeningPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[str, ...] | None = None,
        # FREE_CHAT 챕터의 archive 계보 검증에만 쓰인다(writer 경로 전용).
        chapter_uid: UUID | None = None,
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
