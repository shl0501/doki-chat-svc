"""턴 카메라 관찰 블록은 provider에는 가지만 Langfuse 추적에는 남지 않는다.

실제 Langfuse SDK(고정 버전)와 `langfuse.openai` 래퍼를 메모리 span exporter와 가짜 HTTP
transport 위에서 돌려, 내보내지는 generation input에 블록이 없는지 본다.
"""

from __future__ import annotations

import json

import httpx
import pytest
from langfuse import Langfuse, get_client
from langfuse._client.resource_manager import LangfuseResourceManager
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from relationship_quest_chat.adapters.llm import factory as factory_mod
from relationship_quest_chat.adapters.llm.langfuse_masking import (
    REDACTED_OBSERVATION,
    install_observation_mask,
    mask_observation_blocks,
)
from relationship_quest_chat.domain.prompting.observation import (
    ObservationItem,
    render_observation_block,
)

_BLOCK = render_observation_block(
    (ObservationItem("face.smile", 0.0, for_s=3.0), ObservationItem("head.nod", 2.0)), "ko"
)
_MESSAGES = [
    {"role": "system", "content": "고정 시스템 프롬프트"},
    {"role": "system", "content": _BLOCK},
    {"role": "user", "content": "오늘 좀 피곤해요."},
]


@pytest.fixture
def clean_langfuse(monkeypatch):
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_TRACING_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    LangfuseResourceManager.reset()
    yield
    LangfuseResourceManager.reset()


def _exporting_client(exporter: InMemorySpanExporter, **kwargs) -> Langfuse:
    return Langfuse(
        public_key="pk-lf-unit-fixture",
        secret_key="sk-lf-unit-fixture",
        base_url="http://langfuse.invalid",
        span_exporter=exporter,
        **kwargs,
    )


def _exported_inputs(exporter: InMemorySpanExporter) -> list[str]:
    """내보낸 span의 input 속성을 사람이 읽는 문자열로 (JSON 이스케이프를 풀어서)."""

    get_client().flush()
    return [
        json.dumps(json.loads(span.attributes["langfuse.observation.input"]), ensure_ascii=False)
        for span in exporter.get_finished_spans()
        if "langfuse.observation.input" in span.attributes
    ]


def test_mask_replaces_only_the_observation_block() -> None:
    masked = mask_observation_blocks(data=_MESSAGES)
    assert masked == [
        _MESSAGES[0],
        {"role": "system", "content": REDACTED_OBSERVATION},
        _MESSAGES[2],
    ]
    assert mask_observation_blocks(data={"output": "반가워요"}) == {"output": "반가워요"}
    assert mask_observation_blocks(data=None) is None


def test_first_client_gets_the_mask_through_the_supported_constructor(
    clean_langfuse, monkeypatch
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-unit-fixture")
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")
    install_observation_mask()
    install_observation_mask()
    assert get_client()._mask is mask_observation_blocks


def test_existing_client_is_composed_and_generation_input_is_masked(clean_langfuse) -> None:
    exporter = InMemorySpanExporter()
    seen: list[object] = []

    def earlier_mask(*, data, **_):
        seen.append(data)
        return data

    _exporting_client(exporter, mask=earlier_mask)
    install_observation_mask()
    install_observation_mask()  # idempotent: no double wrapping

    with get_client().start_as_current_observation(
        name="generate-character-dialogue", as_type="generation", input=_MESSAGES
    ):
        pass

    inputs = _exported_inputs(exporter)
    assert inputs and all("카메라 관찰" not in text for text in inputs)
    assert any(REDACTED_OBSERVATION in text and "오늘 좀 피곤해요." in text for text in inputs)
    # 앞선 mask도 계속 돈다 — 관찰을 가린 뒤의 값을 받는다.
    assert seen and "카메라 관찰" not in json.dumps(seen, ensure_ascii=False)


def test_langfuse_openai_wrapper_sends_the_block_but_does_not_trace_it(clean_langfuse) -> None:
    from langfuse.openai import OpenAI as LangfuseOpenAI

    exporter = InMemorySpanExporter()
    _exporting_client(exporter)
    install_observation_mask()
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 0,
                "model": "unit-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "그랬구나."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    client = LangfuseOpenAI(
        api_key="test-key",
        base_url="http://provider.invalid/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    client.chat.completions.create(model="unit-model", messages=_MESSAGES)

    assert sent and sent[0]["messages"][1]["content"] == _BLOCK
    inputs = _exported_inputs(exporter)
    assert inputs and all("카메라 관찰" not in text for text in inputs)
    assert any(REDACTED_OBSERVATION in text for text in inputs)


def test_factory_installs_the_mask_before_building_a_traced_client(monkeypatch) -> None:
    from relationship_quest_chat.adapters.content.local_registries import (
        LocalModelConfigRegistry,
    )
    from tests.support.paths import REPO_ROOT

    calls: list[str] = []
    monkeypatch.setattr(factory_mod, "install_observation_mask", lambda: calls.append("mask"))
    monkeypatch.setattr(factory_mod, "_langfuse_client", lambda: object())
    config = LocalModelConfigRegistry(REPO_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )
    factory_mod.build_author_client(config=config, api_key="test-key", langfuse_tracing=True)
    factory_mod.build_author_client(config=config, api_key="test-key")
    assert calls == ["mask"]
