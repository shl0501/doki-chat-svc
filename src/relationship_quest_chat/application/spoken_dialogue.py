"""Historical source-selection experiment retained for evidence reproduction.

Serving and the current evaluator do not call these helpers: normal dialogue uses
one provider stream, and already-delivered SSE text is never edited or replaced.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.spoken_dialogue import (
    SPEECH_EDIT_PROMPT_VERSION,
    SPEECH_EDIT_SCHEMA_VERSION,
    SpeechEditPolicy,
    SpeechEditValidationError,
    required_speech_level_sentence_ids,
    speech_selection_response_schema,
    split_spoken_sentences,
    validate_speech_selection_payload,
)
from relationship_quest_chat.ports.author import (
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)


class SpeechEditInvalidAfterRepair(RuntimeError):
    code = "SPEECH_EDIT_INVALID_AFTER_REPAIR"

    def __init__(self, *, first_codes: tuple[str, ...], second_codes: tuple[str, ...]) -> None:
        self.first_codes = first_codes
        self.second_codes = second_codes
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class SpeechEditResult:
    text: str
    requests: tuple[StructuredAuthorRequest, ...]
    completions: tuple[StructuredAuthorCompletion, ...]
    prompt_hashes: tuple[str, ...]
    payloads: tuple[object, ...]
    validation_codes: tuple[tuple[str, ...], ...]
    validation_details: tuple[tuple[tuple[str, str, str], ...], ...]
    repaired: bool


def _base_messages(
    *,
    policy: SpeechEditPolicy,
    current_user_message: str,
    source_sentences: tuple[str, ...],
    required_sentence_ids: tuple[int, ...],
) -> tuple[ChatMessage, ...]:
    user_payload: dict[str, object] = {
        "상대의 말": current_user_message,
        "대사 후보": [
            {"id": index, "text": sentence}
            for index, sentence in enumerate(source_sentences, start=1)
        ],
    }
    if required_sentence_ids:
        user_payload["required_sentence_ids"] = list(required_sentence_ids)
    return (
        ChatMessage(ChatRole.SYSTEM, policy.instruction),
        ChatMessage(
            ChatRole.USER,
            json.dumps(user_payload, ensure_ascii=False),
        ),
    )


def _repair_messages(
    base: tuple[ChatMessage, ...], payload: object, error: SpeechEditValidationError
) -> tuple[ChatMessage, ...]:
    return (
        *base,
        ChatMessage(
            ChatRole.ASSISTANT,
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        ),
        ChatMessage(
            ChatRole.USER,
            json.dumps(
                {
                    "validationErrors": [
                        {
                            "code": issue.code,
                            "path": issue.path,
                            "message": issue.message,
                        }
                        for issue in error.issues
                    ]
                },
                ensure_ascii=False,
            ),
        ),
    )


def _request(
    *,
    messages: tuple[ChatMessage, ...],
    response_schema: dict[str, object],
    model_config_version: str,
    operation_name: str,
) -> StructuredAuthorRequest:
    prompt_hash = hash_messages(messages)
    return StructuredAuthorRequest(
        messages=messages,
        response_schema_version=SPEECH_EDIT_SCHEMA_VERSION,
        response_schema=response_schema,
        model_config_version=model_config_version,
        operation_name=operation_name,
        metadata=(
            ("promptVersion", SPEECH_EDIT_PROMPT_VERSION),
            ("promptHash", prompt_hash),
        ),
    )


def _passthrough(draft: str) -> SpeechEditResult:
    return SpeechEditResult(
        text=draft,
        requests=(),
        completions=(),
        prompt_hashes=(),
        payloads=(),
        validation_codes=(),
        validation_details=(),
        repaired=False,
    )


def apply_speech_edit(
    *,
    policy: SpeechEditPolicy,
    client: object,
    current_user_message: str,
    draft: str,
    model_config_version: str,
) -> SpeechEditResult:
    """Return a validated final utterance; short drafts never inspect client capability."""

    if not policy.should_edit(draft):
        return _passthrough(draft)
    complete = getattr(client, "complete_structured", None)
    if not callable(complete):
        raise ValueError("eligible speech editing requires structured author capability")
    source_sentences = split_spoken_sentences(draft)
    required_sentence_ids = required_speech_level_sentence_ids(source_sentences)
    response_schema = speech_selection_response_schema(source_sentences, policy)
    base = _base_messages(
        policy=policy,
        current_user_message=current_user_message,
        source_sentences=source_sentences,
        required_sentence_ids=required_sentence_ids,
    )
    first_request = _request(
        messages=base,
        response_schema=response_schema,
        model_config_version=model_config_version,
        operation_name="select-spoken-dialogue",
    )
    first = complete(first_request)
    try:
        text = validate_speech_selection_payload(
            first.payload,
            policy=policy,
            source_sentences=source_sentences,
            required_sentence_ids=required_sentence_ids,
        )
    except SpeechEditValidationError as first_error:
        repair = _repair_messages(base, first.payload, first_error)
        second_request = _request(
            messages=repair,
            response_schema=response_schema,
            model_config_version=model_config_version,
            operation_name="select-spoken-dialogue.repair",
        )
        second = complete(second_request)
        try:
            text = validate_speech_selection_payload(
                second.payload,
                policy=policy,
                source_sentences=source_sentences,
                required_sentence_ids=required_sentence_ids,
            )
        except SpeechEditValidationError as second_error:
            raise SpeechEditInvalidAfterRepair(
                first_codes=first_error.codes, second_codes=second_error.codes
            ) from second_error
        return SpeechEditResult(
            text=text,
            requests=(first_request, second_request),
            completions=(first, second),
            prompt_hashes=(
                dict(first_request.metadata)["promptHash"],
                dict(second_request.metadata)["promptHash"],
            ),
            payloads=(first.payload, second.payload),
            validation_codes=(first_error.codes, ()),
            validation_details=(
                tuple((issue.code, issue.path, issue.message) for issue in first_error.issues),
                (),
            ),
            repaired=True,
        )
    return SpeechEditResult(
        text=text,
        requests=(first_request,),
        completions=(first,),
        prompt_hashes=(dict(first_request.metadata)["promptHash"],),
        payloads=(first.payload,),
        validation_codes=((),),
        validation_details=((),),
        repaired=False,
    )


async def apply_speech_edit_async(
    *,
    policy: SpeechEditPolicy,
    client: object,
    current_user_message: str,
    draft: str,
    model_config_version: str,
) -> SpeechEditResult:
    """Async equivalent using the runtime-checkable native structured capability."""

    if not policy.should_edit(draft):
        return _passthrough(draft)
    complete = getattr(client, "complete_structured_async", None)
    if not callable(complete):
        raise ValueError("eligible speech editing requires async structured author capability")
    source_sentences = split_spoken_sentences(draft)
    required_sentence_ids = required_speech_level_sentence_ids(source_sentences)
    response_schema = speech_selection_response_schema(source_sentences, policy)
    base = _base_messages(
        policy=policy,
        current_user_message=current_user_message,
        source_sentences=source_sentences,
        required_sentence_ids=required_sentence_ids,
    )
    first_request = _request(
        messages=base,
        response_schema=response_schema,
        model_config_version=model_config_version,
        operation_name="select-spoken-dialogue",
    )
    first = await complete(first_request)
    try:
        text = validate_speech_selection_payload(
            first.payload,
            policy=policy,
            source_sentences=source_sentences,
            required_sentence_ids=required_sentence_ids,
        )
    except SpeechEditValidationError as first_error:
        repair = _repair_messages(base, first.payload, first_error)
        second_request = _request(
            messages=repair,
            response_schema=response_schema,
            model_config_version=model_config_version,
            operation_name="select-spoken-dialogue.repair",
        )
        second = await complete(second_request)
        try:
            text = validate_speech_selection_payload(
                second.payload,
                policy=policy,
                source_sentences=source_sentences,
                required_sentence_ids=required_sentence_ids,
            )
        except SpeechEditValidationError as second_error:
            raise SpeechEditInvalidAfterRepair(
                first_codes=first_error.codes, second_codes=second_error.codes
            ) from second_error
        return SpeechEditResult(
            text=text,
            requests=(first_request, second_request),
            completions=(first, second),
            prompt_hashes=(
                dict(first_request.metadata)["promptHash"],
                dict(second_request.metadata)["promptHash"],
            ),
            payloads=(first.payload, second.payload),
            validation_codes=(first_error.codes, ()),
            validation_details=(
                tuple((issue.code, issue.path, issue.message) for issue in first_error.issues),
                (),
            ),
            repaired=True,
        )
    return SpeechEditResult(
        text=text,
        requests=(first_request,),
        completions=(first,),
        prompt_hashes=(dict(first_request.metadata)["promptHash"],),
        payloads=(first.payload,),
        validation_codes=((),),
        validation_details=((),),
        repaired=False,
    )


__all__ = [
    "SpeechEditInvalidAfterRepair",
    "SpeechEditResult",
    "apply_speech_edit",
    "apply_speech_edit_async",
]
