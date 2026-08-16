from __future__ import annotations

import json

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


class _Response:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_outbound_catalog_lists_tts_synthesize_without_emotion() -> None:
    assert TTS_SYNTHESIZE.service == "tts-svc"
    assert TTS_SYNTHESIZE.method == "POST"
    assert TTS_SYNTHESIZE.path == "/v1/synthesize"
    assert TTS_SYNTHESIZE.request_fields == ("text",)
    assert TTS_SYNTHESIZE.response_fields == ("audioUrl",)
    assert TTS_SYNTHESIZE in OUTBOUND_INTERNAL_APIS
    assert "emotion" not in TTS_SYNTHESIZE.request_fields


def test_http_tts_posts_only_the_sentence_text() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        seen["token"] = request.get_header("X-rqc-internal-token")
        return _Response({"audioUrl": "https://cdn.example/a.mp3"})

    client = HttpTtsClient(
        base_url="http://tts-svc:8080/",
        internal_token="svc-secret",
        timeout_seconds=7.5,
        opener=opener,
    )
    result = client.synthesize("character-1", "  반가워요.  ")

    assert result.audio_ref == "https://cdn.example/a.mp3"
    assert seen == {
        "url": "http://tts-svc:8080/v1/synthesize",
        "method": "POST",
        "body": {"text": "반가워요."},
        "timeout": 7.5,
        "token": "svc-secret",
    }


def test_http_tts_rejects_a_body_without_audio_url() -> None:
    client = HttpTtsClient(
        base_url="http://tts-svc:8080",
        opener=lambda request, timeout: _Response({"ok": True}),
    )
    with pytest.raises(TtsHttpError, match="audioUrl"):
        client.synthesize("character-0", "안녕하세요.")


def test_factory_uses_local_stub_until_a_base_url_is_set() -> None:
    assert isinstance(tts_client_for(base_url=None), LocalTtsClient)
    assert isinstance(
        tts_client_for(base_url="http://tts-svc:8080"),
        HttpTtsClient,
    )
    assert tts_client_for(base_url=None).synthesize("s1", "hi").audio_ref == "local-audio://s1"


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
    assert '"text"' in text or "{ \"text\" }" in text
    assert "emotion" in text and "not sent" in text


def test_internal_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.adapters.internal") is None
    assert importlib.util.find_spec("relationship_quest_chat.adapters.outbound.tts") is not None
