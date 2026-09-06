from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import TypeVar
from uuid import UUID

from relationship_quest_chat.application.spoken_dialogue import (
    SpeechEditResult,
    apply_speech_edit,
    apply_speech_edit_async,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
    carryover_policy_for,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    OpeningDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
    PersonaSpec,
    SpeechLevel,
)
from relationship_quest_chat.domain.prompting.modular_frames import resolve_character_context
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
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import (
    AsyncTextStreamingAuthorClient,
    AuthorClient,
    ProviderTextTelemetry,
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
    TextStreamingAuthorClient,
)
from relationship_quest_chat.ports.managed_prompt import (
    AssessmentManagedPromptVerifier,
    DialogueManagedPromptVerifier,
    FinalDialogueManagedPromptVerifier,
)
from relationship_quest_chat.ports.prompt_compiler import SplitPromptCompilerPort


@dataclass(frozen=True, slots=True)
class R5SplitGenerationContext:
    """Immutable persona and relationship inputs for one r5 chapter.

    선행 전사는 여기 없다. 사용자마다 다른 값이라 파이프라인이 들고 있으면 파이프라인 캐시가
    사용자별로 갈려 히트하지 않는다 — 아카이브는 매 호출 `prompt_input`으로 들어온다.
    """

    persona: PersonaSpecV5
    relationship_profile: ChapterRelationshipProfileSpec
    #: None이면 호출의 아카이브에서 파생한다(비었으면 pinned-off, 있으면 carryover).
    #: 평가 하네스만 명시로 고정한다 — 기억을 0으로 붙잡아 두는 것이 그 arm의 목적이다.
    carryover_policy: str | None = None
    required_predecessors: tuple[UUID, ...] | None = None
    #: FREE_CHAT 챕터의 계보 검증에만 쓰인다 — `resolve_character_context` 참조.
    chapter_uid: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.persona, PersonaSpecV5):
            raise ValueError("r5 generation context requires a PersonaSpecV5")
        if not isinstance(self.relationship_profile, ChapterRelationshipProfileSpec):
            raise ValueError("r5 generation context requires a relationship profile")
        if self.carryover_policy is not None and self.carryover_policy not in CARRYOVER_POLICIES:
            raise ValueError(f"unsupported carryover policy: {self.carryover_policy}")


class SplitOutputInvalidAfterRepair(RuntimeError):
    code = "SPLIT_OUTPUT_INVALID_AFTER_REPAIR"

    def __init__(
        self,
        *,
        operation_name: str,
        first_codes: tuple[str, ...],
        second_codes: tuple[str, ...],
    ) -> None:
        self.operation_name = operation_name
        self.first_codes = first_codes
        self.second_codes = second_codes
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class GeneratedDialogue:
    dialogue: str
    compiled_prompt: SplitCompiledPrompt
    completions: tuple[StructuredAuthorCompletion | TextAuthorCompletion, ...]
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]
    attempt_validation_details: tuple[tuple[tuple[str, str, str], ...], ...]
    attempt_payloads: tuple[object, ...]
    delivery_telemetry: ProviderTextTelemetry | None = None

    @property
    def completion(self) -> StructuredAuthorCompletion | TextAuthorCompletion:
        return self.completions[-1]


@dataclass(frozen=True, slots=True)
class DialogueDraft:
    text: str


@dataclass(frozen=True, slots=True)
class DialogueCompleted:
    generated: GeneratedDialogue


@dataclass(frozen=True, slots=True)
class GeneratedAssessment:
    assessment: TurnAssessment
    compiled_prompt: SplitCompiledPrompt
    completions: tuple[StructuredAuthorCompletion, ...]
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]
    attempt_validation_details: tuple[tuple[tuple[str, str, str], ...], ...]
    attempt_payloads: tuple[object, ...]

    @property
    def completion(self) -> StructuredAuthorCompletion:
        return self.completions[-1]


@dataclass(frozen=True, slots=True)
class GeneratedFinalDialogue:
    dialogue: str
    compiled_prompt: SplitCompiledPrompt
    completions: tuple[StructuredAuthorCompletion, ...]
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]
    attempt_validation_details: tuple[tuple[tuple[str, str, str], ...], ...]
    attempt_payloads: tuple[object, ...]

    @property
    def completion(self) -> StructuredAuthorCompletion:
        return self.completions[-1]


USER_FINAL_MESSAGE_SCHEMA_VERSION = "user-final-message-v1"
USER_FINAL_MESSAGE_JSON_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "message"],
    "properties": {
        "schemaVersion": {"const": USER_FINAL_MESSAGE_SCHEMA_VERSION},
        "message": {"type": "string", "minLength": 1, "maxLength": 240},
    },
}


@dataclass(frozen=True, slots=True)
class GeneratedUserFinalMessage:
    message: str
    completions: tuple[StructuredAuthorCompletion, ...]
    repaired: bool

    @property
    def completion(self) -> StructuredAuthorCompletion:
        return self.completions[-1]


