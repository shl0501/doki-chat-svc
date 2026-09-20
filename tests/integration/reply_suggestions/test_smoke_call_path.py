"""smoke script의 호출 경로·결과 payload 규약 시험.

scripts test layer는 제품 계층을 import할 수 없으므로 adapter 반환 타입과 실패 타입이
필요한 검증은 이 layer가 소유한다. 실제 provider 호출은 없다: builder를 대체해 가짜
transport를 주입한다.
"""

from __future__ import annotations

import asyncio
import json

from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
)
from scripts import reply_suggestions_smoke as smoke


class _FailingAsyncClient:
    """호출은 실패하지만 종료는 반드시 불려야 하는 가짜 transport."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error or AuthorClientError(
            "provider down", failure_kind="timeout", retryable=False
        )
        self.close_count = 0

    async def complete_structured_async(self, request):
        raise self.error

    async def aclose(self) -> None:
        self.close_count += 1


class _ReadyAsyncClient:
    """schema는 통과하지만 발화 원문은 출력에 남지 않아야 하는 가짜 transport."""

    def __init__(self) -> None:
        self.close_count = 0

    async def complete_structured_async(self, request) -> StructuredAuthorCompletion:
        return StructuredAuthorCompletion(
            payload={"replies": ["가", "나", "다"]},
            provider="google-gemini",
            model="gemini-3.5-flash-lite",
            usage={"totalTokens": 41},
            response_id="response-1",
            provider_latency_ms=17,
            endpoint="generate-content",
            response_metadata={"finishReason": "STOP"},
        )

    async def aclose(self) -> None:
        self.close_count += 1


class _TransportWithoutCloser:
    """aclose가 없는 adapter shape은 예외 없이 통과해야 한다."""

    async def complete_structured_async(self, request) -> StructuredAuthorCompletion:
        return StructuredAuthorCompletion(
            payload={"replies": ["가", "나", "다"]},
            provider="google-gemini",
            model="gemini-3.5-flash-lite",
        )


def _call_with(monkeypatch, client):
    monkeypatch.setattr(smoke, "build_author_client", lambda **kwargs: client)
    config = smoke._config()
    return asyncio.run(smoke._call(config, "test-key", smoke._synthetic_request(config)))


def test_call_closes_the_transport_when_the_adapter_fails(monkeypatch) -> None:
    client = _FailingAsyncClient()

    payload, code = _call_with(monkeypatch, client)

    assert code == smoke.EXIT_FAILED
    assert payload["reasonCode"] == "PROVIDER_UNAVAILABLE"
    assert payload["failureKind"] == "timeout"
    assert payload["retryable"] is False
    assert client.close_count == 1


def test_call_closes_the_transport_when_the_result_deadline_expires(monkeypatch) -> None:
    client = _FailingAsyncClient(error=TimeoutError("no parsed result"))

    payload, code = _call_with(monkeypatch, client)

    assert code == smoke.EXIT_FAILED
    assert payload["reasonCode"] == "TIMEOUT"
    assert client.close_count == 1


def test_result_failure_is_reported_without_the_provider_message(monkeypatch) -> None:
    client = _FailingAsyncClient(
        error=AuthorClientError("key=leaky rpc failed", failure_kind="unavailable")
    )

    payload, _ = _call_with(monkeypatch, client)

    assert "leaky" not in json.dumps(payload, ensure_ascii=False)


def test_ready_result_reports_schema_usage_and_latency_without_reply_text(monkeypatch) -> None:
    client = _ReadyAsyncClient()

    payload, code = _call_with(monkeypatch, client)

    assert code == smoke.EXIT_OK
    assert payload["status"] == "ready"
    assert payload["schemaPassed"] is True
    assert payload["replyCount"] == 3
    assert payload["replyCharCounts"] == [1, 1, 1]
    assert payload["usage"] == {"totalTokens": 41}
    assert payload["providerLatencyMs"] == 17
    assert payload["finishReason"] == "STOP"
    assert payload["replyTextIncluded"] is False
    assert "가" not in json.dumps(payload, ensure_ascii=False)
    assert client.close_count == 1


def test_result_without_a_closer_still_succeeds(monkeypatch) -> None:
    payload, code = _call_with(monkeypatch, _TransportWithoutCloser())

    assert code == smoke.EXIT_OK
    assert payload["status"] == "ready"
