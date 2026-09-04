from __future__ import annotations

import json
from email.message import Message
from http.client import IncompleteRead
from urllib.error import HTTPError
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.outbound.catalog import (
    OUTBOUND_INTERNAL_APIS,
    TTS_DELIVER_UTTERANCE,
)
from relationship_quest_chat.adapters.outbound.tts import (
    HttpTtsClient,
    LocalTtsClient,
    TtsHttpError,
    tts_client_for,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.ports.turn_output import TtsUtterance, VoiceChannel


class _Response:
    """Stand-in for `http.client.HTTPResponse`: `headers` message + `read(amt)`."""

    def __init__(
        self,
        payload: object = None,
        *,
        raw: bytes | None = None,
        content_type: str = "application/json",
        read_error: Exception | None = None,
    ) -> None:
        self._raw = raw if raw is not None else json.dumps(payload).encode()
        self._read_error = read_error
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.read_amounts: list[int | None] = []

    def read(self, amt: int | None = None) -> bytes:
        self.read_amounts.append(amt)
        if self._read_error is not None:
            raise self._read_error
        return self._raw if amt is None else self._raw[:amt]

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _channel(**overrides) -> VoiceChannel:
    fields = dict(
        client_id="cl_ab12cd",
        character_uid=UUID("11111111-1111-4111-8111-111111111111"),
        user_id="user_alice",
        voice_set="61a12029-bc92-4753-97b5-1eb3c71b962c",
    )
    fields.update(overrides)
    return VoiceChannel(**fields)


def _utterance(channel: VoiceChannel | None = None, **overrides) -> TtsUtterance:
    fields = dict(
        channel=channel or _channel(),
        run_id="run_01",
        turn_ref="3",
        seq=0,
        segment_id="character-0",
        text="  반가워요.  ",
    )
    fields.update(overrides)
    return TtsUtterance.build(**fields)


def test_outbound_catalog_names_the_voice_service_utterance_delivery_route() -> None:
    """The wire is voice-service's `POST /tts/delivery/clients/:client_id/utterances`
    (server/docs/contract/v1.md): client id in the path, snake_case body, voice chosen
    by the run's pinned voice identifier, sent as `voice_id` (the platform api
    resolved the character→actor mapping before the run existed). No emotion/profile —
    tts-svc classifies those itself. character_uid/user_id ride along for tracing."""
    assert TTS_DELIVER_UTTERANCE.service == "tts-svc"
    assert TTS_DELIVER_UTTERANCE.operation == "deliver_utterance"
    assert TTS_DELIVER_UTTERANCE.method == "POST"
    assert TTS_DELIVER_UTTERANCE.path == "/api/v1/tts/delivery/clients/{client_id}/utterances"
    assert TTS_DELIVER_UTTERANCE.request_fields == (
        "text",
        "voice_id",
        "trace",
        "idempotency_key",
    )
    # The 2xx body may carry voice-service's issued id; it is advisory, never a gate.
    assert TTS_DELIVER_UTTERANCE.response_fields == ("utterance_id",)
    assert TTS_DELIVER_UTTERANCE in OUTBOUND_INTERNAL_APIS
    for absent in ("emotion", "profile_id", "clientId", "runId", "turnNo", "seq"):
        assert absent not in TTS_DELIVER_UTTERANCE.request_fields


def test_outbound_route_percent_encodes_path_parameters() -> None:
    assert (
        TTS_DELIVER_UTTERANCE.route(client_id="cl_ab12cd")
        == "/api/v1/tts/delivery/clients/cl_ab12cd/utterances"
    )
    assert (
        TTS_DELIVER_UTTERANCE.route(client_id="user 7/#x")
        == "/api/v1/tts/delivery/clients/user%207%2F%23x/utterances"
    )


def test_http_tts_posts_the_utterance_to_the_channel_route_and_treats_2xx_as_accepted() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        seen["authorization"] = request.get_header("Authorization")
        seen["legacy_header"] = request.get_header("X-rqc-internal-token")
        seen["content_type"] = request.get_header("Content-type")
        return _Response({"utterance_id": "u_1", "client_id": "cl_ab12cd"})

    client = HttpTtsClient(
        base_url="http://tts-svc:8787/",
        api_token="svc-secret",
        timeout_seconds=7.5,
        opener=opener,
    )
    utterance = _utterance()
    result = client.speak(utterance)

    # voice-service's issued id wins over the key form when the 202 body carries it.
    assert result.audio_ref == "tts:u_1"
    assert seen == {
        "url": "http://tts-svc:8787/api/v1/tts/delivery/clients/cl_ab12cd/utterances",
        "method": "POST",
        "body": {
            "text": "반가워요.",
            "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
            "trace": {
                "client_id": "cl_ab12cd",
                "character_uid": "11111111-1111-4111-8111-111111111111",
                "user_id": "user_alice",
                "run_id": "run_01",
                "turn_ref": "3",
                "seq": 0,
            },
            "idempotency_key": utterance.idempotency_key,
        },
        "timeout": 7.5,
        "authorization": "Bearer svc-secret",
        "legacy_header": None,
        "content_type": "application/json",
    }


def _client(opener) -> HttpTtsClient:
    return HttpTtsClient(base_url="http://tts-svc:8787", api_token="svc-secret", opener=opener)


@pytest.mark.parametrize("issued", ["script_6f1c0a2e-1b1a-4d2e-9f00-0123456789ab", "u_ab12cd34_7"])
def test_http_tts_prefers_the_voice_service_issued_id_as_the_audio_ref(issued: str) -> None:
    client = _client(lambda request, timeout: _Response({"utterance_id": issued, "cue_id": "c1"}))
    result = client.speak(_utterance())
    assert result.audio_ref == f"tts:{issued}"
    assert not result.audio_ref.startswith("tts:rqc:")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        None,
        [],
        "u_1",
        {"utterance_id": ""},
        {"utterance_id": "   "},
        {"utterance_id": 7},
        {"utterance_id": None},
        {"utterance_id": "u 1"},
        {"utterance_id": "x" * 129},
        {"script_id": "script_1"},
    ],
)
def test_http_tts_falls_back_to_the_idempotency_key_when_the_body_has_no_usable_id(
    payload: object,
) -> None:
    client = _client(lambda request, timeout: _Response(payload))
    utterance = _utterance()
    assert client.speak(utterance).audio_ref == f"tts:{utterance.idempotency_key}"


