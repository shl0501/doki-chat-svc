from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TypeVar

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_meeting_contract,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
    load_chapter_assets,
)
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.compiler import hash_messages
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
    PersonaSpec,
    SpeechLevel,
)
from relationship_quest_chat.domain.prompting.modular_frames import (
    ResolvedCharacterContext,
    resolve_character_context,
)
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitCompiledPrompt,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.split_contracts import (
    BeatDialogueGuard,
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.ports.author import (
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)
from relationship_quest_chat.ports.split_managed_prompt import (
    AssessmentManagedPromptVerifier,
    DialogueManagedPromptVerifier,
    FinalDialogueManagedPromptVerifier,
)


@dataclass(frozen=True, slots=True)
class R5SplitGenerationContext:
    """Immutable persona, relationship, and successful-memory inputs for one r5 run."""

    persona: PersonaSpecV5
    relationship_profile: ChapterRelationshipProfileSpec
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.persona, PersonaSpecV5):
            raise ValueError("r5 generation context requires a PersonaSpecV5")
        if not isinstance(
            self.relationship_profile, ChapterRelationshipProfileSpec
        ):
            raise ValueError("r5 generation context requires a relationship profile")
        if not isinstance(self.prior_chapter_transcripts, tuple) or any(
            not isinstance(archive, ChapterDialogueArchive)
            for archive in self.prior_chapter_transcripts
        ):
            raise ValueError("r5 generation context requires an archive tuple")
        if self.carryover_policy not in CARRYOVER_POLICIES:
            raise ValueError(
                f"unsupported carryover policy: {self.carryover_policy}"
            )
        if (
            self.carryover_policy == NO_CARRYOVER_EVALUATION_POLICY
            and self.prior_chapter_transcripts
        ):
            raise ValueError(
                "no-carryover evaluation policy forbids prior archives"
            )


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


