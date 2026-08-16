from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TypeVar

from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    TerminalActionType,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ActivityCandidate,
    ChapterPromptAssets,
)
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    BeatDialogueGuard,
    CharacterDialogueValidator,
    FinalChapterDialogueValidator,
    SplitOutputValidationError,
    TurnAssessmentValidator,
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
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import (
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)
from relationship_quest_chat.ports.managed_prompt import (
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
    required_predecessors: tuple[str, ...] | None = None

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
        dialogue_client: StructuredAuthorClient,
        assessor_client: StructuredAuthorClient,
        final_dialogue_client: StructuredAuthorClient,
        contract: ChapterContract,
        assets: ChapterPromptAssets,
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
        self._assets = assets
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
                required_predecessors=r5_context.required_predecessors,
            )
        if prompt_compiler is None:
            raise ValueError("pipeline requires a prompt compiler")
        self._prompt_compiler = prompt_compiler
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

    def _required_predecessors(self) -> tuple[str, ...] | None:
        if self._r5_context is None:
            return None
        return self._r5_context.required_predecessors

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

    @property
    def relationship_rules(self) -> RelationshipRuleSet:
        """The rule set this run's assessments are validated with — and, because the
        runtime is handed the same object, projected with. Single source: the pinned
        bundle's `relationshipRuleSetVersion` (see `PipelineFactory.make`)."""

        return self._assessment_validator.relationship_rules

    def generate_dialogue(
        self,
        *,
        persona: PersonaSpec | PersonaSpecV5,
        prompt_input: DialoguePromptInput,
        beat_variant: str | None = None,
        todays_activity: ActivityCandidate | None = None,
        on_sentence: Callable[[str], None] | None = None,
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
            required_predecessors=self._required_predecessors(),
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

        def _stream_prefix_is_safe(dialogue: str) -> bool:
            try:
                self._dialogue_validator.validate(
                    {
                        "schemaVersion": "character-dialogue-v1",
                        "dialogue": dialogue,
                    },
                    required_speech_level=speech_level,
                    forbid_final_proposal=beat_variant is None,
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

        action_instruction = _terminal_action_instruction(
            terminal_action,
            character_display_name=character_display_name,
            activity_display_name=activity_display_name,
        )
        transcript = [message.as_dict() for message in history]
        messages = (
            ChatMessage(
                ChatRole.SYSTEM,
                "당신은 연애 게임에서 플레이어가 누른 최종 행동 버튼을 자연스러운 한국어 "
                "한마디로 대필한다. 이전 플레이어 발화의 존댓말/반말과 말투를 따르되, "
                "캐릭터의 답변·행동 지문·설명·따옴표·마크다운은 쓰지 않는다. 결과가 성공할지 "
                "예측하거나 관계 수치를 언급하지 않는다. 한두 문장, 120자 이내로 쓴다.",
            ),
            ChatMessage(
                ChatRole.USER,
                "[FINAL_ACTION]\n"
                f"상대 이름: {character_display_name}\n"
                f"반드시 표현할 행동: {action_instruction}\n"
                "대화 기록(JSON): "
                + json.dumps(transcript, ensure_ascii=False, separators=(",", ":")),
            ),
        )
        first = self._dialogue_client.complete_structured(
            StructuredAuthorRequest(
                messages=messages,
                response_schema_version=USER_FINAL_MESSAGE_SCHEMA_VERSION,
                response_schema=USER_FINAL_MESSAGE_JSON_SCHEMA,
                model_config_version=self._prompt_compiler.dialogue_model_config_version,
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
                ChatMessage(
                    ChatRole.USER,
                    "직전 출력은 최종 행동 대필 계약을 위반했다. 다른 행동이나 캐릭터 답변을 "
                    "추가하지 말고, 지정된 행동을 플레이어의 한두 문장으로만 다시 출력한다.",
                ),
            )
            second = self._dialogue_client.complete_structured(
                StructuredAuthorRequest(
                    messages=repair_messages,
                    response_schema_version=USER_FINAL_MESSAGE_SCHEMA_VERSION,
                    response_schema=USER_FINAL_MESSAGE_JSON_SCHEMA,
                    model_config_version=self._prompt_compiler.dialogue_model_config_version,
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


def _terminal_action_instruction(
    action: TerminalActionType,
    *,
    character_display_name: str,
    activity_display_name: str | None,
) -> str:
    if action is TerminalActionType.USER_PROPOSE_ACTIVITY:
        activity = activity_display_name or "뮤지컬"
        return f"{character_display_name}에게 다음에 {activity}에 함께 가자고 명시적으로 제안한다"
    if action is TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST:
        return (
            f"{character_display_name}에게 호감이 있음을 밝히고 앞으로도 계속 만나고 싶다고 말한다"
        )
    if action is TerminalActionType.USER_CONFESS:
        return f"{character_display_name}을 좋아한다고 고백하고 연인이 되자고 명시적으로 말한다"
    raise ValueError(f"unsupported terminal action: {action}")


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
    """Extract and emit complete dialogue sentences from partial structured JSON."""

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
        while not self._blocked and (
            match := self._COMPLETE_SENTENCE.match(self._pending)
        ):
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
        "\"": "\"",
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
    "ChapterModelPipeline",
    "GeneratedAssessment",
    "GeneratedDialogue",
    "GeneratedFinalDialogue",
    "R5SplitGenerationContext",
    "SplitOutputInvalidAfterRepair",
]