@pytest.mark.parametrize(
    ("raw", "content_type"),
    [
        (b"accepted", "application/json"),
        (b'{"utterance_id": "u_', "application/json"),
        (b"\xff\xfe", "application/json"),
        (b'{"utterance_id": "u_1"}', "text/plain"),
        (b"", "application/json"),
    ],
)
def test_http_tts_falls_back_when_the_body_is_not_json(raw: bytes, content_type: str) -> None:
    client = _client(lambda request, timeout: _Response(raw=raw, content_type=content_type))
    utterance = _utterance()
    assert client.speak(utterance).audio_ref == f"tts:{utterance.idempotency_key}"


def test_http_tts_falls_back_when_the_body_is_oversized_and_caps_the_read() -> None:
    padded = json.dumps({"utterance_id": "u_1", "pad": "x" * 70_000}).encode()
    response = _Response(raw=padded)
    client = _client(lambda request, timeout: response)
    utterance = _utterance()
    assert client.speak(utterance).audio_ref == f"tts:{utterance.idempotency_key}"
    # The body is read with a numeric cap, never slurped whole.
    assert response.read_amounts and all(isinstance(amt, int) for amt in response.read_amounts)


def test_http_tts_still_accepts_when_reading_the_body_fails() -> None:
    client = _client(lambda request, timeout: _Response(read_error=IncompleteRead(b"")))
    utterance = _utterance()
    assert client.speak(utterance).audio_ref == f"tts:{utterance.idempotency_key}"


