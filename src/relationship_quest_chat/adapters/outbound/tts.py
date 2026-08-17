"""TTS adapters: local stub or outbound HTTP using the internal catalog.

tts-svc no longer returns an audio URL. It accepts one sentence for the app's
voice channel (identified by `clientId`) and streams it through the gateway;
chat-svc only learns "accepted" (any 2xx). The returned `audio_ref` is the
opaque `tts:<idempotencyKey>` marker the SSE `audio` event carries.
"""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import TTS_SYNTHESIZE
from relationship_quest_chat.ports.turn_output import AudioResult, TtsClient, TtsUtterance


class TtsHttpError(RuntimeError):
    """tts-svc rejected the dispatch or was unreachable."""


def _accepted(utterance: TtsUtterance) -> AudioResult:
    return AudioResult(f"tts:{utterance.idempotency_key}")


def _turn_no_field(turn_ref: str) -> int | str:
    return int(turn_ref) if turn_ref.isdigit() else turn_ref


class LocalTtsClient:
    """In-process stand-in. Used when `RQC_TTS_BASE_URL` is unset."""

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        return _accepted(utterance)


class HttpTtsClient:
    """POST one sentence for the app's voice channel. No emotion, no character id."""

    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str | None = None,
        timeout_seconds: float = 10.0,
        opener=urlopen,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._timeout_seconds = timeout_seconds
        self._opener = opener

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        spoken = utterance.text.strip()
        if not spoken:
            raise TtsHttpError("speak text must not be empty")
        payload = json.dumps(
            {
                "clientId": utterance.client_id,
                "text": spoken,
                "idempotencyKey": utterance.idempotency_key,
                "runId": utterance.run_id,
                "turnNo": _turn_no_field(utterance.turn_ref),
                "seq": utterance.seq,
            },
            ensure_ascii=False,
        ).encode()
        request = Request(
            f"{self._base_url}{TTS_SYNTHESIZE.path}",
            data=payload,
            method=TTS_SYNTHESIZE.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        if self._internal_token:
            request.add_header("X-RQC-Internal-Token", self._internal_token)
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                response.read()  # drain; any 2xx is acceptance, body is not a contract
        except HTTPError as exc:
            raise TtsHttpError(f"tts-svc speak failed with HTTP {exc.code}") from exc
        except URLError as exc:
            raise TtsHttpError("tts-svc speak is unreachable") from exc
        return _accepted(utterance)


def tts_client_for(
    *,
    base_url: str | None,
    internal_token: str | None = None,
    timeout_seconds: float = 10.0,
) -> TtsClient:
    if base_url:
        return HttpTtsClient(
            base_url=base_url,
            internal_token=internal_token,
            timeout_seconds=timeout_seconds,
        )
    return LocalTtsClient()
