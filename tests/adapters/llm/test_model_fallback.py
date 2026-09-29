"""역할별 model route와 예비 모델 전환 규칙."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from relationship_quest_chat.adapters.llm.fallback import routed_client
from relationship_quest_chat.adapters.llm.model_routes import (
    DEFAULT_MODEL_ROUTES,
    ModelRouteError,
    resolve_model_routes,
    route_revisions,
)
from relationship_quest_chat.adapters.llm.provider_budget import ProviderBudgetRejected
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.ports.author import (
    AsyncTextStreamingAuthorClient,
    AuthorClientError,
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
    TextStreamingAuthorClient,
)
from tests.support.paths import REPO_ROOT

PRIMARY = "primary-v1"
BACKUP = "backup-v1"
MODELS = REPO_ROOT / "data" / "models"


def _config(version: str) -> WriterModelConfig:
    return WriterModelConfig(
        config_version=version,
        provider="google-gemini",
        endpoint="generate-content",
        base_url=None,
        api_key_env="GEMINI_API_KEY",
        model=version,
        reasoning_effort="low",
        temperature=None,
        max_output_tokens=600,
        timeout_seconds=60.0,
        max_retries=0,
        store=False,
        source_digest="0" * 64,
    )


def _overloaded() -> AuthorClientError:
    return AuthorClientError("overloaded", retryable=True, failure_kind="server")


def _rejected() -> AuthorClientError:
    return AuthorClientError("bad request", retryable=False, failure_kind="invalid_request")


class _Structured:
    def __init__(self, outcome):
        self.outcome = outcome
        self.requests: list[StructuredAuthorRequest] = []

    def complete_structured(self, request):
        self.requests.append(request)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return StructuredAuthorCompletion(payload={"by": self.outcome}, provider="p", model="m")


class _Text:
    """Emits `deltas` then either fails with `error` or completes."""

    def __init__(self, deltas: tuple[str, ...] = (), error: BaseException | None = None):
        self.deltas = deltas
        self.error = error
        self.requests: list[TextAuthorRequest] = []

    def _completion(self):
        return TextAuthorCompletion(text="".join(self.deltas), provider="p", model="m")

    def complete_text_stream(self, request, on_text_delta=None):
        self.requests.append(request)
        for delta in self.deltas:
            if on_text_delta is not None:
                on_text_delta(delta)
        if self.error is not None:
            raise self.error
        return self._completion()

    async def stream_text(self, request):
        self.requests.append(request)
        for delta in self.deltas:
            yield TextAuthorDelta(text=delta)
        if self.error is not None:
            raise self.error
        yield TextAuthorCompleted(completion=self._completion())


def _structured_request() -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(),
        response_schema_version="s",
        response_schema={},
        model_config_version="authored-in-bundle",
    )


def _text_request() -> TextAuthorRequest:
    return TextAuthorRequest(messages=(), model_config_version="authored-in-bundle")


def _fallback_events(caplog) -> list[dict]:
    events = [json.loads(record.getMessage()) for record in caplog.records]
    return [event for event in events if event.get("event") == "provider.fallback"]


def test_transient_failure_moves_to_the_backup_with_its_own_config_version(caplog) -> None:
    primary, backup = _Structured(_overloaded()), _Structured("backup")
    client = routed_client("assessor", ((_config(PRIMARY), primary), (_config(BACKUP), backup)))

    with caplog.at_level(logging.INFO):
        completion = client.complete_structured(_structured_request())

    assert completion.payload == {"by": "backup"}
    assert [r.model_config_version for r in primary.requests] == [PRIMARY]
    assert [r.model_config_version for r in backup.requests] == [BACKUP]
    assert _fallback_events(caplog) == [
        {
            "attempt": 1,
            "event": "provider.fallback",
            "failureKind": "server",
            "fromModelConfig": PRIMARY,
            "schemaVersion": "rqc-ops-event-v1",
            "toModelConfig": BACKUP,
        }
    ]


@pytest.mark.parametrize(
    "error", [_rejected(), ProviderBudgetRejected()], ids=["invalid_request", "budget"]
)
def test_non_transient_failure_does_not_try_the_backup(error) -> None:
    backup = _Structured("backup")
    client = routed_client(
        "assessor", ((_config(PRIMARY), _Structured(error)), (_config(BACKUP), backup))
    )

    with pytest.raises(AuthorClientError):
        client.complete_structured(_structured_request())
    assert backup.requests == []


def test_last_entry_failure_is_raised_unchanged() -> None:
    error = _overloaded()
    client = routed_client(
        "assessor",
        ((_config(PRIMARY), _Structured(_overloaded())), (_config(BACKUP), _Structured(error))),
    )

    with pytest.raises(AuthorClientError) as raised:
        client.complete_structured(_structured_request())
    assert raised.value is error


def test_text_stream_falls_back_only_before_the_first_delta() -> None:
    seen: list[str] = []
    backup = _Text(("안녕",))
    before = routed_client(
        "dialogue",
        ((_config(PRIMARY), _Text(error=_overloaded())), (_config(BACKUP), backup)),
    )
    assert before.complete_text_stream(_text_request(), seen.append).text == "안녕"
    assert seen == ["안녕"]

    untouched = _Text(("다른 답",))
    after = routed_client(
        "dialogue",
        ((_config(PRIMARY), _Text(("반", ), _overloaded())), (_config(BACKUP), untouched)),
    )
    with pytest.raises(AuthorClientError):
        after.complete_text_stream(_text_request(), seen.append)
    assert untouched.requests == []


def _drain(client) -> list:
    async def run():
        return [event async for event in client.stream_text(_text_request())]

    return asyncio.run(run())


def test_async_stream_falls_back_before_the_first_delta() -> None:
    backup = _Text(("안녕",))
    client = routed_client(
        "dialogue",
        ((_config(PRIMARY), _Text(error=_overloaded())), (_config(BACKUP), backup)),
    )

    events = _drain(client)

    assert [type(event) for event in events] == [TextAuthorDelta, TextAuthorCompleted]
    assert [r.model_config_version for r in backup.requests] == [BACKUP]


def test_async_stream_does_not_splice_a_second_model_after_a_delta() -> None:
    backup = _Text(("다른 답",))
    client = routed_client(
        "dialogue",
        ((_config(PRIMARY), _Text(("반",), _overloaded())), (_config(BACKUP), backup)),
    )

    with pytest.raises(AuthorClientError):
        _drain(client)
    assert backup.requests == []


def test_wrapper_exposes_only_capabilities_every_entry_shares() -> None:
    text_only = routed_client("dialogue", ((_config(PRIMARY), _Text()),))
    mixed = routed_client(
        "dialogue", ((_config(PRIMARY), _Text()), (_config(BACKUP), _Structured("x")))
    )

    assert isinstance(text_only, TextStreamingAuthorClient)
    assert isinstance(text_only, AsyncTextStreamingAuthorClient)
    assert not isinstance(text_only, StructuredAuthorClient)
    assert not isinstance(mixed, TextStreamingAuthorClient)
    assert not isinstance(mixed, StructuredAuthorClient)


def test_routes_default_to_gemini_3_8_then_3_6() -> None:
    routes = resolve_model_routes({}, MODELS)

    assert {role: tuple(c.config_version for c in cs) for role, cs in routes.items()} == dict(
        DEFAULT_MODEL_ROUTES
    )
    assert [c.model for c in routes["dialogue"]] == ["gemini-3.8-flash", "gemini-3.6-flash"]
    assert all(c.endpoint == "generate-content" for c in routes["dialogue"])


def test_route_environment_is_an_ordered_comma_list() -> None:
    env = {"RQC_ASSESSOR_MODEL_CONFIGS": " a-v1 , b-v1 "}

    assert route_revisions(env, "assessor") == ("a-v1", "b-v1")
    assert route_revisions({"RQC_ASSESSOR_MODEL_CONFIGS": "  "}, "assessor") == (
        DEFAULT_MODEL_ROUTES["assessor"]
    )


@pytest.mark.parametrize(
    "raw", ["a-v1,,b-v1", "a-v1,a-v1", "a-v1,b-v1,c-v1,d-v1", "../secret"]
)
def test_malformed_route_environment_is_rejected(raw) -> None:
    with pytest.raises(ModelRouteError, match="RQC_ASSESSOR_MODEL_CONFIGS"):
        route_revisions({"RQC_ASSESSOR_MODEL_CONFIGS": raw}, "assessor")


def test_unknown_model_config_is_rejected() -> None:
    with pytest.raises(ModelRouteError, match="unknown model config missing-v1"):
        resolve_model_routes({"RQC_DIALOGUE_MODEL_CONFIGS": "missing-v1"}, MODELS)