def test_http_tts_carries_the_idempotency_key_as_the_request_id() -> None:
    """Cross-service log correlation. The dispatch happens in a worker with no
    originating HTTP request, so the run/turn axis (`rqc:{run}:{turn}:{seq}:{sha12}`,
    which passes the operational-token rule) is the correlation key: voice-svc logs
    the value as its requestId and a Logs Insights substring search on
    `rqc:<run_id>:` joins both services."""
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["request_id"] = request.get_header("X-request-id")
        return _Response({})

    utterance = _utterance()
    HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(utterance)

    assert seen["request_id"] == utterance.idempotency_key


def test_http_tts_sends_no_authorization_header_without_a_token() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["authorization"] = request.get_header("Authorization")
        return _Response({})

    HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(_utterance())
    assert seen["authorization"] is None


def test_http_tts_percent_encodes_the_client_id_in_the_path() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        return _Response({})

    HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(
        _utterance(_channel(client_id="user 7/#x"))
    )
    assert (
        seen["url"] == "http://tts-svc:8787/api/v1/tts/delivery/clients/user%207%2F%23x/utterances"
    )


def test_http_tts_sends_a_null_user_id_when_the_channel_has_none() -> None:
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["body"] = json.loads(request.data)
        return _Response({})

    HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(
        _utterance(_channel(user_id=None))
    )
    assert seen["body"]["trace"]["user_id"] is None
    assert seen["body"]["trace"]["character_uid"] == ("11111111-1111-4111-8111-111111111111")


def test_http_tts_keeps_run_turn_and_seq_only_inside_the_idempotency_key() -> None:
    """voice-service ignores unknown fields, so correlation lives in the key it echoes
    back on the gateway frame — not in extra body fields it would silently drop."""
    seen: dict[str, object] = {}

    def opener(request, timeout):
        seen["body"] = json.loads(request.data)
        return _Response(None)

    HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(
        _utterance(turn_ref="final", seq=1, segment_id="final-1")
    )

    body = seen["body"]
    assert set(body) == {"text", "voice_id", "trace", "idempotency_key"}
    assert body["trace"] == {
        "client_id": "cl_ab12cd",
        "character_uid": "11111111-1111-4111-8111-111111111111",
        "user_id": "user_alice",
        "run_id": "run_01",
        "turn_ref": "final",
        "seq": 1,
    }
    assert body["idempotency_key"].startswith("rqc:run_01:final:1:")


def test_http_tts_raises_on_non_2xx_and_on_unreachable() -> None:
    def rejecting(request, timeout):
        raise HTTPError(request.full_url, 503, "busy", hdrs=None, fp=None)

    with pytest.raises(TtsHttpError, match="503") as caught:
        HttpTtsClient(base_url="http://tts-svc:8787", opener=rejecting).speak(_utterance())
    assert caught.value.status_code == 503
    assert caught.value.retryable is True

    for status in (400, 404, 409):
        # 400 bad request · 404 no gateway attached for that client_id · 409 channel
        # queue full (8): all are one failed attempt → caption fallback, no retry here.
        def rejecting_with(request, timeout, status=status):
            raise HTTPError(request.full_url, status, "rejected", hdrs=None, fp=None)

        with pytest.raises(TtsHttpError, match=str(status)) as caught:
            HttpTtsClient(base_url="http://tts-svc:8787", opener=rejecting_with).speak(_utterance())
        assert caught.value.status_code == status
        assert caught.value.retryable is False

    def unreachable(request, timeout):
        from urllib.error import URLError

        raise URLError("connection refused")

    with pytest.raises(TtsHttpError, match="unreachable") as caught:
        HttpTtsClient(base_url="http://tts-svc:8787", opener=unreachable).speak(_utterance())
    assert caught.value.status_code is None
    assert caught.value.retryable is True


