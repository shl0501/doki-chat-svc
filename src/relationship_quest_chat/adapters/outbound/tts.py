"""TTS adapters: local stub or outbound HTTP using the internal catalog.

tts-svc (voice-service, `server/docs/contract/product-api-v1.md`) does not return
audio. It accepts text for the app's voice channel — the gateway line attached
under `client_id` — and streams it there; chat-svc only learns "accepted" (202 /
any 2xx). The returned `audio_ref` is the opaque `tts:<...>` marker the SSE
`audio` event carries: `tts:<utterance_id>` when the 2xx body carries
voice-service's issued id (the key that resolves its delivery ledger directly),
otherwise `tts:<idempotencyKey>` (voice-service also indexes that key, so a lost
or older-shaped body still leaves a resolvable marker). The body is advisory —
it never turns an accepted request into a failure. Whether one request carries a
sentence or the whole line is the caller's `TtsDispatchMode`; this adapter is
the same either way.
"""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import TTS_DELIVER_UTTERANCE
from relationship_quest_chat.ports.turn_output import AudioResult, TtsClient, TtsUtterance


class TtsHttpError(RuntimeError):
    """tts-svc rejected the dispatch or was unreachable."""

    def __init__(
        self, message: str, *, status_code: int | None = None, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


# The 202 body is small (ids, classifier summary, a few lines); anything past this is
# not the contract we read. Reading it capped also bounds a misbehaving upstream.
_MAX_ACCEPT_BODY_BYTES = 64 * 1024
_MAX_UTTERANCE_ID_CHARS = 128


def _accepted(utterance: TtsUtterance, issued_id: str | None = None) -> AudioResult:
    return AudioResult(f"tts:{issued_id or utterance.idempotency_key}")


def _issued_utterance_id(response) -> str | None:
    """voice-service's `utterance_id` from a 2xx body, or None. Never raises.

    Acceptance was decided by the status line; the body only upgrades the marker.
    So every way the body can be wrong (not JSON, truncated, oversized, read error,
    missing or malformed id) collapses to None and the key form is used instead.
    """
    try:
        headers = getattr(response, "headers", None)
        content_type = headers.get_content_type() if headers is not None else ""
        if content_type != "application/json" and not content_type.endswith("+json"):
            return None
        raw = response.read(_MAX_ACCEPT_BODY_BYTES + 1)
        if not raw or len(raw) > _MAX_ACCEPT_BODY_BYTES:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        value = parsed.get("utterance_id")
        if not isinstance(value, str) or not value or len(value) > _MAX_UTTERANCE_ID_CHARS:
            return None
        if any(char.isspace() for char in value):
            return None
        return value
    except Exception:  # noqa: BLE001 — advisory read; acceptance already stands
        return None


class LocalTtsClient:
    """In-process stand-in. Used when `RQC_TTS_BASE_URL` is unset."""

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        return _accepted(utterance)


class HttpTtsClient:
    """POST one utterance (a sentence, or a whole line) for the app's voice channel.

    Bearer token = voice-service `API_TOKEN`. `voice_id` is the run's pinned
    canonical Voice UUID, populated by the platform api before the run is created,
    and is sent on the wire under the same name. Voice names and legacy set
    aliases are not accepted by voice-service.
    No profile or emotion is sent because voice-service classifies each line.
    Run/turn/seq travel only inside `idempotency_key`, which tts-svc echoes on the
    gateway frame — voice-service drops unknown body fields silently.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_token: str | None = None,
        timeout_seconds: float = 10.0,
        opener=urlopen,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_token = api_token
        self._timeout_seconds = timeout_seconds
        self._opener = opener

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        spoken = utterance.text.strip()
        if not spoken:
            raise TtsHttpError("speak text must not be empty")
        channel = utterance.channel
        if channel.voice_id is None:
            # tts-svc는 `voice_id` 직접 지정만 받는다.
            # run에 pin된 Voice가 없으면 400이 확정이므로 요청을 보내지 않고 같은
            # 실패 계약(자막 폴백)으로 떨어뜨린다 — 원인은 캐릭터→Voice 매핑 미지정.
            raise TtsHttpError("voice channel has no voice_id pinned", status_code=None)
        body = {
            "text": spoken,
            "voice_id": channel.voice_id,
            "trace": {
                "client_id": channel.client_id,
                "character_uid": str(channel.character_uid),
                "user_id": channel.user_id,
                "run_id": utterance.run_id,
                "turn_ref": utterance.turn_ref,
                "seq": utterance.seq,
            },
            "idempotency_key": utterance.idempotency_key,
        }
        context = utterance.emotion_context
        if context is not None:
            # voice-svc 감정 분류(jev)의 맥락. 모르는 판의 voice-svc 는 이 칸을 그대로 버린다.
            body["emotion_context"] = {
                "character": context.character,
                "user": context.user,
                "previous": list(utterance.previous),
            }
        payload = json.dumps(body, ensure_ascii=False).encode()
        request = Request(
            f"{self._base_url}{TTS_DELIVER_UTTERANCE.route(client_id=channel.client_id)}",
            data=payload,
            method=TTS_DELIVER_UTTERANCE.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        # 서비스 간 로그 상관관계. 발송은 워커에서 일어나 원 HTTP 요청 id 가 없으므로
        # run/턴 축의 idempotency_key(`rqc:{run_id}:{turn_ref}:{seq}:{sha12}` — 토큰
        # 규칙 통과)를 그대로 쓴다. voice-svc 로그의 requestId 로 이 발화가 어느 run
        # 의 어느 턴에서 왔는지 역추적된다.
        request.add_header("X-Request-Id", utterance.idempotency_key)
        if self._api_token:
            request.add_header("Authorization", f"Bearer {self._api_token}")
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                # any 2xx is acceptance; the body may carry voice-service's issued id
                issued = _issued_utterance_id(response)
        except HTTPError as exc:
            # 400 bad input · 404 no gateway attached for client_id · 409 line queue full.
            # All one failed attempt for the caller (caption fallback); the code is kept
            # for the log line only. The client id is a capability: never echo it.
            raise TtsHttpError(
                f"tts-svc speak failed with HTTP {exc.code}",
                status_code=exc.code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except URLError as exc:
            raise TtsHttpError("tts-svc speak is unreachable", retryable=True) from exc
        return _accepted(utterance, issued)


def tts_client_for(
    *,
    base_url: str | None,
    api_token: str | None = None,
    timeout_seconds: float = 10.0,
) -> TtsClient:
    if base_url:
        return HttpTtsClient(
            base_url=base_url,
            api_token=api_token,
            timeout_seconds=timeout_seconds,
        )
    return LocalTtsClient()