def split_repair_messages(
    *,
    base_messages: tuple[ChatMessage, ...],
    invalid_payload: object,
    validation_details: tuple[tuple[str, str, str], ...],
) -> tuple[ChatMessage, ...]:
    """Build the one canonical provider repair prompt from auditable details."""

    invalid_payload_text = json.dumps(
        invalid_payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    codes = tuple(code for code, _, _ in validation_details)
    violation_details = "; ".join(
        f"{path}: {message}" for _, path, message in validation_details
    )
    return (
        *base_messages,
        ChatMessage(ChatRole.ASSISTANT, invalid_payload_text),
        ChatMessage(
            ChatRole.USER,
            "[ONE_SHOT_OUTPUT_REPAIR]\n"
            f"직전 출력의 위반 코드는 {', '.join(codes)}다. "
            f"위반 위치와 원인: {violation_details}. "
            "같은 잘못된 조합을 반복하지 말고, 앞서 받은 역할·장면·출력 계약을 "
            "유지하며 같은 입력에 대해 허용된 필드만 다시 반환한다. 내부 판정이나 "
            "수치를 새로 만들지 않는다.",
        ),
    )


@dataclass(frozen=True, slots=True)
class GeneratedDialogue:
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

# Module-level singleton so it can be used as a parameter default (ruff B008) without
# re-evaluating first_meeting_contract() on every call.
_DEFAULT_CONTRACT: ChapterContract = first_meeting_contract()


class SplitModelPipeline:
    """Provider-neutral invocation boundary for the three split model responsibilities."""

    def __init__(
        self,
        *,
        dialogue_client: StructuredAuthorClient,
        assessor_client: StructuredAuthorClient,
        final_dialogue_client: StructuredAuthorClient,
        contract: ChapterContract = _DEFAULT_CONTRACT,
        assets: ChapterPromptAssets | None = None,
        r5_context: R5SplitGenerationContext | None = None,
        prompt_compiler: SplitPromptCompiler | None = None,
        dialogue_validator: CharacterDialogueValidator | None = None,
        assessment_validator: TurnAssessmentValidator | None = None,
        final_dialogue_validator: FinalChapterDialogueValidator | None = None,
        beat_dialogue_guard: BeatDialogueGuard | None = None,
        dialogue_prompt_verifier: DialogueManagedPromptVerifier | None = None,
        assessment_prompt_verifier: AssessmentManagedPromptVerifier | None = None,
        final_dialogue_prompt_verifier: FinalDialogueManagedPromptVerifier | None = None,
    ) -> None:
        self._dialogue_client = dialogue_client
        self._assessor_client = assessor_client
        self._final_dialogue_client = final_dialogue_client
        self._contract = contract
        self._assets = assets if assets is not None else load_chapter_assets(contract.chapter_id)
        self._r5_context = r5_context
        self._resolved_r5_context: ResolvedCharacterContext | None = None
        if r5_context is not None:
            if not isinstance(r5_context.relationship_profile.speech_level, SpeechLevel):
                raise ValueError("r5 relationship profile requires a valid speech level")
            self._resolved_r5_context = resolve_character_context(
                persona=r5_context.persona,
                relationship_profile=r5_context.relationship_profile,
                contract=self._contract,
                assets=self._assets,
                prior_chapter_transcripts=r5_context.prior_chapter_transcripts,
                carryover_policy=r5_context.carryover_policy,
            )
        self._prompt_compiler = prompt_compiler or SplitPromptCompiler()
        self._dialogue_validator = dialogue_validator or CharacterDialogueValidator()
        self._assessment_validator = assessment_validator or TurnAssessmentValidator()
        self._final_dialogue_validator = (
            final_dialogue_validator or FinalChapterDialogueValidator()
        )
        self._beat_dialogue_guard = beat_dialogue_guard or BeatDialogueGuard()
        self._dialogue_prompt_verifier = dialogue_prompt_verifier
        self._assessment_prompt_verifier = assessment_prompt_verifier
        self._final_dialogue_prompt_verifier = final_dialogue_prompt_verifier

    def _carryover_policy(self) -> str:
        if self._r5_context is None:
            return SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
        return self._r5_context.carryover_policy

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
    ) -> tuple[tuple[str, StructuredAuthorClient], ...]:
        return (
            ("DIALOGUE", self._dialogue_client),
            ("ASSESSOR", self._assessor_client),
            ("FINAL_DIALOGUE", self._final_dialogue_client),
        )

    @property
    def assessor_vocabulary(self) -> str:
        return self._prompt_compiler.assessor_vocabulary

    @property
    def assessment_rule_set_version(self) -> str:
        return self._assessment_validator.relationship_rule_set_version

    def generate_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        beat_variant: str | None = None,
        todays_activity: ActivityCandidate | None = None,
    ) -> GeneratedDialogue:
        (
            resolved_persona,
            relationship_profile,
            authoritative_prior,
            speech_level,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        if relationship_profile is not None:
            prompt_input = replace(
                prompt_input,
                prior_chapter_transcripts=authoritative_prior,
            )
        compiled = self._prompt_compiler.compile_dialogue(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            beat_variant=beat_variant,
            todays_activity=todays_activity,
            carryover_policy=self._carryover_policy(),
        )
        if self._dialogue_prompt_verifier is not None:
            self._dialogue_prompt_verifier.verify_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )

        def _validate(payload: object) -> str:
            dialogue = self._dialogue_validator.validate(
                payload,
                required_speech_level=speech_level,
                # A SHOW_BEGINS beat is an engine-pinned fixed event, not an ordinary
                # free turn: the normal "no proactive future-date invitation" guard is
                # tuned for spontaneous character-initiated proposals and false-positives
                # on the beat's own "함께"/"공연" vocabulary (e.g. announcing the show
                # that is about to start). BeatDialogueGuard below is the beat-specific
                # check instead.
                forbid_final_proposal=beat_variant is None,
                # Chapters that are themselves a date (ch2+) legitimately talk about
                # watching today's show together; only future-dated invitations are
                # proposals there (live fail_11 abort, 2026-08-06).
                future_signal_required=(
                    self._contract.dialogue_policy_id != "first-meeting-v1"
                ),
            )
            if beat_variant is not None:
                if todays_activity is None:
                    raise ValueError("beat_variant requires todays_activity")
                dialogue = self._beat_dialogue_guard.validate(
                    dialogue, variant=beat_variant, todays_activity=todays_activity
                )
            return dialogue

        result = self._complete_with_repair(
            client=self._dialogue_client,
            compiled=compiled,
            operation_name="generate-character-dialogue",
            validator=_validate,
        )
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

    def assess_turn(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: AssessmentPromptInput,
    ) -> GeneratedAssessment:
        (
            resolved_persona,
            relationship_profile,
            authoritative_prior,
            _,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        if relationship_profile is not None:
            prompt_input = replace(
                prompt_input,
                prior_chapter_transcripts=authoritative_prior,
            )
        compiled = self._prompt_compiler.compile_assessment(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=self._carryover_policy(),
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
            validator=lambda payload: self._assessment_validator.validate(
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
        (
            resolved_persona,
            relationship_profile,
            authoritative_prior,
            speech_level,
        ) = self._resolve_call_context(
            persona=persona,
            prior_chapter_transcripts=prompt_input.prior_chapter_transcripts,
        )
        if relationship_profile is not None:
            prompt_input = replace(
                prompt_input,
                prior_chapter_transcripts=authoritative_prior,
            )
        compiled = self._prompt_compiler.compile_final_dialogue(
            persona=resolved_persona,
            prompt_input=prompt_input,
            relationship_profile=relationship_profile,
            contract=self._contract,
            assets=self._assets,
            carryover_policy=self._carryover_policy(),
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
                required_speech_level=speech_level,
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
    ) -> tuple[
        PersonaSpec | PersonaSpecV5,
        ChapterRelationshipProfileSpec | None,
        tuple[ChapterDialogueArchive, ...],
        SpeechLevel | None,
    ]:
        if isinstance(persona, PersonaSpecV5):
            context = self._resolved_r5_context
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
            if prior_chapter_transcripts != context.prior_chapter_transcripts:
                raise ValueError(
                    "r5 call prior archives differ from the generation context"
                )
            return (
                expected_persona,
                context.relationship_profile,
                context.prior_chapter_transcripts,
                context.relationship_profile.speech_level,
            )
        if self._r5_context is not None:
            raise ValueError("legacy persona cannot use an r5 generation context")
        return (
            persona,
            None,
            prior_chapter_transcripts,
            persona.speech_level_for(self._contract.entry_stage.value),
        )

    @staticmethod
    def _complete_with_repair(
        *,
        client: StructuredAuthorClient,
        compiled: SplitCompiledPrompt,
        operation_name: str,
        validator: Callable[[object], T],
    ) -> _ValidatedCompletion[T]:
        first = client.complete_structured(
            _request(
                compiled=compiled,
                messages=compiled.messages,
                operation_name=operation_name,
            )
        )
        try:
            value = validator(first.payload)
        except SplitOutputValidationError as first_error:
            validation_details = tuple(
                (issue.code, issue.path, issue.message) for issue in first_error.issues
            )
            repair_messages = split_repair_messages(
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


def _request(
    *,
    compiled: SplitCompiledPrompt,
    messages: tuple[ChatMessage, ...],
    operation_name: str,
) -> StructuredAuthorRequest:
    metadata = [
        ("promptVersion", compiled.prompt_version),
        ("promptHash", compiled.prompt_hash),
    ]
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
                    "priorChapterIds",
                    json.dumps(
                        compiled.prior_chapter_ids,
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
    return StructuredAuthorRequest(
        messages=messages,
        response_schema_version=compiled.response_schema_version,
        response_schema=compiled.response_schema,
        model_config_version=compiled.model_config_version,
        operation_name=operation_name,
        metadata=tuple(metadata),
    )


__all__ = [
    "GeneratedAssessment",
    "GeneratedDialogue",
    "GeneratedFinalDialogue",
    "R5SplitGenerationContext",
    "SplitModelPipeline",
    "SplitOutputInvalidAfterRepair",
]