def test_http_tts_refuses_a_channel_without_a_voice_set_without_calling_out() -> None:
    """tts-svc는 `voice_id` 직접 지정만 받는다 — pin이 없으면 400이 확정이므로 요청을
    보내지 않고 같은 실패 계약(자막 폴백)으로 떨어진다."""
    calls = 0

    def opener(request, timeout):
        nonlocal calls
        calls += 1
        return _Response({})

    with pytest.raises(TtsHttpError, match="voice_set"):
        HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(
            _utterance(_channel(voice_set=None))
        )
    assert calls == 0


def test_http_tts_refuses_an_empty_sentence_without_calling_out() -> None:
    calls = 0

    def opener(request, timeout):
        nonlocal calls
        calls += 1
        return _Response({})

    with pytest.raises(TtsHttpError, match="empty"):
        HttpTtsClient(base_url="http://tts-svc:8787", opener=opener).speak(_utterance(text="   "))
    assert calls == 0


def test_factory_uses_local_stub_until_a_base_url_is_set() -> None:
    assert isinstance(tts_client_for(base_url=None), LocalTtsClient)
    assert isinstance(
        tts_client_for(base_url="http://tts-svc:8787"),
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


def test_settings_read_tts_dispatch_mode_defaulting_to_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RQC_TTS_DISPATCH_MODE picks how a turn reaches tts-svc: per sentence as the
    writer streams (current), or the whole utterance once after commit."""
    from relationship_quest_chat.domain.turn_output import TtsDispatchMode

    monkeypatch.delenv("RQC_TTS_DISPATCH_MODE", raising=False)
    assert RuntimeSettings.from_env().tts_dispatch_mode is TtsDispatchMode.SENTENCE
    monkeypatch.setenv("RQC_TTS_DISPATCH_MODE", "utterance")
    assert RuntimeSettings.from_env().tts_dispatch_mode is TtsDispatchMode.UTTERANCE


def test_settings_reject_an_unknown_tts_dispatch_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from relationship_quest_chat.config import SettingsError

    monkeypatch.setenv("RQC_TTS_DISPATCH_MODE", "script")
    with pytest.raises(SettingsError, match="RQC_TTS_DISPATCH_MODE"):
        RuntimeSettings.from_env()


def test_outbound_doc_matches_the_code_catalog() -> None:
    from pathlib import Path

    text = (
        Path(__file__).resolve().parents[1]
        / "docs"
        / "deployment"
        / "chat-svc-outbound-internal-api.md"
    ).read_text(encoding="utf-8")
    assert TTS_DELIVER_UTTERANCE.path in text
    for field in TTS_DELIVER_UTTERANCE.request_fields:
        assert f'"{field}"' in text
    for field in TTS_DELIVER_UTTERANCE.response_fields:
        assert f'"{field}"' in text
    # Both audioRef forms and the reader rule that tells them apart are documented.
    assert "tts:<utterance_id>" in text and "tts:<idempotency_key>" in text
    assert "/v1/synthesize" not in text
    assert "Authorization: Bearer" in text
    assert "audioUrl" not in text
    assert "emotion" in text and "not sent" in text
    assert "idempotency_key" in text and "2xx" in text
    assert "404" in text and "409" in text
    # Both dispatch modes share this route; the doc must say which is which.
    assert "RQC_TTS_DISPATCH_MODE" in text
    assert "`sentence`" in text and "`utterance`" in text


def test_deployment_docs_describe_the_tts_dispatch_mode_variable() -> None:
    from pathlib import Path

    deployment = Path(__file__).resolve().parents[1] / "docs" / "deployment"
    docker = (deployment / "chat-svc-docker.md").read_text(encoding="utf-8")
    inbound = (deployment / "chat-svc-internal-api.md").read_text(encoding="utf-8")
    assert "RQC_TTS_DISPATCH_MODE" in docker
    # utterance mode keeps N audio events but they carry one shared acceptance.
    assert "RQC_TTS_DISPATCH_MODE" in inbound and "utterance" in inbound


def test_internal_alias_package_is_gone() -> None:
    import importlib.util

    assert importlib.util.find_spec("relationship_quest_chat.adapters.internal") is None
    assert importlib.util.find_spec("relationship_quest_chat.adapters.outbound.tts") is not None
