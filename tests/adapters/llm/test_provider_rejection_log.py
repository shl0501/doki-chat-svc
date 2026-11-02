"""공급자가 4xx로 거절하면 응답 본문의 원인이 WARNING 한 줄로 남는지(`provider.rejected`).

10-29 평가 공급자 400은 본문이 기록되지 않아 원인을 확인할 수 없었다. 예외 메시지에는 여전히
본문을 싣지 않는다(기존 계약). 원인은 플래그가 켜졌을 때 이 로그 줄에만 남는다.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace

import httpx
import openai
import pytest
from google.genai import errors

from relationship_quest_chat.adapters.llm.gemini_native import (
    GeminiNativePermanentAuthorError,
    GeminiNativeTextAuthorClient,
)
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
    OpenAICompatibleChatPermanentAuthorError,
)
from relationship_quest_chat.adapters.llm.provider_errors import log_provider_rejection
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
)
from relationship_quest_chat.ports.author import StructuredAuthorRequest
from tests.support.llm_fakes import (
    GeminiFakeClient,
    gemini_native_config,
    gemini_text_request,
    openai_chat_config,
)

FLAG = "RQC_ERROR_OBSERVABILITY_ENABLED"
LOGGER_NAME = "relationship_quest_chat.adapters.llm.provider_errors"


def _rejections(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == LOGGER_NAME and record.levelno == logging.WARNING
    ]


def _openai_error(status: int, body: object) -> openai.APIStatusError:
    response = httpx.Response(
        status, request=httpx.Request("POST", "https://provider.invalid/v1/chat/completions")
    )
    error_type = openai.BadRequestError if status == 400 else openai.APIStatusError
    return error_type("provider rejected the request", response=response, body=body)


class _RaisingCompletions:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def create(self, **kwargs):
        raise self.error


def test_gemini_native_400_logs_the_body_cause(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(FLAG, "true")
    config = gemini_native_config()
    provider_error = errors.APIError(
        400,
        {
            "error": {
                "code": 400,
                "status": "INVALID_ARGUMENT",
                "message": "Invalid value at 'generation_config.thinking_config'",
            }
        },
    )
    client = GeminiNativeTextAuthorClient(
        config=config, client=GeminiFakeClient([], error=provider_error)
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        with pytest.raises(GeminiNativePermanentAuthorError) as raised:
            client.complete_text_stream(gemini_text_request())

    assert _rejections(caplog) == [
        "provider.rejected provider=google-gemini endpoint=generate-content "
        f"model={config.model} httpStatus=400 errorType=APIError code=400 "
        "status=INVALID_ARGUMENT "
        "message=Invalid value at 'generation_config.thinking_config'"
    ]
    # 예외 메시지는 여전히 본문을 싣지 않는다.
    assert "generation_config" not in str(raised.value)


def test_openai_compatible_400_logs_the_body_cause(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(FLAG, "true")
    config = openai_chat_config()
    error = _openai_error(
        400,
        {
            "message": "Invalid schema for response_format 'core_turn_proposal_v1'",
            "type": "invalid_request_error",
            "code": "invalid_json_schema",
        },
    )
    client = OpenAICompatibleChatAuthorClient(
        config=config,
        client=SimpleNamespace(chat=SimpleNamespace(completions=_RaisingCompletions(error))),
    )
    request = StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "이 턴을 평가해."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema=CORE_TURN_PROPOSAL_JSON_SCHEMA,
        model_config_version=config.config_version,
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        with pytest.raises(OpenAICompatibleChatPermanentAuthorError):
            client.complete_structured(request)

    [line] = _rejections(caplog)
    assert line.startswith(
        f"provider.rejected provider={config.provider} endpoint={config.endpoint} "
        f"model={config.model} httpStatus=400 errorType=BadRequestError "
    )
    assert line.endswith(
        "code=invalid_json_schema status=invalid_request_error "
        "message=Invalid schema for response_format 'core_turn_proposal_v1'"
    )


def test_gemini_compatible_list_body_is_unwrapped(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(FLAG, "true")
    error = _openai_error(
        400,
        [{"error": {"code": 400, "status": "FAILED_PRECONDITION", "message": "location"}}],
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        log_provider_rejection(error, provider="google-gemini", endpoint="chat")

    [line] = _rejections(caplog)
    assert line.endswith("code=400 status=FAILED_PRECONDITION message=location")


def test_rejection_message_is_one_line_and_bounded(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(FLAG, "true")
    error = errors.APIError(400, {"error": {"status": "INVALID_ARGUMENT", "message": "x\n" * 400}})

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        log_provider_rejection(error, provider="google-gemini", endpoint="generate-content")

    [line] = _rejections(caplog)
    message = line.split(" message=", 1)[1]
    assert "\n" not in line
    assert len(message) == 300


@pytest.mark.parametrize(
    ("enabled", "status"),
    [("false", 400), ("true", 429), ("true", 500), ("true", 503)],
)
def test_no_rejection_line_when_disabled_or_not_a_4xx_rejection(
    monkeypatch, caplog: pytest.LogCaptureFixture, enabled: str, status: int
) -> None:
    monkeypatch.setenv(FLAG, enabled)
    error = errors.APIError(status, {"error": {"status": "X", "message": "body"}})

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        log_provider_rejection(error, provider="google-gemini", endpoint="generate-content")

    # 429도 4xx 거절이므로 본문을 남긴다. 5xx는 본문 대신 기존 실패 이벤트가 맡는다.
    expected = 1 if enabled == "true" and status == 429 else 0
    assert len(_rejections(caplog)) == expected

