from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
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
from relationship_quest_chat.domain.prompting.compiler import hash_messages
from relationship_quest_chat.domain.prompting.models import (
    ChatMessage,
    ChatRole,
    PersonaSpec,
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
    completion: StructuredAuthorCompletion
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class GeneratedAssessment:
    assessment: TurnAssessment
    compiled_prompt: SplitCompiledPrompt
    completion: StructuredAuthorCompletion
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class GeneratedFinalDialogue:
    dialogue: str
    compiled_prompt: SplitCompiledPrompt
    completion: StructuredAuthorCompletion
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class _ValidatedCompletion[T]:
    value: T
    completion: StructuredAuthorCompletion
    attempt_count: int
    repaired: bool
    attempt_prompt_hashes: tuple[str, ...]
    attempt_validation_codes: tuple[tuple[str, ...], ...]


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

    def generate_dialogue(
        self,
        *,
        persona: PersonaSpec,
        prompt_input: DialoguePromptInput,
        beat_variant: str | None = None,
        todays_activity: ActivityCandidate | None = None,
    ) -> GeneratedDialogue:
        compiled = self._prompt_compiler.compile_dialogue(
            persona=persona,
            prompt_input=prompt_input,
            contract=self._contract,
            assets=self._assets,
            beat_variant=beat_variant,
            todays_activity=todays_activity,
        )
        if self._dialogue_prompt_verifier is not None:
            self._dialogue_prompt_verifier.verify_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        speech_level = persona.speech_level_for(self._contract.entry_stage.value)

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
            completion=result.completion,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
        )

    def assess_turn(
        self,
        *,
        persona: PersonaSpec,
        prompt_input: AssessmentPromptInput,
    ) -> GeneratedAssessment:
        compiled = self._prompt_compiler.compile_assessment(
            persona=persona,
            prompt_input=prompt_input,
            contract=self._contract,
            assets=self._assets,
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
            completion=result.completion,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
        )

    def generate_final_dialogue(
        self,
        *,
        persona: PersonaSpec,
        prompt_input: FinalDialoguePromptInput,
    ) -> GeneratedFinalDialogue:
        compiled = self._prompt_compiler.compile_final_dialogue(
            persona=persona,
            prompt_input=prompt_input,
            contract=self._contract,
            assets=self._assets,
        )
        if self._final_dialogue_prompt_verifier is not None:
            self._final_dialogue_prompt_verifier.verify_final_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=compiled,
            )
        speech_level = persona.speech_level_for(self._contract.entry_stage.value)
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
            completion=result.completion,
            attempt_count=result.attempt_count,
            repaired=result.repaired,
            attempt_prompt_hashes=result.attempt_prompt_hashes,
            attempt_validation_codes=result.attempt_validation_codes,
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
            invalid_payload = json.dumps(
                first.payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            violation_details = "; ".join(
                f"{issue.path}: {issue.message}" for issue in first_error.issues
            )
            repair_messages = (
                *compiled.messages,
                ChatMessage(ChatRole.ASSISTANT, invalid_payload),
                ChatMessage(
                    ChatRole.USER,
                    "[ONE_SHOT_OUTPUT_REPAIR]\n"
                    f"직전 출력의 위반 코드는 {', '.join(first_error.codes)}다. "
                    f"위반 위치와 원인: {violation_details}. "
                    "같은 잘못된 조합을 반복하지 말고, 앞서 받은 역할·장면·출력 계약을 "
                    "유지하며 같은 입력에 대해 허용된 필드만 다시 반환한다. 내부 판정이나 "
                    "수치를 새로 만들지 않는다.",
                ),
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
                completion=second,
                attempt_count=2,
                repaired=True,
                attempt_prompt_hashes=(
                    compiled.prompt_hash,
                    hash_messages(repair_messages),
                ),
                attempt_validation_codes=(first_error.codes, ()),
            )
        return _ValidatedCompletion(
            value=value,
            completion=first,
            attempt_count=1,
            repaired=False,
            attempt_prompt_hashes=(compiled.prompt_hash,),
            attempt_validation_codes=((),),
        )


def _request(
    *,
    compiled: SplitCompiledPrompt,
    messages: tuple[ChatMessage, ...],
    operation_name: str,
) -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=messages,
        response_schema_version=compiled.response_schema_version,
        response_schema=compiled.response_schema,
        model_config_version=compiled.model_config_version,
        operation_name=operation_name,
        metadata=(
            ("promptVersion", compiled.prompt_version),
            ("promptHash", compiled.prompt_hash),
        ),
    )


__all__ = [
    "GeneratedAssessment",
    "GeneratedDialogue",
    "GeneratedFinalDialogue",
    "SplitModelPipeline",
    "SplitOutputInvalidAfterRepair",
]
