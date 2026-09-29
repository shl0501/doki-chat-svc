"""r5 전용 split runtime prompt compiler (facade).

`SplitPromptCompiler`는 `PersonaSpecV5`(+ `ChapterRelationshipProfileSpec`)만 컴파일한다.
r3/r4 flat `PersonaSpec` 컴파일 분기, 그 legacy 프롬프트 텍스트·prompt-version 상수는
`relationship_quest_eval.legacy.split_compiler`(`LegacySplitPromptCompiler`)로 이관됐다
(`docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md` §2 결정 2·4).

이 모듈은 얇은 facade다. 역할별 메시지 조립은 다음 모듈이 소유한다:

- `split_inputs`   — prompt input dataclass, `SplitCompiledPrompt`, 공용 context/metadata
- `split_versions` — r5 prompt-version 상수 + `r5_prompt_version_for`
- `split_writer`   — writer(dialogue/opening/final) 공용 메시지 헬퍼
- `split_dialogue` / `split_opening` / `split_assessment` / `split_final` — 역할별 compile

기존 import 경로(`from ...prompting.split import X`)는 모두 여기서 재수출되어 그대로 유효하다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.definitions import ChapterDefinition
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame, render_field
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    R5_PERSONA_TYPES,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split_assessment import (
    assessment_current_turn_text,
    assessment_system_contract,
    compile_assessment_prompt,
    reason_axis_matrix,
    reason_code_list,
)
from relationship_quest_chat.domain.prompting.split_dialogue import compile_dialogue_prompt
from relationship_quest_chat.domain.prompting.split_final import compile_final_dialogue_prompt
from relationship_quest_chat.domain.prompting.split_inputs import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    OpeningPromptInput,
    SplitCompiledPrompt,
    UserFinalMessagePrompt,
    compiled_prompt,
)
from relationship_quest_chat.domain.prompting.split_opening import compile_opening_prompt
from relationship_quest_chat.domain.prompting.split_versions import (
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
    R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
    R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
    R5_SOME_DATE_FINAL_PROMPT_VERSION,
    R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
    SESSION_OPENING_COMPILER_VERSION,
    r5_prompt_version_for,
)
from relationship_quest_chat.domain.prompting.split_writer import (
    dialogue_output_contract,
    dialogue_turn_block,
    opening_turn_block,
    r5_author_frame_text,
)

# Backward-compatible private aliases (tests import these by their old names).
_assessment_system_contract = assessment_system_contract
_r5_author_frame_text = r5_author_frame_text

# Transitive re-exports kept so existing `from ...split import` sites stay valid.
_TRANSITIVE_REEXPORTS = (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
)


def split_repair_messages(
    *,
    frame: PromptFrame,
    base_messages: tuple[ChatMessage, ...],
    invalid_payload: object,
    validation_details: tuple[tuple[str, str, str], ...],
) -> tuple[ChatMessage, ...]:
    """Build the one canonical provider repair prompt from auditable details."""
    invalid_payload_text = json.dumps(
        invalid_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    codes = tuple(code for code, _, _ in validation_details)
    violation_details = "; ".join(f"{path}: {message}" for _, path, message in validation_details)
    return (
        *base_messages,
        ChatMessage(ChatRole.ASSISTANT, invalid_payload_text),
        ChatMessage(
            ChatRole.USER,
            render_field(
                frame.repair.one_shot_output_repair,
                codes=", ".join(codes),
                violation_details=violation_details,
            ),
        ),
    )


class SplitPromptCompiler:
    """Compiles three independent prompt contracts for the split runtime.

    Normal dialogue deliberately has no relationship-state input. Assessment receives context for
    interpretation but owns only the current turn's evidence. Final dialogue receives an immutable
    act from the deterministic settlement.
    """

    def __init__(
        self,
        *,
        assessor_vocabulary: str | None = None,
        writer_register: str | None = None,
        # 2026-08-12 assessor vendor A/B seam (assessor-vendor-ab design): the model
        # config `compile_assessment` stamps onto every compiled assessment prompt
        # when its own `model_config_version` argument is left at its `None` default.
        # `application/chapter_generation.py`'s `assess_turn` always calls
        # `compile_assessment` without that argument, so this ctor knob is the single
        # source of truth an operator overrides to route the ASSESSOR role at a
        # different vendor while DIALOGUE/FINAL_DIALOGUE stay on Gemini.
        assessor_model_config_version: str | None = None,
        bundle: SplitPromptBundle | None = None,
        frame: PromptFrame | None = None,
        chapter_definition: ChapterDefinition | None = None,
    ) -> None:
        if bundle is None:
            raise ValueError("prompt bundle is required")
        resolved_writer_register = (
            writer_register if writer_register is not None else bundle.writer_register
        )
        resolved_assessor_vocabulary = (
            assessor_vocabulary if assessor_vocabulary is not None else bundle.assessor_vocabulary
        )
        # FREE_CHAT 번들은 assessment/finalDialogue 계약이 없다(`bundle.assessment is None`).
        # dialogue·opening 컴파일은 그 계약을 읽지 않으므로 생성자는 pin을 강제하지 않고,
        # 실제로 필요한 `compile_assessment`가 그때 거절한다.
        resolved_assessor_model_config_version = (
            assessor_model_config_version
            if assessor_model_config_version is not None
            else (None if bundle.assessment is None else bundle.assessment.model_config_revision)
        )
        if resolved_assessor_vocabulary not in {"v2", "v3", "v4", "v5"}:
            raise ValueError(f"unsupported assessor vocabulary: {resolved_assessor_vocabulary}")
        if resolved_writer_register not in {"v1", "v2", "v3"}:
            raise ValueError(f"unsupported writer register: {resolved_writer_register}")
        if bundle.writer_register != resolved_writer_register:
            raise ValueError("prompt bundle writerRegister differs from compiler")
        if bundle.assessor_vocabulary != resolved_assessor_vocabulary:
            raise ValueError("prompt bundle assessorVocabulary differs from compiler")
        if (
            chapter_definition is not None
            and chapter_definition.split_prompt_bundle_revision != bundle.revision
        ):
            raise ValueError("chapter definition pins a different prompt bundle")
        # r5-only knob: selects which reason vocabulary `split_assessment` renders
        # (see `split_assessment.assessment_response_schema`).
        self._assessor_vocabulary = resolved_assessor_vocabulary
        # r5-only knob, disjoint from `assessor_vocabulary`: selects whether
        # `split_dialogue`/`split_final` render the
        # always-on spoken-register norm (+ optional partner-name block) and mint
        # r5-v2 writer version names. Default "v1" is byte-identical to before this
        # knob existed — assessment compile paths never read this one.
        self._writer_register = resolved_writer_register
        # 2026-08-12 assessor vendor A/B seam: `compile_assessment` falls back to this
        # when its own `model_config_version` argument is left at `None` (the default
        # every real call site — including `assess_turn` — uses). The r5/modular
        # assessment compile path reads it, since the pipeline builds the assessor's
        # provider client from the same override string (single source of truth in
        # the CLI handler). `relationship_quest_eval.legacy.split_compiler.
        # LegacySplitPromptCompiler` reads the same override off its own copy for the
        # r3/r4 compile path.
        self._assessor_model_config_version = resolved_assessor_model_config_version
        if frame is None:
            raise ValueError("prompt frame is required")
        if frame.revision != bundle.effective_frame_revision:
            raise ValueError("prompt bundle pins a different frame")
        self._frame = frame
        self._bundle = bundle
        self._chapter_definition = chapter_definition

    @property
    def frame(self) -> PromptFrame:
        return self._frame

    @property
    def assessor_vocabulary(self) -> str:
        """Return the wire vocabulary selected for modular assessor prompts."""

        return self._assessor_vocabulary

    @property
    def dialogue_model_config_version(self) -> str:
        """Return the dialogue-role model pin used by every writer call."""

        return self._bundle.dialogue.model_config_revision

    def _meeting_context_fact(self, meeting_context: MeetingContext | None) -> str | None:
        if meeting_context is None or self._chapter_definition is None:
            return None
        return self._chapter_definition.scene.meeting_context_fact(meeting_context.value)

    def compile_dialogue(
        self,
        *,
        persona: R5Persona,
        prompt_input: DialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
        chapter_uid: UUID | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, R5_PERSONA_TYPES):
            raise ValueError(
                "SplitPromptCompiler is r5-only; use "
                "relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler "
                "for flat personas"
            )
        if relationship_profile is None:
            raise ValueError("r5 persona requires a relationship profile")
        if assets is None:
            raise ValueError("chapter assets are required")
        resolved_model_config_version = (
            model_config_version or self._bundle.dialogue.model_config_revision
        )
        return compile_dialogue_prompt(
            frame=self._frame,
            bundle=self._bundle,
            writer_register=self._writer_register,
            meeting_context_fact=self._meeting_context_fact,
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
            chapter_uid=chapter_uid,
        )

    def compile_opening(
        self,
        *,
        persona: R5Persona,
        prompt_input: OpeningPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
        chapter_uid: UUID | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, R5_PERSONA_TYPES):
            raise ValueError(
                "SplitPromptCompiler is r5-only; use "
                "relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler "
                "for flat personas"
            )
        if relationship_profile is None:
            raise ValueError("r5 persona requires a relationship profile")
        if assets is None:
            raise ValueError("chapter assets are required")
        if (
            self._frame.writer.opening_turn_block is None
            and self._bundle.dialogue.opening_block is None
        ):
            raise ValueError("opening prompt frame is unavailable")
        resolved_model_config_version = (
            model_config_version or self._bundle.dialogue.model_config_revision
        )
        return compile_opening_prompt(
            frame=self._frame,
            bundle=self._bundle,
            writer_register=self._writer_register,
            meeting_context_fact=self._meeting_context_fact,
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
            chapter_uid=chapter_uid,
        )

    def compile_assessment(
        self,
        *,
        persona: R5Persona,
        prompt_input: AssessmentPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if self._bundle.assessment is None:
            raise ValueError("this chapter has no assessor")
        if not isinstance(persona, R5_PERSONA_TYPES):
            raise ValueError(
                "SplitPromptCompiler is r5-only; use "
                "relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler "
                "for flat personas"
            )
        if relationship_profile is None:
            raise ValueError("r5 persona requires a relationship profile")
        if assets is None:
            raise ValueError("chapter assets are required")
        # `None` (every real call site's default, including `assess_turn` in
        # `application/chapter_generation.py`, which is never touched) falls
        # back to the instance's `assessor_model_config_version` ctor knob so a single
        # per-run override (Task 3, assessor-vendor-ab) can be set once at compiler
        # construction instead of threaded through every call site.
        resolved_model_config_version = model_config_version or self._assessor_model_config_version
        return compile_assessment_prompt(
            frame=self._frame,
            bundle=self._bundle,
            assessor_vocabulary=self._assessor_vocabulary,
            meeting_context_fact=self._meeting_context_fact,
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )

    def compile_final_dialogue(
        self,
        *,
        persona: R5Persona,
        prompt_input: FinalDialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if self._bundle.final_dialogue is None:
            raise ValueError("this chapter has no final writer")
        if not isinstance(persona, R5_PERSONA_TYPES):
            raise ValueError(
                "SplitPromptCompiler is r5-only; use "
                "relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler "
                "for flat personas"
            )
        if relationship_profile is None:
            raise ValueError("r5 persona requires a relationship profile")
        if assets is None:
            raise ValueError("chapter assets are required")
        resolved_model_config_version = (
            model_config_version or self._bundle.final_dialogue.model_config_revision
        )
        return compile_final_dialogue_prompt(
            frame=self._frame,
            bundle=self._bundle,
            writer_register=self._writer_register,
            meeting_context_fact=self._meeting_context_fact,
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )

    def repair_messages(
        self,
        *,
        base_messages: tuple[ChatMessage, ...],
        invalid_payload: object,
        validation_details: tuple[tuple[str, str, str], ...],
    ) -> tuple[ChatMessage, ...]:
        return split_repair_messages(
            frame=self._frame,
            base_messages=base_messages,
            invalid_payload=invalid_payload,
            validation_details=validation_details,
        )

    def compile_user_final_message(
        self,
        *,
        history: tuple[ChatMessage, ...],
        terminal_action: TerminalActionType,
        character_display_name: str,
        activity_display_name: str | None,
    ) -> UserFinalMessagePrompt:
        block = self._frame.user_final_message
        values = {"character_display_name": character_display_name}
        if terminal_action is TerminalActionType.USER_PROPOSE_ACTIVITY:
            values["activity_display_name"] = (
                activity_display_name or block.default_activity_display_name
            )
        action_instruction = render_field(
            block.action_instruction_for(terminal_action.value), **values
        )
        transcript_json = json.dumps(
            [message.as_dict() for message in history], ensure_ascii=False, separators=(",", ":")
        )
        messages = (
            ChatMessage(ChatRole.SYSTEM, block.system),
            ChatMessage(
                ChatRole.USER,
                render_field(
                    block.user_template,
                    character_display_name=character_display_name,
                    action_instruction=action_instruction,
                    transcript_json=transcript_json,
                ),
            ),
        )
        return UserFinalMessagePrompt(
            messages=messages,
            repair_message=ChatMessage(ChatRole.USER, block.repair),
            prompt_hash=hash_messages(messages),
        )


__all__ = [
    "R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION",
    "R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2",
    "R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION",
    "R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2",
    "R5_FIRST_DATE_FINAL_PROMPT_VERSION",
    "R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION",
    "R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION",
    "R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2",
    "R5_FIRST_MEETING_FINAL_PROMPT_VERSION",
    "R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2",
    "R5_SOME_DATE_ASSESSOR_PROMPT_VERSION",
    "R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2",
    "R5_SOME_DATE_DIALOGUE_PROMPT_VERSION",
    "R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2",
    "R5_SOME_DATE_FINAL_PROMPT_VERSION",
    "R5_SOME_DATE_FINAL_PROMPT_VERSION_V2",
    "AssessmentPromptInput",
    "DialoguePromptInput",
    "OpeningPromptInput",
    "SESSION_OPENING_COMPILER_VERSION",
    "FinalDialoguePromptInput",
    "SplitCompiledPrompt",
    "SplitPromptCompiler",
    "UserFinalMessagePrompt",
    "assessment_current_turn_text",
    "compiled_prompt",
    "compiler_for_bundle",
    "dialogue_output_contract",
    "dialogue_turn_block",
    "opening_turn_block",
    "r5_author_frame_text",
    "r5_prompt_version_for",
    "reason_axis_matrix",
    "reason_code_list",
    "split_repair_messages",
]


def compiler_for_bundle(
    bundle: SplitPromptBundle,
    frame: PromptFrame,
    *,
    chapter_definition: ChapterDefinition | None = None,
    **kwargs: Any,
) -> SplitPromptCompiler:
    """Build a compiler whose knobs match a published (or test-replaced) bundle."""

    writer_register = kwargs.pop("writer_register", bundle.writer_register)
    assessor_vocabulary = kwargs.pop("assessor_vocabulary", bundle.assessor_vocabulary)
    if (
        writer_register != bundle.writer_register
        or assessor_vocabulary != bundle.assessor_vocabulary
    ):
        bundle = replace(
            bundle,
            writer_register=writer_register,
            assessor_vocabulary=assessor_vocabulary,
        )
    return SplitPromptCompiler(
        writer_register=writer_register,
        assessor_vocabulary=assessor_vocabulary,
        bundle=bundle,
        frame=frame,
        chapter_definition=chapter_definition,
        **kwargs,
    )
