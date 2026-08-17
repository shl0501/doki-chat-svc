from __future__ import annotations

import json
from urllib.error import HTTPError

import pytest

from relationship_quest_chat.adapters.outbound.catalog import (
    OUTBOUND_INTERNAL_APIS,
    TTS_SYNTHESIZE,
)
from relationship_quest_chat.adapters.outbound.tts import (
    HttpTtsClient,
    LocalTtsClient,
    TtsHttpError,
    tts_client_for,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.ports.turn_output import TtsUtterance


class _Response:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _utterance(**overrides) -> TtsUtterance:
    fields = dict(
        client_id="cl_ab12cd",
        run_id="run_01",
        turn_ref="3",
        seq=0,
        segment_id="character-0",
        text="  반가워요.  ",
    )
    fields.update(overrides)
    return TtsUtterance.build(**fields)


def test_outbound_catalog_lists_tts_channel_dispatch_without_emotion() -> None:
    assert TTS_SYNTHESIZE.service == "tts-svc"
    assert TTS_SYNTHESIZE.method == "POST"
    assert TTS_SYNTHESIZE.path == "/v1/synthesize"
    assert TTS_SYNTHESIZE.request_fields == (
        "clientId",
        "text",
        "idempotencyKey",
        "runId",
        "turnNo",
        "seq",
    )
    assert TTS_SYNTHESIZE.response_fields == ()
    assert TTS_SYNTHESIZE in OUTBOUND_INTERNAL_APIS
    assert "emotion" not in TTS_SYNTHESIZE.request_fields


def test_http_tts_posts_the_utterance_and_treats_2xx_as_accepted() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        seen["token"] = request.get_header("X-rqc-internal-token")
        return _Response({})  # tts-svc body is ignored

    client = HttpTtsClient(
        base_url="http://tts-svc:8080/",
        internal_token="svc-secret",
        timeout_seconds=7.5,
        opener=opener,
    )
    utterance = _utterance()
    result = client.speak(utterance)

    assert result.audio_ref == f"tts:{utterance.idempotency_key}"
    assert seen == {
        "url": "http://tts-svc:8080/v1/synthesize",
        "method": "POST",
        "body": {
            "clientId": "cl_ab12cd",
            "text": "반가워요.",
            "idempotencyKey": utterance.idempotency_key,
            "runId": "run_01",
            "turnNo": 3,
            "seq": 0,
        },
        "timeout": 7.5,
        "token": "svc-secret",
    }


def test_http_tts_sends_final_turn_ref_as_the_string_final() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["body"] = json.loads(request.data)
        return _Response(None)

    HttpTtsClient(base_url="http://tts-svc:8080", opener=opener).speak(
        _utterance(turn_ref="final", seq=1, segment_id="final-1")
    )

    assert seen["body"]["turnNo"] == "final"
    assert seen["body"]["seq"] == 1


def test_http_tts_raises_on_non_2xx_and_on_unreachable() -> None:
    def rejecting(request, timeout):
        raise HTTPError(request.full_url, 503, "busy", hdrs=None, fp=None)

    with pytest.raises(TtsHttpError, match="503"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=rejecting).speak(_utterance())

    def unreachable(request, timeout):
        from urllib.error import URLError

        raise URLError("connection refused")

    with pytest.raises(TtsHttpError, match="unreachable"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=unreachable).speak(_utterance())


def test_http_tts_refuses_an_empty_sentence_without_calling_out() -> None:
    calls = 0

    def opener(request, timeout):
        nonlocal calls
        calls += 1
        return _Response({})

    with pytest.raises(TtsHttpError, match="empty"):
        HttpTtsClient(base_url="http://tts-svc:8080", opener=opener).speak(_utterance(text="   "))
    assert calls == 0


def test_factory_uses_local_stub_until_a_base_url_is_set() -> None:
    assert isinstance(tts_client_for(base_url=None), LocalTtsClient)
    assert isinstance(
        tts_client_for(base_url="http://tts-svc:8080"),
        HttpTtsClient,
    )
    utterance = _utterance()
    assert (
        tts_client_for(base_url=None).speak(utterance).audio_ref
        == f"tts:{utterance.idempotency_key}"
    )


def test_settings_read_optional_tts_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_TTS_BASE_URL", "https://tts.internal")
    monkeypatch.setenv("RQC_TTS_TIMEOUT_SECONDS", "8")
    settings = RuntimeSettings.from_env()
    assert settings.tts_base_url == "https://tts.internal"
    assert settings.tts_timeout_seconds == 8.0


def test_outbound_doc_matches_the_code_catalog() -> None:
    from pathlib import Path

    text = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "deployment"
        / "chat-svc-outbound-internal-api.md"
    ).read_text(encoding="utf-8")
    assert TTS_SYNTHESIZE.path in text
    for field in TTS_SYNTHESIZE.request_fields:
        assert f'"{field}"' in text
    assert "audioUrl" not in text
    assert "emotion" in text and "not sent" in text
    assert "idempotencyKey" in text and "2xx" in text


def test_internal_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.adapters.internal") is None
    assert importlib.util.find_spec("relationship_quest_chat.adapters.outbound.tts") is not None
