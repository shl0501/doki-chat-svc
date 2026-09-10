from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.openai_responses import (
    OpenAIResponsesAuthorClient,
    OpenAIResponsesPermanentAuthorError,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
)
from relationship_quest_chat.ports.author import StructuredAuthorRequest
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


class FakeResponses:
    def __init__(self, response: object) -> None:
        self._response = response
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._response


class FakeClient:
    def __init__(self, response: object) -> None:
        self.responses = FakeResponses(response)


def _request() -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "구조화된 응답을 작성해."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema=CORE_TURN_PROPOSAL_JSON_SCHEMA,
        model_config_version="writer-model-dev-v1",
    )


def _config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve("writer-model-dev-v1")


def test_responses_adapter_sends_pinned_strict_schema_and_returns_metadata() -> None:
    payload = {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "어떤 작품을 봤는데?",
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }
    usage = SimpleNamespace(
        model_dump=lambda: {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30}
    )
    response = SimpleNamespace(
        id="resp_test",
        status="completed",
        output=[],
        output_text=json.dumps(payload),
        model="gpt-5.6-sol-2026-07-01",
        usage=usage,
    )
    fake = FakeClient(response)
    client = OpenAIResponsesAuthorClient(config=_config(), client=fake)

    completion = client.complete_structured(_request())

    call = fake.responses.calls[0]
    assert call["model"] == "gpt-5.6-sol"
    assert call["reasoning"] == {"effort": "none"}
    assert call["store"] is False
    assert "temperature" not in call
    wire_schema = call["text"]["format"]["schema"]
    assert call["text"]["format"]["strict"] is True
    assert "uniqueItems" not in json.dumps(wire_schema)
    assert completion.payload == payload
    assert completion.response_id == "resp_test"
    assert completion.model == "gpt-5.6-sol-2026-07-01"
    assert completion.usage["total_tokens"] == 30


def test_responses_adapter_treats_refusal_as_permanent_failure() -> None:
    refusal_part = SimpleNamespace(type="refusal", refusal="cannot comply")
    response = SimpleNamespace(
        id="resp_refusal",
        status="completed",
        output=[SimpleNamespace(content=[refusal_part])],
        output_text="",
        model="gpt-5.6-sol",
        usage=None,
    )
    client = OpenAIResponsesAuthorClient(config=_config(), client=FakeClient(response))

    with pytest.raises(OpenAIResponsesPermanentAuthorError, match="refused"):
        client.complete_structured(_request())