@dataclass(frozen=True, slots=True)
class _ValidatedCompletion[T]:
    value: T
    completions: tuple[StructuredAuthorCompletion, ...]
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]
    attempt_validation_details: tuple[tuple[tuple[str, str, str], ...], ...]
    attempt_payloads: tuple[object, ...]

    @property
    def completion(self) -> StructuredAuthorCompletion:
        return self.completions[-1]


T = TypeVar("T")


class ChapterModelPipeline:
    """Provider-neutral invocation boundary for the three split model responsibilities."""

    def __init__(
        self,
        *,
        dialogue_client: AuthorClient,
        assessor_client: StructuredAuthorClient | None,
        final_dialogue_client: StructuredAuthorClient | None,
        user_final_client: StructuredAuthorClient | None = None,
        user_final_model_config_version: str | None = None,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
        r5_context: R5SplitGenerationContext | None = None,
        prompt_compiler: SplitPromptCompilerPort | None = None,
        dialogue_validator: CharacterDialogueValidator | None = None,
        assessment_validator: TurnAssessmentValidator | None = None,
        final_dialogue_validator: FinalChapterDialogueValidator | None = None,
        dialogue_prompt_verifier: DialogueManagedPromptVerifier | None = None,
        assessment_prompt_verifier: AssessmentManagedPromptVerifier | None = None,
        final_dialogue_prompt_verifier: FinalDialogueManagedPromptVerifier | None = None,
    ) -> None:
        self._dialogue_client = dialogue_client
        self._assessor_client = assessor_client
        self._final_dialogue_client = final_dialogue_client
        self._user_final_client = (
            final_dialogue_client if user_final_client is None else user_final_client
        )
        self._contract = contract
        self._assets = assets
        self._r5_context = r5_context
        if r5_context is not None and not isinstance(
            r5_context.relationship_profile.speech_level, SpeechLevel
        ):
            raise ValueError("r5 relationship profile requires a valid speech level")
        if prompt_compiler is None:
            raise ValueError("pipeline requires a prompt compiler")
        self._prompt_compiler = prompt_compiler
        self._user_final_model_config_version = user_final_model_config_version
        self._dialogue_validator = dialogue_validator or CharacterDialogueValidator()
        # assessment 계약이 없는 챕터(자유 통화)는 validator도 없다 — 기본 v1로 조용히
        # 대체하면 의미 없는 규칙표 버전이 흘러나가므로 None을 그대로 들고 있는다.
        self._assessment_validator = (
            TurnAssessmentValidator()
            if assessment_validator is None and assessor_client is not None
            else assessment_validator
        )
        self._final_dialogue_validator = final_dialogue_validator or FinalChapterDialogueValidator()
        self._dialogue_prompt_verifier = dialogue_prompt_verifier
        self._assessment_prompt_verifier = assessment_prompt_verifier
        self._final_dialogue_prompt_verifier = final_dialogue_prompt_verifier

    def _carryover_policy(
        self, prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]
    ) -> str:
        """평가가 pin한 값이 있으면 그것, 없으면 이 호출이 실제로 받은 기억에서 파생한다."""

        if self._r5_context is None:
            return SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        pinned = self._r5_context.carryover_policy
        if pinned is not None:
            return pinned
        return carryover_policy_for(prior_chapter_transcripts)

    def _required_predecessors(self) -> tuple[UUID, ...] | None:
        if self._r5_context is None:
            return None
        return self._r5_context.required_predecessors

    def _chapter_uid(self) -> UUID | None:
        if self._r5_context is None:
            return None
        return self._r5_context.chapter_uid

    @property
    def r5_context(self) -> R5SplitGenerationContext | None:
        return self._r5_context

    @property
    def contract(self) -> ChapterContract:
        """Expose the immutable chapter contract used by every compiled role."""

        return self._contract

    @property
    def assets(self) -> ChapterPromptAssets:
        """Expose the immutable chapter prompt assets used by every compiled role."""

        return self._assets

    @property
    def role_clients(
        self,
    ) -> tuple[tuple[str, AuthorClient], ...]:
        return (
            ("DIALOGUE", self._dialogue_client),
            ("ASSESSOR", self._assessor_client),
            ("FINAL_DIALOGUE", self._final_dialogue_client),
        )

    @property
    def assessor_vocabulary(self) -> str:
        return self._prompt_compiler.assessor_vocabulary

    def _require_assessment_validator(self) -> TurnAssessmentValidator:
        if self._assessment_validator is None:
            raise ValueError("this chapter has no assessor")
        return self._assessment_validator

    @property
    def assessment_rule_set_version(self) -> str:
        return self._require_assessment_validator().relationship_rule_set_version

    @property
    def relationship_rules(self) -> RelationshipRuleSet:
        """The rule set this run's assessments are validated with — and, because the
        runtime is handed the same object, projected with. Single source: the pinned
        bundle's `relationshipRuleSetVersion` (see `PipelineFactory.make`)."""

        return self._require_assessment_validator().relationship_rules

    def generate_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        on_sentence: Callable[[str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedDialogue:
        prompt_input, compiled = self._prepare_dialogue(
            persona=persona,
            prompt_input=prompt_input,
        )

        def _validate(payload: object) -> str:
            dialogue = self._dialogue_validator.validate(
                payload,
                forbid_final_proposal=True,
                # Chapters that are themselves a date (ch2+) legitimately talk about
                # watching today's show together; only future-dated invitations are
                # proposals there (live fail_11 abort, 2026-08-06).
                future_signal_required=(self._contract.dialogue_policy_id != "first-meeting-v1"),
            )
            return dialogue

        def _stream_prefix_is_safe(dialogue: str) -> bool:
            try:
                if compiled.response_schema is None:
                    self._dialogue_validator.validate_text(
                        dialogue,
                        forbid_final_proposal=True,
                        future_signal_required=(
                            self._contract.dialogue_policy_id != "first-meeting-v1"
                        ),
                    )
                else:
                    self._dialogue_validator.validate(
                        {
                            "schemaVersion": "character-dialogue-v1",
                            "dialogue": dialogue,
                        },
                        forbid_final_proposal=True,
                        future_signal_required=(
                            self._contract.dialogue_policy_id != "first-meeting-v1"
                        ),
                    )
            except ValueError:
                return False
            return True

        stream = (
            _DialogueSentenceStream(on_sentence, is_safe_prefix=_stream_prefix_is_safe)
            if on_sentence is not None
            else None
        )
        if compiled.response_schema is None:
            if not isinstance(self._dialogue_client, TextStreamingAuthorClient):
                raise ValueError("plain-text dialogue requires TextStreamingAuthorClient")
            speech_edit_policy = compiled.speech_edit_policy
            request = TextAuthorRequest(
                messages=compiled.messages,
                model_config_version=compiled.model_config_version,
                operation_name="generate-character-dialogue",
                metadata=_request_metadata(compiled),
            )
            completion = self._dialogue_client.complete_text_stream(
                request,
                # A policy-enabled draft is private until the optional editor and all
                # final guards succeed. Old frames retain provider-live draft delivery.
                on_text_delta=None if speech_edit_policy is not None else on_text_delta,
            )
            edit: SpeechEditResult | None = None
            final_text = completion.text
            if speech_edit_policy is not None:
                edit = apply_speech_edit(
                    policy=speech_edit_policy,
                    client=self._dialogue_client,
                    current_user_message=prompt_input.current_user_message,
                    draft=completion.text,
                    model_config_version=compiled.model_config_version,
                )
                final_text = edit.text
            dialogue = self._dialogue_validator.validate_text(
                final_text,
                forbid_final_proposal=True,
                future_signal_required=(self._contract.dialogue_policy_id != "first-meeting-v1"),
            )
            if speech_edit_policy is not None and on_text_delta is not None:
                on_text_delta(dialogue)
            if stream is not None:
                stream.feed_text(dialogue)
                stream.finish(dialogue)
            edit_completions = () if edit is None else edit.completions
            edit_hashes = () if edit is None else edit.prompt_hashes
            edit_codes = () if edit is None else edit.validation_codes
            edit_details = () if edit is None else edit.validation_details
            edit_payloads = () if edit is None else edit.payloads
            completions = (completion, *edit_completions)
            return GeneratedDialogue(
                dialogue=dialogue,
                compiled_prompt=compiled,
                completions=completions,
                attempt_count=1 + len(edit_completions),
                repaired=False if edit is None else edit.repaired,
                attempt_prompt_hashes=(compiled.prompt_hash, *edit_hashes),
                attempt_validation_codes=((), *edit_codes),
                attempt_validation_details=((), *edit_details),
                attempt_payloads=({"dialogue": completion.text}, *edit_payloads),
                delivery_telemetry=(
                    _buffered_delivery_telemetry(completions)
                    if speech_edit_policy is not None
                    else None
                ),
            )
        if not isinstance(self._dialogue_client, StructuredAuthorClient):
            raise ValueError("structured dialogue requires StructuredAuthorClient")
        result = self._complete_with_repair(
            client=self._dialogue_client,
            compiled=compiled,
            operation_name="generate-character-dialogue",
            validator=_validate,
            on_text_delta=stream.feed if stream is not None else None,
        )
        if stream is not None:
            stream.finish(result.value)
        return GeneratedDialogue(
            dialogue=result.value,
            compiled_prompt=compiled,
            completions=result.completions,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
            attempt_validation_details=result.attempt_validation_details,
            attempt_payloads=result.attempt_payloads,
        )

    async def stream_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: DialoguePromptInput,
    ) -> AsyncIterator[DialogueDraft | DialogueCompleted]:
        prompt_input, compiled = self._prepare_dialogue(
            persona=persona,
            prompt_input=prompt_input,
        )
        if compiled.response_schema is not None:
            raise ValueError("inline streaming supports plain-text dialogue only")
        if not isinstance(self._dialogue_client, AsyncTextStreamingAuthorClient):
            raise ValueError("plain-text inline dialogue requires async streaming capability")
        request = TextAuthorRequest(
            messages=compiled.messages,
            model_config_version=compiled.model_config_version,
            operation_name="generate-character-dialogue",
            metadata=_request_metadata(compiled),
        )
        completion: TextAuthorCompletion | None = None
        buffered_draft = compiled.speech_edit_policy is not None
        async for event in self._dialogue_client.stream_text(request):
            if isinstance(event, TextAuthorDelta):
                if not buffered_draft:
                    yield DialogueDraft(event.text)
                continue
            if isinstance(event, TextAuthorCompleted):
                completion = event.completion
        if completion is None:
            raise ValueError("async dialogue provider ended without completion")
        edit: SpeechEditResult | None = None
        final_text = completion.text
        if compiled.speech_edit_policy is not None:
            edit = await apply_speech_edit_async(
                policy=compiled.speech_edit_policy,
                client=self._dialogue_client,
                current_user_message=prompt_input.current_user_message,
                draft=completion.text,
                model_config_version=compiled.model_config_version,
            )
            final_text = edit.text
        dialogue = self._dialogue_validator.validate_text(
            final_text,
            forbid_final_proposal=True,
            future_signal_required=self._contract.dialogue_policy_id != "first-meeting-v1",
        )
        if buffered_draft:
            yield DialogueDraft(dialogue)
        edit_completions = () if edit is None else edit.completions
        edit_hashes = () if edit is None else edit.prompt_hashes
        edit_codes = () if edit is None else edit.validation_codes
        edit_details = () if edit is None else edit.validation_details
        edit_payloads = () if edit is None else edit.payloads
        completions = (completion, *edit_completions)
        yield DialogueCompleted(
            GeneratedDialogue(
                dialogue=dialogue,
                compiled_prompt=compiled,
                completions=completions,
                attempt_count=1 + len(edit_completions),
                repaired=False if edit is None else edit.repaired,
                attempt_prompt_hashes=(compiled.prompt_hash, *edit_hashes),
                attempt_validation_codes=((), *edit_codes),
                attempt_validation_details=((), *edit_details),
                attempt_payloads=({"dialogue": completion.text}, *edit_payloads),
                delivery_telemetry=(
                    _buffered_delivery_telemetry(completions) if buffered_draft else None
                ),
            )
        )

    def _prepare_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: DialoguePromptInput,
    ) -> tuple[DialoguePromptInput, SplitCompiledPrompt]:
        (
            resolved_persona,
            relationship_profile,
            carryover_policy,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        compiled = self._prompt_compiler.compile_dialogue(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=carryover_policy,
            required_predecessors=self._required_predecessors(),
            chapter_uid=self._chapter_uid(),
        )
        if self._dialogue_prompt_verifier is not None:
            self._dialogue_prompt_verifier.verify_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        return prompt_input, compiled

    def generate_opening(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: OpeningPromptInput,
        on_sentence: Callable[[str], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedDialogue:
        prompt_input, compiled = self._prepare_opening(persona=persona, prompt_input=prompt_input)
        opening_validator = OpeningDialogueValidator(self._dialogue_validator)
        future_signal_required = self._contract.dialogue_policy_id != "first-meeting-v1"

        def _validate(payload: object) -> str:
            return opening_validator.validate(
                payload,
                forbid_final_proposal=True,
                future_signal_required=future_signal_required,
            )

        def _stream_prefix_is_safe(dialogue: str) -> bool:
            try:
                if compiled.response_schema is None:
                    opening_validator.validate_text(
                        dialogue,
                        forbid_final_proposal=True,
                        future_signal_required=future_signal_required,
                    )
                else:
                    opening_validator.validate(
                        {
                            "schemaVersion": "character-dialogue-v1",
                            "dialogue": dialogue,
                        },
                        forbid_final_proposal=True,
                        future_signal_required=future_signal_required,
                    )
            except ValueError:
                return False
            return True

        stream = (
            _DialogueSentenceStream(on_sentence, is_safe_prefix=_stream_prefix_is_safe)
            if on_sentence is not None
            else None
        )
        if compiled.response_schema is None:
            if not isinstance(self._dialogue_client, TextStreamingAuthorClient):
                raise ValueError("plain-text dialogue requires TextStreamingAuthorClient")
            request = TextAuthorRequest(
                messages=compiled.messages,
                model_config_version=compiled.model_config_version,
                operation_name="generate-session-opening",
                metadata=_request_metadata(compiled),
            )
            completion = self._dialogue_client.complete_text_stream(
                request,
                on_text_delta=on_text_delta,
            )
            dialogue = opening_validator.validate_text(
                completion.text,
                forbid_final_proposal=True,
                future_signal_required=future_signal_required,
            )
            if stream is not None:
                stream.feed_text(dialogue)
                stream.finish(dialogue)
            return GeneratedDialogue(
                dialogue=dialogue,
                compiled_prompt=compiled,
                completions=(completion,),
                attempt_count=1,
                repaired=False,
                attempt_prompt_hashes=(compiled.prompt_hash,),
                attempt_validation_codes=((),),
                attempt_validation_details=((),),
                attempt_payloads=({"dialogue": dialogue},),
            )
        if not isinstance(self._dialogue_client, StructuredAuthorClient):
            raise ValueError("structured dialogue requires StructuredAuthorClient")
        result = self._complete_with_repair(
            client=self._dialogue_client,
            compiled=compiled,
            operation_name="generate-session-opening",
            validator=_validate,
            on_text_delta=stream.feed if stream is not None else None,
        )
        if stream is not None:
            stream.finish(result.value)
        return GeneratedDialogue(
            dialogue=result.value,
            compiled_prompt=compiled,
            completions=result.completions,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
            attempt_validation_details=result.attempt_validation_details,
            attempt_payloads=result.attempt_payloads,
        )

    async def stream_opening(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: OpeningPromptInput,
    ) -> AsyncIterator[DialogueDraft | DialogueCompleted]:
        prompt_input, compiled = self._prepare_opening(
            persona=persona,
            prompt_input=prompt_input,
        )
        if compiled.response_schema is not None:
            raise ValueError("inline streaming supports plain-text dialogue only")
        if not isinstance(self._dialogue_client, AsyncTextStreamingAuthorClient):
            raise ValueError("plain-text inline dialogue requires async streaming capability")
        request = TextAuthorRequest(
            messages=compiled.messages,
            model_config_version=compiled.model_config_version,
            operation_name="generate-session-opening",
            metadata=_request_metadata(compiled),
        )
        completion: TextAuthorCompletion | None = None
        async for event in self._dialogue_client.stream_text(request):
            if isinstance(event, TextAuthorDelta):
                yield DialogueDraft(event.text)
                continue
            if isinstance(event, TextAuthorCompleted):
                completion = event.completion
        if completion is None:
            raise ValueError("async dialogue provider ended without completion")
        dialogue = OpeningDialogueValidator(self._dialogue_validator).validate_text(
            completion.text,
            forbid_final_proposal=True,
            future_signal_required=self._contract.dialogue_policy_id != "first-meeting-v1",
        )
        yield DialogueCompleted(
            GeneratedDialogue(
                dialogue=dialogue,
                compiled_prompt=compiled,
                completions=(completion,),
                attempt_count=1,
                repaired=False,
                attempt_prompt_hashes=(compiled.prompt_hash,),
                attempt_validation_codes=((),),
                attempt_validation_details=((),),
                attempt_payloads=({"dialogue": dialogue},),
            )
        )

    def _prepare_opening(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: OpeningPromptInput,
    ) -> tuple[OpeningPromptInput, SplitCompiledPrompt]:
        (
            resolved_persona,
            relationship_profile,
            carryover_policy,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        compiled = self._prompt_compiler.compile_opening(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=carryover_policy,
            required_predecessors=self._required_predecessors(),
            chapter_uid=self._chapter_uid(),
        )
        return prompt_input, compiled

    def generate_user_final_message(
        self,
        *,
        history: tuple[ChatMessage, ...],
        terminal_action: TerminalActionType,
        character_display_name: str,
        activity_display_name: str | None = None,
    ) -> GeneratedUserFinalMessage:
        """Write the player's one-click terminal utterance without deciding its outcome.

        The button is the authoritative terminal command. This writer only gives that
        command a natural first-person surface form matching the player's recent register;
        it never reads relationship scores and its output is never assessed for readiness.
        """

        prompt = self._prompt_compiler.compile_user_final_message(
            history=history,
            terminal_action=terminal_action,
            character_display_name=character_display_name,
            activity_display_name=activity_display_name,
        )
        messages = prompt.messages
        if not isinstance(self._user_final_client, StructuredAuthorClient):
            raise ValueError("user final message requires StructuredAuthorClient")
        user_final_model_config_version = (
            self._user_final_model_config_version
            or self._prompt_compiler.dialogue_model_config_version
        )
        first = self._user_final_client.complete_structured(
            StructuredAuthorRequest(
                messages=messages,
                response_schema_version=USER_FINAL_MESSAGE_SCHEMA_VERSION,
                response_schema=USER_FINAL_MESSAGE_JSON_SCHEMA,
                model_config_version=user_final_model_config_version,
                operation_name="generate-user-final-message",
            )
        )
        try:
            message = _validate_user_final_message(first.payload)
        except ValueError:
            repair_messages = (
                *messages,
                ChatMessage(
                    ChatRole.ASSISTANT,
                    json.dumps(first.payload, ensure_ascii=False, separators=(",", ":")),
                ),
                prompt.repair_message,
            )
            second = self._user_final_client.complete_structured(
                StructuredAuthorRequest(
                    messages=repair_messages,
                    response_schema_version=USER_FINAL_MESSAGE_SCHEMA_VERSION,
                    response_schema=USER_FINAL_MESSAGE_JSON_SCHEMA,
                    model_config_version=user_final_model_config_version,
                    operation_name="generate-user-final-message.repair",
                )
            )
            try:
                message = _validate_user_final_message(second.payload)
            except ValueError as exc:
                raise SplitOutputInvalidAfterRepair(
                    operation_name="generate-user-final-message",
                    first_codes=("USER_FINAL_MESSAGE_INVALID",),
                    second_codes=("USER_FINAL_MESSAGE_INVALID",),
                ) from exc
            return GeneratedUserFinalMessage(
                message=message,
                completions=(first, second),
                repaired=True,
            )
        return GeneratedUserFinalMessage(
            message=message,
            completions=(first,),
            repaired=False,
        )

    def assess_turn(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: AssessmentPromptInput,
    ) -> GeneratedAssessment:
        if self._assessor_client is None:
            raise ValueError("this chapter has no assessor")
        (
            resolved_persona,
            relationship_profile,
            carryover_policy,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        compiled = self._prompt_compiler.compile_assessment(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=carryover_policy,
            required_predecessors=self._required_predecessors(),
        )
        if self._assessment_prompt_verifier is not None:
            self._assessment_prompt_verifier.verify_assessment(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        result = self._complete_with_repair(
            client=self._assessor_client,
            compiled=compiled,
            operation_name="assess-character-turn",
            validator=lambda payload: self._require_assessment_validator().validate(
                payload,
                user_message=prompt_input.current_user_message,
                character_dialogue=prompt_input.character_dialogue,
            ),
        )
        return GeneratedAssessment(
            assessment=result.value,
            compiled_prompt=compiled,
            completions=result.completions,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
            attempt_validation_details=result.attempt_validation_details,
            attempt_payloads=result.attempt_payloads,
        )

    def generate_final_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: FinalDialoguePromptInput,
    ) -> GeneratedFinalDialogue:
        if self._final_dialogue_client is None:
            raise ValueError("this chapter has no final writer")
        (
            resolved_persona,
            relationship_profile,
            carryover_policy,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        compiled = self._prompt_compiler.compile_final_dialogue(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=carryover_policy,
            required_predecessors=self._required_predecessors(),
        )
        if self._final_dialogue_prompt_verifier is not None:
            self._final_dialogue_prompt_verifier.verify_final_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        result = self._complete_with_repair(
            client=self._final_dialogue_client,
            compiled=compiled,
            operation_name="generate-final-dialogue",
            validator=lambda payload: self._final_dialogue_validator.validate(
                payload,
                expected_act=prompt_input.required_character_act,
            ),
        )
        return GeneratedFinalDialogue(
            dialogue=result.value,
            compiled_prompt=compiled,
            completions=result.completions,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
            attempt_validation_details=result.attempt_validation_details,
            attempt_payloads=result.attempt_payloads,
        )

    def _resolve_call_context(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...],
    ) -> tuple[PersonaSpec | PersonaSpecV5, ChapterRelationshipProfileSpec | None, str]:
        """인물이 이 파이프라인의 것인지 보고, 이 호출이 들고 온 기억을 검증한다.

        계보 검증이 컴파일러 안(`compiled_prompt`)에도 있지만 여기서도 돈다 — "잘못된
        기억으로는 컴파일도 provider 호출도 시작하지 않는다"는 보증은 컴파일러 구현이
        아니라 이 계층의 것이어야 한다. 비용은 아카이브 수만큼의 비교뿐이다.
        """

        if isinstance(persona, PersonaSpecV5):
            context = self._r5_context
            if context is None:
                raise ValueError("r5 persona requires an r5 generation context")
            expected_persona = context.persona
            actual_signature = (
                persona.persona_id,
                persona.revision,
                persona.source_digest,
            )
            expected_signature = (
                expected_persona.persona_id,
                expected_persona.revision,
                expected_persona.source_digest,
            )
            if actual_signature != expected_signature:
                raise ValueError("r5 call persona differs from the generation context")
            carryover_policy = self._carryover_policy(prior_chapter_transcripts)
            resolve_character_context(
                persona=expected_persona,
                relationship_profile=context.relationship_profile,
                contract=self._contract,
                assets=self._assets,
                prior_chapter_transcripts=prior_chapter_transcripts,
                carryover_policy=carryover_policy,
                required_predecessors=context.required_predecessors,
                chapter_uid=context.chapter_uid,
            )
            return (expected_persona, context.relationship_profile, carryover_policy)
        if self._r5_context is not None:
            raise ValueError("legacy persona cannot use an r5 generation context")
        return (persona, None, SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION)

    def _complete_with_repair(
        self,
        *,
        client: StructuredAuthorClient,
        compiled: SplitCompiledPrompt,
        operation_name: str,
        validator: Callable[[object], T],
        on_text_delta: Callable[[str], None] | None = None,
    ) -> _ValidatedCompletion[T]:
        request = _request(
            compiled=compiled,
            messages=compiled.messages,
            operation_name=operation_name,
        )
        stream_completion = getattr(client, "complete_structured_stream", None)
        first = (
            stream_completion(request, on_text_delta)
            if on_text_delta is not None and callable(stream_completion)
            else client.complete_structured(request)
        )
        try:
            value = validator(first.payload)
        except SplitOutputValidationError as first_error:
            validation_details = tuple(
                (issue.code, issue.path, issue.message) for issue in first_error.issues
            )
            repair_messages = self._prompt_compiler.repair_messages(
                base_messages=compiled.messages,
                invalid_payload=first.payload,
                validation_details=validation_details,
            )
            second = client.complete_structured(
                _request(
                    compiled=compiled,
                    messages=repair_messages,
                    operation_name=f"{operation_name}.repair",
                )
            )
            try:
                value = validator(second.payload)
            except SplitOutputValidationError as second_error:
                raise SplitOutputInvalidAfterRepair(
                    operation_name=operation_name,
                    first_codes=first_error.codes,
                    second_codes=second_error.codes,
                ) from second_error
            return _ValidatedCompletion(
                value=value,
                completions=(first, second),
                attempt_count=2,
                repaired=True,
                attempt_prompt_hashes=(
                    compiled.prompt_hash,
                    hash_messages(repair_messages),
                ),
                attempt_validation_codes=(first_error.codes, ()),
                attempt_validation_details=(validation_details, ()),
                attempt_payloads=(first.payload, second.payload),
            )
        return _ValidatedCompletion(
            value=value,
            completions=(first,),
            attempt_count=1,
            repaired=False,
            attempt_prompt_hashes=(compiled.prompt_hash,),
            attempt_validation_codes=((),),
            attempt_validation_details=((),),
            attempt_payloads=(first.payload,),
        )


def _validate_user_final_message(payload: object) -> str:
    if not isinstance(payload, dict) or frozenset(payload) != {"schemaVersion", "message"}:
        raise ValueError("user final message root fields differ")
    if payload["schemaVersion"] != USER_FINAL_MESSAGE_SCHEMA_VERSION:
        raise ValueError("user final message schema version differs")
    message = payload["message"]
    if not isinstance(message, str):
        raise ValueError("user final message must be text")
    message = message.strip()
    if not message or len(message) > 240 or "\n" in message:
        raise ValueError("user final message must be one bounded line")
    return message


class _DialogueSentenceStream:
    """Extract and emit complete dialogue sentences from streamed dialogue output."""

    _COMPLETE_SENTENCE = re.compile(r"^.*?[.!?…~]+(?:\s+|$)", re.DOTALL)

    def __init__(
        self,
        emit: Callable[[str], None],
        *,
        is_safe_prefix: Callable[[str], bool],
    ) -> None:
        self._emit = emit
        self._is_safe_prefix = is_safe_prefix
        self._raw = ""
        self._seen = ""
        self._pending = ""
        self._emitted = ""
        self._blocked = False

    def feed(self, raw_delta: str) -> None:
        self._raw += raw_delta
        decoded = _partial_json_string_field(self._raw, "dialogue")
        if decoded is None or not decoded.startswith(self._seen):
            return
        self._pending += decoded[len(self._seen) :]
        self._seen = decoded
        self._drain_sentences()

    def feed_text(self, delta: str) -> None:
        self._pending += delta
        self._seen += delta
        self._drain_sentences()

    def _drain_sentences(self) -> None:
        while not self._blocked and (match := self._COMPLETE_SENTENCE.match(self._pending)):
            sentence = match.group(0)
            self._pending = self._pending[len(sentence) :]
            if not self._is_safe_prefix(self._emitted + sentence):
                # Do not leak a sentence that the normal-dialogue guard would later
                # reject. Full-output validation below still drives the one-shot repair.
                self._blocked = True
                return
            self._emitted += sentence
            self._emit(sentence)

    def finish(self, canonical_dialogue: str) -> None:
        """Flush only text consistent with the validated canonical completion."""

        delivered = self._emitted
        if not canonical_dialogue.startswith(delivered):
            # A one-shot repair changed an already streamed prefix. The terminal
            # turn_result remains authoritative and lets the client reconcile.
            return
        remainder = canonical_dialogue[len(delivered) :]
        if remainder:
            self._emit(remainder)
            self._emitted += remainder
        self._pending = ""
        self._blocked = False


def _partial_json_string_field(raw: str, field: str) -> str | None:
    """Decode the available prefix of a JSON string field from an incomplete document."""

    match = re.search(rf'"{re.escape(field)}"\s*:\s*"', raw)
    if match is None:
        return None
    index = match.end()
    decoded: list[str] = []
    escapes = {
        '"': '"',
        "\\": "\\",
        "/": "/",
        "b": "\b",
        "f": "\f",
        "n": "\n",
        "r": "\r",
        "t": "\t",
    }
    while index < len(raw):
        char = raw[index]
        if char == '"':
            break
        if char != "\\":
            decoded.append(char)
            index += 1
            continue
        if index + 1 >= len(raw):
            break
        escape = raw[index + 1]
        if escape == "u":
            code = raw[index + 2 : index + 6]
            if len(code) < 4 or any(value not in "0123456789abcdefABCDEF" for value in code):
                break
            decoded.append(chr(int(code, 16)))
            index += 6
            continue
        if escape not in escapes:
            break
        decoded.append(escapes[escape])
        index += 2
    return "".join(decoded)


def _request(
    *,
    compiled: SplitCompiledPrompt,
    messages: tuple[ChatMessage, ...],
    operation_name: str,
) -> StructuredAuthorRequest:
    metadata = _request_metadata(compiled)
    if compiled.response_schema is None:
        raise ValueError("structured author request requires a response schema")
    return StructuredAuthorRequest(
        messages=messages,
        response_schema_version=compiled.response_schema_version,
        response_schema=compiled.response_schema,
        model_config_version=compiled.model_config_version,
        operation_name=operation_name,
        metadata=metadata,
    )


def _request_metadata(compiled: SplitCompiledPrompt) -> tuple[tuple[str, str], ...]:
    metadata = [
        ("promptVersion", compiled.prompt_version),
        ("promptHash", compiled.prompt_hash),
    ]
    if compiled.prompt_frame_revision is not None:
        metadata.append(("promptFrameRevision", compiled.prompt_frame_revision))
    if compiled.prompt_frame_digest is not None:
        metadata.append(("promptFrameDigest", compiled.prompt_frame_digest))
    if compiled.persona_revision is not None:
        required_text = (
            compiled.persona_digest,
            compiled.relationship_profile_revision,
            compiled.relationship_profile_digest,
            compiled.transcript_policy_version,
        )
        if any(value is None for value in required_text):
            raise ValueError("modular compiled prompt metadata is incomplete")
        metadata.extend(
            (
                ("personaRevision", compiled.persona_revision),
                ("personaDigest", compiled.persona_digest or ""),
                (
                    "relationshipProfileRevision",
                    compiled.relationship_profile_revision or "",
                ),
                (
                    "relationshipProfileDigest",
                    compiled.relationship_profile_digest or "",
                ),
                ("transcriptPolicyVersion", compiled.transcript_policy_version or ""),
                (
                    "priorChapterUids",
                    json.dumps(
                        compiled.prior_chapter_uids,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                ),
                (
                    "priorArchiveDigests",
                    json.dumps(
                        compiled.prior_archive_digests,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                ),
                (
                    "priorTranscriptMessageCount",
                    str(compiled.prior_transcript_message_count),
                ),
                (
                    "currentHistoryMessageCount",
                    str(compiled.current_history_message_count),
                ),
            )
        )
    return tuple(metadata)


def _buffered_delivery_telemetry(
    completions: tuple[StructuredAuthorCompletion | TextAuthorCompletion, ...],
) -> ProviderTextTelemetry | None:
    """Aggregate provider time until buffered final text can first be delivered."""

    if not completions:
        return None
    providers = {completion.provider for completion in completions}
    endpoints = {completion.endpoint for completion in completions}
    latencies = tuple(completion.provider_latency_ms for completion in completions)
    chunk_counts = tuple(completion.chunk_count for completion in completions)
    if (
        len(providers) != 1
        or len(endpoints) != 1
        or None in endpoints
        or any(value is None for value in latencies)
        or any(value is None for value in chunk_counts)
    ):
        return None
    buffered_latency = sum(value for value in latencies if value is not None)
    return ProviderTextTelemetry(
        provider=next(iter(providers)),
        endpoint=next(value for value in endpoints if value is not None),
        # Policy-enabled delivery starts only after the final structured payload
        # validates, so its observed provider-side TTFT is the full serial latency.
        ttft_ms=buffered_latency,
        latency_ms=buffered_latency,
        chunk_count=sum(value for value in chunk_counts if value is not None),
    )


__all__ = [
    "ChapterModelPipeline",
    "DialogueCompleted",
    "DialogueDraft",
    "GeneratedAssessment",
    "GeneratedDialogue",
    "GeneratedFinalDialogue",
    "R5SplitGenerationContext",
    "SplitOutputInvalidAfterRepair",
]
