"""r5 전용 split runtime prompt compiler.

`SplitPromptCompiler`는 `PersonaSpecV5`(+ `ChapterRelationshipProfileSpec`)만 컴파일한다.
r3/r4 flat `PersonaSpec` 컴파일 분기, 그 legacy 프롬프트 텍스트·prompt-version 상수는
`relationship_quest_eval.legacy.split_compiler`(`LegacySplitPromptCompiler`)로 이관됐다
(`docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md` §2 결정 2·4).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.definitions import ChapterDefinition
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_JSON_SCHEMA,
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
    FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
    FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame, render_field
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
)
from relationship_quest_chat.domain.prompting.modular_frames import (
    ResolvedCharacterContext,
    render_current_relationship_context,
    render_fixed_persona_v5,
    render_prior_chapter_messages,
    resolve_character_context,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION = "first-meeting-dialogue-writer-r5-v1"
R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION = "first-meeting-turn-assessor-r5-v1"
R5_FIRST_MEETING_FINAL_PROMPT_VERSION = "first-meeting-final-dialogue-writer-r5-v1"
R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION = "first-date-dialogue-writer-r5-v1"
R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION = "first-date-turn-assessor-r5-v1"
R5_FIRST_DATE_FINAL_PROMPT_VERSION = "first-date-final-dialogue-writer-r5-v1"
R5_SOME_DATE_DIALOGUE_PROMPT_VERSION = "some-date-dialogue-writer-r5-v1"
R5_SOME_DATE_ASSESSOR_PROMPT_VERSION = "some-date-turn-assessor-r5-v1"
R5_SOME_DATE_FINAL_PROMPT_VERSION = "some-date-final-dialogue-writer-r5-v1"

# 2026-08-10 vocabulary knob (assessor-v3-reason-axis-rebalance design spec): the
# rebalanced r5 assessor body is a different wire, so it mints its own version name —
# the same string can never point at two different bodies. The body itself is the
# published split prompt bundle's `assessment.contract` (naming deliberately does not
# line up with rule-set or legacy prompt-version numbers).
R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2 = "first-meeting-turn-assessor-r5-v2"
R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2 = "first-date-turn-assessor-r5-v2"
R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2 = "some-date-turn-assessor-r5-v2"

# 2026-08-11 writer_register knob (writer-spoken-register-username design spec): the
# spoken-register norm (+ optional partner-name block) is a different writer wire, so
# it mints its own version name on the same "one string names exactly one wire" rule
# the assessor vocabulary knob follows. Assessment never reads this knob. See
# `_r5_author_frame_text` for the full contract.
R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2 = "first-meeting-dialogue-writer-r5-v2"
R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2 = "first-meeting-final-dialogue-writer-r5-v2"
R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2 = "first-date-dialogue-writer-r5-v2"
R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2 = "first-date-final-dialogue-writer-r5-v2"
R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2 = "some-date-dialogue-writer-r5-v2"
R5_SOME_DATE_FINAL_PROMPT_VERSION_V2 = "some-date-final-dialogue-writer-r5-v2"

# Anchor for the frame's shared reason prose inside the published assessor contract.
# The bundle owns the section headers, so the compiler inserts under this one instead
# of appending after the contract (which would land the prose past [TOPIC_EVIDENCE]).
_RELATIONSHIP_EVIDENCE_MARKER = "[RELATIONSHIP_EVIDENCE]\n"

SESSION_OPENING_COMPILER_VERSION = "session-opening-v1"


@dataclass(frozen=True, slots=True)
class DialoguePromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    current_user_message: str
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    # Optional partner display name (writer-spoken-register-username design spec).
    # Only rendered by the r5 writer compile paths when the compiler's
    # `writer_register="v2"` — see `_r5_author_frame_text`. Defaults to None so every
    # existing constructor call stays valid.
    user_display_name: str | None = None

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.current_user_message.strip():
            raise ValueError("current user message must not be empty")
        _validate_user_display_name(self.user_display_name)


@dataclass(frozen=True, slots=True)
class OpeningPromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    user_display_name: str | None = None

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=(),
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        _validate_user_display_name(self.user_display_name)


@dataclass(frozen=True, slots=True)
class AssessmentPromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    current_user_message: str
    character_dialogue: str
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.current_user_message.strip() or not self.character_dialogue.strip():
            raise ValueError("assessment source messages must not be empty")


@dataclass(frozen=True, slots=True)
class FinalDialoguePromptInput:
    chapter_key: str
    scene_key: str
    meeting_context: MeetingContext | None
    history: tuple[ChatMessage, ...]
    user_proposal: str
    outcome: ChapterOutcome
    required_character_act: ObjectiveAct
    response_context: str
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...] = ()
    # See DialoguePromptInput.user_display_name — same optional partner-name field,
    # threaded independently through the final writer compile path.
    user_display_name: str | None = None

    def __post_init__(self) -> None:
        _validate_common_input(
            chapter_key=self.chapter_key,
            scene_key=self.scene_key,
            history=self.history,
        )
        _validate_prior_chapter_transcripts(self.prior_chapter_transcripts)
        if not self.user_proposal.strip() or not self.response_context.strip():
            raise ValueError("final proposal and response context must not be empty")
        # A binary outcome does not name the act. PASS takes an accepting act;
        # FAIL is narrated as either a defer or a decline, and which one it is
        # comes from the settlement, not from the outcome.
        allowed = {
            ChapterOutcome.PASS: {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION},
            ChapterOutcome.FAIL: {ObjectiveAct.DEFER, ObjectiveAct.DECLINE},
        }
        if self.required_character_act not in allowed[self.outcome]:
            raise ValueError("outcome and required character act contradict")
        _validate_user_display_name(self.user_display_name)


@dataclass(frozen=True, slots=True)
class SplitCompiledPrompt:
    messages: tuple[ChatMessage, ...]
    prompt_version: str
    response_schema_version: str
    response_schema: dict[str, Any] | None
    model_config_version: str
    prompt_hash: str
    persona_revision: str | None = None
    persona_digest: str | None = None
    relationship_profile_revision: str | None = None
    relationship_profile_digest: str | None = None
    transcript_policy_version: str | None = None
    prior_chapter_uids: tuple[str, ...] = ()
    prior_archive_digests: tuple[str, ...] = ()
    prior_transcript_message_count: int = 0
    current_history_message_count: int = 0
    prompt_frame_revision: str | None = None
    prompt_frame_digest: str | None = None


@dataclass(frozen=True, slots=True)
class UserFinalMessagePrompt:
    messages: tuple[ChatMessage, ...]
    repair_message: ChatMessage
    prompt_hash: str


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
        resolved_assessor_model_config_version = (
            assessor_model_config_version
            if assessor_model_config_version is not None
            else bundle.assessment.model_config_revision
        )
        if resolved_assessor_vocabulary not in {"v2", "v3"}:
            raise ValueError(f"unsupported assessor vocabulary: {resolved_assessor_vocabulary}")
        if resolved_writer_register not in {"v1", "v2"}:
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
        # r5-only knob: selects which reason vocabulary `_compile_modular_assessment`
        # renders (see `_assessment_response_schema`).
        self._assessor_vocabulary = resolved_assessor_vocabulary
        # r5-only knob, disjoint from `assessor_vocabulary`: selects whether
        # `_compile_modular_dialogue`/`_compile_modular_final_dialogue` render the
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
        persona: PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, PersonaSpecV5):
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
        return self._compile_modular_dialogue(
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )

    def compile_opening(
        self,
        *,
        persona: PersonaSpecV5,
        prompt_input: OpeningPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, PersonaSpecV5):
            raise ValueError(
                "SplitPromptCompiler is r5-only; use "
                "relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler "
                "for flat personas"
            )
        if relationship_profile is None:
            raise ValueError("r5 persona requires a relationship profile")
        if assets is None:
            raise ValueError("chapter assets are required")
        if self._frame.writer.opening_turn_block is None:
            raise ValueError("opening prompt frame is unavailable")
        resolved_model_config_version = (
            model_config_version or self._bundle.dialogue.model_config_revision
        )
        return self._compile_modular_opening(
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )

    def compile_assessment(
        self,
        *,
        persona: PersonaSpecV5,
        prompt_input: AssessmentPromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, PersonaSpecV5):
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
        return self._compile_modular_assessment(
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
        persona: PersonaSpecV5,
        prompt_input: FinalDialoguePromptInput,
        relationship_profile: ChapterRelationshipProfileSpec,
        contract: ChapterContract,
        assets: ChapterPromptAssets | None = None,
        model_config_version: str | None = None,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        if not isinstance(persona, PersonaSpecV5):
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
        return self._compile_modular_final_dialogue(
            persona=persona,
            relationship_profile=relationship_profile,
            prompt_input=prompt_input,
            contract=contract,
            assets=assets,
            model_config_version=resolved_model_config_version,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )

    def _compile_modular_dialogue(
        self,
        *,
        persona: PersonaSpecV5,
        relationship_profile: ChapterRelationshipProfileSpec,
        prompt_input: DialoguePromptInput,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        model_config_version: str,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        context = _resolve_modular_context(
            persona=persona,
            relationship_profile=relationship_profile,
            contract=contract,
            assets=assets,
            prompt_input=prompt_input,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )
        author_acceptance, service_acceptance, output_acceptance = (
            self._frame.writer.author_acceptance,
            self._frame.writer.service_acceptance,
            self._frame.writer.output_acceptance,
        )
        messages = (
            ChatMessage(
                ChatRole.USER,
                _r5_author_frame_text(
                    frame=self._frame,
                    display_name=persona.display_name,
                    writer_register=self._writer_register,
                    user_display_name=prompt_input.user_display_name,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, author_acceptance),
            ChatMessage(ChatRole.SYSTEM, render_fixed_persona_v5(persona)),
            *render_prior_chapter_messages(context.prior_chapter_transcripts),
            ChatMessage(
                ChatRole.SYSTEM,
                render_current_relationship_context(
                    context,
                    past_to_current_rules=self._frame.context.past_to_current_rules,
                    meeting_context=prompt_input.meeting_context,
                    meeting_context_fact_override=self._meeting_context_fact(
                        prompt_input.meeting_context
                    ),
                ),
            ),
            ChatMessage(
                ChatRole.USER,
                self._bundle.dialogue.contract + "\n\n" + self._frame.writer.loop_application_rules,
            ),
            ChatMessage(ChatRole.ASSISTANT, service_acceptance),
            ChatMessage(
                ChatRole.USER,
                dialogue_output_contract(
                    self._frame,
                    schema_version=self._bundle.dialogue.response_schema_version,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, output_acceptance),
            *prompt_input.history,
            ChatMessage(
                ChatRole.SYSTEM,
                "[CURRENT_BEAT / WRITE_CURRENT_TURN]\n"
                + dialogue_turn_block(
                    frame=self._frame,
                    persona=persona,
                ),
            ),
            ChatMessage(ChatRole.USER, prompt_input.current_user_message.strip()),
        )
        return compiled_prompt(
            messages=messages,
            prompt_version=self._bundle.dialogue.prompt_version,
            response_schema_version=self._bundle.dialogue.response_schema_version,
            response_schema=(
                None
                if self._bundle.dialogue.response_schema_version
                == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
                else CHARACTER_DIALOGUE_JSON_SCHEMA
            ),
            model_config_version=model_config_version,
            prompt_frame_revision=self._frame.revision,
            prompt_frame_digest=self._frame.source_digest,
            **_modular_metadata(context, history=prompt_input.history),
        )

    def _compile_modular_opening(
        self,
        *,
        persona: PersonaSpecV5,
        relationship_profile: ChapterRelationshipProfileSpec,
        prompt_input: OpeningPromptInput,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        model_config_version: str,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        context = _resolve_modular_context(
            persona=persona,
            relationship_profile=relationship_profile,
            contract=contract,
            assets=assets,
            prompt_input=prompt_input,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )
        author_acceptance, service_acceptance, output_acceptance = (
            self._frame.writer.author_acceptance,
            self._frame.writer.service_acceptance,
            self._frame.writer.output_acceptance,
        )
        messages = (
            ChatMessage(
                ChatRole.USER,
                _r5_author_frame_text(
                    frame=self._frame,
                    display_name=persona.display_name,
                    writer_register=self._writer_register,
                    user_display_name=prompt_input.user_display_name,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, author_acceptance),
            ChatMessage(ChatRole.SYSTEM, render_fixed_persona_v5(persona)),
            *render_prior_chapter_messages(context.prior_chapter_transcripts),
            ChatMessage(
                ChatRole.SYSTEM,
                render_current_relationship_context(
                    context,
                    past_to_current_rules=self._frame.context.past_to_current_rules,
                    meeting_context=prompt_input.meeting_context,
                    meeting_context_fact_override=self._meeting_context_fact(
                        prompt_input.meeting_context
                    ),
                ),
            ),
            ChatMessage(ChatRole.USER, self._bundle.dialogue.contract),
            ChatMessage(ChatRole.ASSISTANT, service_acceptance),
            ChatMessage(
                ChatRole.USER,
                dialogue_output_contract(
                    self._frame,
                    schema_version=self._bundle.dialogue.response_schema_version,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, output_acceptance),
            ChatMessage(
                ChatRole.USER,
                "[CURRENT_BEAT / WRITE_SESSION_OPENING]\n"
                + opening_turn_block(frame=self._frame, persona=persona),
            ),
        )
        return compiled_prompt(
            messages=messages,
            prompt_version=(
                f"{self._bundle.dialogue.prompt_version}"
                f"+{SESSION_OPENING_COMPILER_VERSION}+{self._frame.revision}"
            ),
            response_schema_version=self._bundle.dialogue.response_schema_version,
            response_schema=(
                None
                if self._bundle.dialogue.response_schema_version
                == CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION
                else CHARACTER_DIALOGUE_JSON_SCHEMA
            ),
            model_config_version=model_config_version,
            prompt_frame_revision=self._frame.revision,
            prompt_frame_digest=self._frame.source_digest,
            **_modular_metadata(context, history=()),
        )

    def _compile_modular_assessment(
        self,
        *,
        persona: PersonaSpecV5,
        relationship_profile: ChapterRelationshipProfileSpec,
        prompt_input: AssessmentPromptInput,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        model_config_version: str,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        context = _resolve_modular_context(
            persona=persona,
            relationship_profile=relationship_profile,
            contract=contract,
            assets=assets,
            prompt_input=prompt_input,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )
        assessor_contract_text = self._bundle.assessment.contract
        prompt_version = self._bundle.assessment.prompt_version
        response_schema = _assessment_response_schema(
            contract.dialogue_policy_id,
            vocabulary=self._assessor_vocabulary,
        )
        matrix_rules = (
            RelationshipRuleSet.v2()
            if self._assessor_vocabulary == "v3"
            else RelationshipRuleSet.bootstrap()
        )
        current_pair = json.dumps(
            {
                "characterDialogue": prompt_input.character_dialogue.strip(),
                "userMessage": prompt_input.current_user_message.strip(),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        messages = (
            ChatMessage(ChatRole.SYSTEM, render_fixed_persona_v5(persona)),
            *render_prior_chapter_messages(context.prior_chapter_transcripts),
            ChatMessage(
                ChatRole.SYSTEM,
                render_current_relationship_context(
                    context,
                    past_to_current_rules=self._frame.context.past_to_current_rules,
                    meeting_context=prompt_input.meeting_context,
                    meeting_context_fact_override=self._meeting_context_fact(
                        prompt_input.meeting_context
                    ),
                ),
            ),
            ChatMessage(
                ChatRole.SYSTEM,
                _assessment_system_contract(self._frame, assessor_contract_text),
            ),
            *prompt_input.history,
            ChatMessage(
                ChatRole.USER,
                assessment_current_turn_text(
                    current_pair,
                    frame=self._frame,
                    # Must track `_assessor_vocabulary`: the near-output matrix has to
                    # match the published bundle's reason vocabulary, or the prompt
                    # would show two different rule sets to the model.
                    rules=matrix_rules,
                ),
            ),
        )
        return compiled_prompt(
            messages=messages,
            prompt_version=prompt_version,
            response_schema_version=self._bundle.assessment.response_schema_version,
            response_schema=response_schema,
            model_config_version=model_config_version,
            prompt_frame_revision=self._frame.revision,
            prompt_frame_digest=self._frame.source_digest,
            **_modular_metadata(context, history=prompt_input.history),
        )

    def _compile_modular_final_dialogue(
        self,
        *,
        persona: PersonaSpecV5,
        relationship_profile: ChapterRelationshipProfileSpec,
        prompt_input: FinalDialoguePromptInput,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        model_config_version: str,
        carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        required_predecessors: tuple[UUID, ...] | None = None,
    ) -> SplitCompiledPrompt:
        context = _resolve_modular_context(
            persona=persona,
            relationship_profile=relationship_profile,
            contract=contract,
            assets=assets,
            prompt_input=prompt_input,
            carryover_policy=carryover_policy,
            required_predecessors=required_predecessors,
        )
        author_acceptance, service_acceptance, output_acceptance = (
            self._frame.writer.author_acceptance,
            self._frame.writer.service_acceptance,
            self._frame.writer.output_acceptance,
        )
        final_contract = (
            _bundle_final_settlement_contract(prompt_input, self._bundle, self._frame)
            + "\n\n"
            + self._frame.final_dialogue.loop_priority
        )
        output_contract = render_field(
            self._frame.final_dialogue.output_contract,
            schema_version=FINAL_CHAPTER_DIALOGUE_SCHEMA_VERSION,
            required_act=prompt_input.required_character_act.value,
            character_name=persona.display_name,
        )
        messages = (
            ChatMessage(
                ChatRole.USER,
                _r5_author_frame_text(
                    frame=self._frame,
                    display_name=persona.display_name,
                    writer_register=self._writer_register,
                    user_display_name=prompt_input.user_display_name,
                ),
            ),
            ChatMessage(ChatRole.ASSISTANT, author_acceptance),
            ChatMessage(ChatRole.SYSTEM, render_fixed_persona_v5(persona)),
            *render_prior_chapter_messages(context.prior_chapter_transcripts),
            ChatMessage(
                ChatRole.SYSTEM,
                render_current_relationship_context(
                    context,
                    past_to_current_rules=self._frame.context.past_to_current_rules,
                    meeting_context=prompt_input.meeting_context,
                    meeting_context_fact_override=self._meeting_context_fact(
                        prompt_input.meeting_context
                    ),
                ),
            ),
            ChatMessage(ChatRole.USER, final_contract),
            ChatMessage(ChatRole.ASSISTANT, service_acceptance),
            ChatMessage(ChatRole.USER, output_contract),
            ChatMessage(ChatRole.ASSISTANT, output_acceptance),
            *prompt_input.history,
            ChatMessage(ChatRole.SYSTEM, self._frame.final_dialogue.write_final_turn),
            ChatMessage(ChatRole.USER, prompt_input.user_proposal.strip()),
        )
        response_schema = {
            **FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA,
            "properties": {
                **FINAL_CHAPTER_DIALOGUE_JSON_SCHEMA["properties"],
                "requiredCharacterAct": {"const": prompt_input.required_character_act.value},
            },
        }
        return compiled_prompt(
            messages=messages,
            prompt_version=self._bundle.final_dialogue.prompt_version,
            response_schema_version=self._bundle.final_dialogue.response_schema_version,
            response_schema=response_schema,
            model_config_version=model_config_version,
            prompt_frame_revision=self._frame.revision,
            prompt_frame_digest=self._frame.source_digest,
            **_modular_metadata(context, history=prompt_input.history),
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


_R5_PROMPT_VERSIONS: dict[str, dict[str, str]] = {
    "first-meeting-v1": {
        "dialogue": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
        "final": R5_FIRST_MEETING_FINAL_PROMPT_VERSION,
    },
    "first-date-v1": {
        "dialogue": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        "final": R5_FIRST_DATE_FINAL_PROMPT_VERSION,
    },
    "some-date-v1": {
        "dialogue": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION,
        "assessment": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
        "final": R5_SOME_DATE_FINAL_PROMPT_VERSION,
    },
}

# `vocabulary="v3"` assessment-only override for `r5_prompt_version_for`. There is no
# dialogue/final counterpart (yet) — those kinds still resolve solely through
# `_R5_PROMPT_VERSIONS` regardless of vocabulary.
_R5_ASSESSOR_PROMPT_VERSIONS_V2: dict[str, str] = {
    "first-meeting-v1": R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    "first-date-v1": R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    "some-date-v1": R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
}

# `writer_register="v2"` dialogue/final-only override for `r5_prompt_version_for` —
# the writer-lineage mirror of `_R5_ASSESSOR_PROMPT_VERSIONS_V2` above. There is no
# assessment counterpart: assessment never reads `writer_register`.
_R5_WRITER_PROMPT_VERSIONS_V2: dict[str, dict[str, str]] = {
    "first-meeting-v1": {
        "dialogue": R5_FIRST_MEETING_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_FIRST_MEETING_FINAL_PROMPT_VERSION_V2,
    },
    "first-date-v1": {
        "dialogue": R5_FIRST_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_FIRST_DATE_FINAL_PROMPT_VERSION_V2,
    },
    "some-date-v1": {
        "dialogue": R5_SOME_DATE_DIALOGUE_PROMPT_VERSION_V2,
        "final": R5_SOME_DATE_FINAL_PROMPT_VERSION_V2,
    },
}


def _assessment_response_schema(policy_id: str, *, vocabulary: str) -> dict[str, Any]:
    if policy_id == "first-date-v1":
        return (
            FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            if vocabulary == "v3"
            else FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA
        )
    if policy_id in {"first-meeting-v1", "some-date-v1"}:
        return (
            TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            if vocabulary == "v3"
            else TURN_ASSESSMENT_JSON_SCHEMA
        )
    raise ValueError(f"unsupported dialogue policy id: {policy_id}")


def dialogue_output_contract(frame: PromptFrame, *, schema_version: str) -> str:
    return render_field(frame.writer.dialogue_output_contract, schema_version=schema_version)


def r5_prompt_version_for(
    policy_id: str,
    *,
    kind: str,
    vocabulary: str = "v2",
    writer_register: str = "v1",
) -> str:
    """Look up the r5 prompt-version name for a compile responsibility.

    `vocabulary` only changes anything for `kind="assessment"` — the rebalanced (v3)
    body (the published split prompt bundle's `assessment.contract`) mints its own
    r5-v2 name. `writer_register` only changes anything for `kind in {"dialogue",
    "final"}` — the spoken-register writer body (see `_r5_author_frame_text`) mints
    its own r5-v2 name. The two knobs are independent axes over disjoint `kind`
    values, so requesting the "wrong" one for a given `kind` is rejected rather than
    silently answered with the unrelated v1 name.
    """
    if vocabulary not in {"v2", "v3"}:
        raise ValueError(f"unsupported assessor vocabulary: {vocabulary}")
    if writer_register not in {"v1", "v2"}:
        raise ValueError(f"unsupported writer register: {writer_register}")
    if vocabulary == "v3":
        if kind != "assessment":
            raise ValueError(
                "unsupported r5 prompt binding: "
                f"policy_id={policy_id}, kind={kind}, vocabulary={vocabulary}"
            )
        try:
            return _R5_ASSESSOR_PROMPT_VERSIONS_V2[policy_id]
        except KeyError as error:
            raise ValueError(
                f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
            ) from error
    if writer_register == "v2":
        if kind not in {"dialogue", "final"}:
            raise ValueError(
                "unsupported r5 prompt binding: "
                f"policy_id={policy_id}, kind={kind}, writer_register={writer_register}"
            )
        try:
            return _R5_WRITER_PROMPT_VERSIONS_V2[policy_id][kind]
        except KeyError as error:
            raise ValueError(
                f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
            ) from error
    try:
        return _R5_PROMPT_VERSIONS[policy_id][kind]
    except KeyError as error:
        raise ValueError(
            f"unsupported r5 prompt binding: policy_id={policy_id}, kind={kind}"
        ) from error


# ---------------------------------------------------------------------------
# writer-spoken-register-username design spec (2026-08-11): the r5 writer (dialogue +
# final) author-role frame gains an always-on spoken-register norm and an optional
# partner-name block once `writer_register="v2"`. Both are appended to the SAME
# author-frame message `frame.writer.author_frame` already renders (that field is also
# the legacy, non-r5 writer's author frame body source and must stay byte-identical),
# and assessment never renders the author frame or this helper at all, so neither axis
# can leak into an assessor render.
# ---------------------------------------------------------------------------


def _r5_author_frame_text(
    *,
    frame: PromptFrame,
    display_name: str,
    writer_register: str,
    user_display_name: str | None,
) -> str:
    """Author-role frame text for the r5 dialogue/final writer compile paths.

    `writer_register="v1"` (default) returns `frame.writer.author_frame` rendered
    unchanged — byte-identical to every render from before this knob existed.
    `writer_register="v2"` appends the always-on spoken-register norm
    (`frame.writer.spoken_register_norm`) and, only when `user_display_name` is set, a
    short partner-naming block (`frame.writer.partner_name_block`). The two v2
    features are independently gate-able (norm always renders under v2; the name
    block only when supplied), but both still resolve to exactly one prompt-version
    string (r5-v2) — see `r5_prompt_version_for`.

    A `user_display_name` supplied while `writer_register="v1"` is rejected rather
    than silently dropped: that combination can only mean the caller forgot to opt
    into v2, and dropping it silently would hide a real wiring bug.
    """
    if writer_register not in {"v1", "v2"}:
        raise ValueError(f"unsupported writer register: {writer_register}")
    text = render_field(frame.writer.author_frame, character_name=display_name)
    if writer_register == "v1":
        if user_display_name is not None:
            raise ValueError(
                'user_display_name requires writer_register="v2" (got writer_register="v1")'
            )
        return text
    blocks = [text, frame.writer.spoken_register_norm]
    if user_display_name:
        blocks.append(
            render_field(frame.writer.partner_name_block, user_display_name=user_display_name)
        )
    return "\n\n".join(blocks)


def dialogue_turn_block(
    *,
    frame: PromptFrame,
    persona: PersonaSpecV5,
) -> str:
    return render_field(frame.writer.normal_turn_block, character_name=persona.display_name)


def opening_turn_block(
    *,
    frame: PromptFrame,
    persona: PersonaSpecV5,
) -> str:
    if frame.writer.opening_turn_block is None:
        raise ValueError("opening prompt frame is unavailable")
    return render_field(frame.writer.opening_turn_block, character_name=persona.display_name)


def _bundle_final_settlement_contract(
    prompt_input: FinalDialoguePromptInput, bundle: SplitPromptBundle, frame: PromptFrame
) -> str:
    header = "[FINAL_SETTLEMENT_CONTRACT]\n"
    if bundle.final_dialogue.response_focus is not None:
        header += (
            render_field(
                frame.final_dialogue.response_focus_template,
                response_focus=bundle.final_dialogue.response_focus,
            )
            + "\n"
        )
    return (
        header
        + bundle.final_dialogue.contract
        + "\n"
        + f"- outcome={prompt_input.outcome.value}\n"
        + f"- requiredCharacterAct={prompt_input.required_character_act.value}\n"
        + f"- responseContext={prompt_input.response_context.strip()}"
    )


def _assessment_system_contract(frame: PromptFrame, contract_text: str) -> str:
    """Assessor SYSTEM blob: bundle contract with frame semantics inlined, boundary.

    The shared reason prose is relationship-evidence guidance, so it has to sit
    under the contract's `[RELATIONSHIP_EVIDENCE]` header — appending it to the
    whole contract would push it past `[TOPIC_EVIDENCE]` and leave bundles whose
    local bullets all moved to the frame shipping an empty section header.

    A frame that authors no `reasonSemantics` must produce exactly the pre-slot
    string, so the empty case is skipped rather than joined as a blank part.
    """
    semantics = frame.assessment.reason_semantics
    if semantics.strip():
        contract_text = _inline_reason_semantics(contract_text, semantics)
    return contract_text + "\n\n" + frame.assessment.archive_boundary


def _inline_reason_semantics(contract_text: str, semantics: str) -> str:
    """Insert frame semantics right after the contract's relationship-evidence header.

    Fails loudly instead of appending: a contract without the anchor would silently
    serve the shared bullets under the wrong section.
    """
    marker = _RELATIONSHIP_EVIDENCE_MARKER
    index = contract_text.find(marker)
    if index < 0:
        raise ValueError(
            "assessor contract is missing the "
            f"{marker.strip()} header required to place frame reasonSemantics"
        )
    cut = index + len(marker)
    body = semantics if semantics.endswith("\n") else semantics + "\n"
    return contract_text[:cut] + body + contract_text[cut:]


def assessment_current_turn_text(
    current_pair: str,
    *,
    frame: PromptFrame,
    rules: RelationshipRuleSet | None = None,
) -> str:
    head = f"[CURRENT_COMMITTED_TURN]\n{current_pair}\n\n"
    tail = frame.assessment.current_turn_tail
    return (
        head
        + reason_axis_matrix(
            rules or RelationshipRuleSet.bootstrap(),
            intro=frame.assessment.reason_axis_matrix_intro,
        )
        + "\n\n"
        + tail
    )


def reason_axis_matrix(rules: RelationshipRuleSet, *, intro: str) -> str:
    axis_order = tuple(RelationshipAxis)
    lines = []
    for rule in rules.reason_rules:
        allowed = "|".join(axis.value for axis in axis_order if axis in rule.allowed_axes)
        forbidden = "|".join(axis.value for axis in axis_order if axis not in rule.allowed_axes)
        direction = "UP" if rule.polarity is ReasonPolarity.POSITIVE else "DOWN"
        lines.append(
            f"- {rule.code}: {direction}, 축은 {allowed}만 허용, "
            f"최대 {rule.max_magnitude.value}. 금지 축: {forbidden}."
        )
    return intro + "\n".join(lines)


def _resolve_modular_context(
    *,
    persona: PersonaSpecV5,
    relationship_profile: ChapterRelationshipProfileSpec,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    prompt_input: (
        DialoguePromptInput | OpeningPromptInput | AssessmentPromptInput | FinalDialoguePromptInput
    ),
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
) -> ResolvedCharacterContext:
    if prompt_input.chapter_key != contract.chapter_key:
        raise ValueError("prompt input chapter differs from the chapter contract")
    if prompt_input.scene_key != contract.scene_key:
        raise ValueError("prompt input scene differs from the chapter contract")
    return resolve_character_context(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        carryover_policy=carryover_policy,
        required_predecessors=required_predecessors,
    )


def _modular_metadata(
    context: ResolvedCharacterContext,
    *,
    history: tuple[ChatMessage, ...],
) -> dict[str, Any]:
    return {
        "persona_revision": context.persona.revision,
        "persona_digest": context.persona.source_digest,
        "relationship_profile_revision": context.relationship_profile.revision,
        "relationship_profile_digest": context.relationship_profile.source_digest,
        "transcript_policy_version": context.carryover_policy,
        "prior_chapter_uids": tuple(
            str(archive.chapter_uid) for archive in context.prior_chapter_transcripts
        ),
        "prior_archive_digests": tuple(
            archive.digest for archive in context.prior_chapter_transcripts
        ),
        "prior_transcript_message_count": sum(
            len(archive.messages) for archive in context.prior_chapter_transcripts
        ),
        "current_history_message_count": len(history),
    }


def compiled_prompt(
    *,
    messages: tuple[ChatMessage, ...],
    prompt_version: str,
    response_schema_version: str,
    response_schema: dict[str, Any] | None,
    model_config_version: str,
    persona_revision: str | None = None,
    persona_digest: str | None = None,
    relationship_profile_revision: str | None = None,
    relationship_profile_digest: str | None = None,
    transcript_policy_version: str | None = None,
    prior_chapter_uids: tuple[str, ...] = (),
    prior_archive_digests: tuple[str, ...] = (),
    prior_transcript_message_count: int = 0,
    current_history_message_count: int = 0,
    prompt_frame_revision: str | None = None,
    prompt_frame_digest: str | None = None,
) -> SplitCompiledPrompt:
    return SplitCompiledPrompt(
        messages=messages,
        prompt_version=prompt_version,
        response_schema_version=response_schema_version,
        response_schema=response_schema,
        model_config_version=model_config_version,
        prompt_hash=hash_messages(messages),
        persona_revision=persona_revision,
        persona_digest=persona_digest,
        relationship_profile_revision=relationship_profile_revision,
        relationship_profile_digest=relationship_profile_digest,
        transcript_policy_version=transcript_policy_version,
        prior_chapter_uids=prior_chapter_uids,
        prior_archive_digests=prior_archive_digests,
        prior_transcript_message_count=prior_transcript_message_count,
        current_history_message_count=current_history_message_count,
        prompt_frame_revision=prompt_frame_revision,
        prompt_frame_digest=prompt_frame_digest,
    )


def _validate_common_input(
    *, chapter_key: str, scene_key: str, history: tuple[ChatMessage, ...]
) -> None:
    if not chapter_key.strip() or not scene_key.strip():
        raise ValueError("chapter_key and scene_key must not be empty")
    if any(message.role is ChatRole.SYSTEM for message in history):
        raise ValueError("chapter history cannot contain system messages")


def _validate_prior_chapter_transcripts(
    archives: tuple[ChapterDialogueArchive, ...],
) -> None:
    if not isinstance(archives, tuple) or any(
        not isinstance(archive, ChapterDialogueArchive) for archive in archives
    ):
        raise ValueError("prior_chapter_transcripts must be an archive tuple")


def _validate_user_display_name(user_display_name: str | None) -> None:
    if user_display_name is not None and not user_display_name.strip():
        raise ValueError("user display name must not be blank")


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
    "r5_prompt_version_for",
    "reason_axis_matrix",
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
