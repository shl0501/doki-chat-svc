"""TTS adapters: local stub or outbound HTTP using the internal catalog."""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import TTS_SYNTHESIZE
from relationship_quest_chat.ports.turn_output import AudioResult, TtsClient


class TtsHttpError(RuntimeError):
    """tts-svc rejected the synthesize call or returned an unusable body."""


class LocalTtsClient:
    """In-process stand-in. Used when `RQC_TTS_BASE_URL` is unset."""

    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        return AudioResult(f"local-audio://{segment_id}")


class HttpTtsClient:
    """POST the finished sentence text to tts-svc. No emotion, no character id."""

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

    def synthesize(self, segment_id: str, text: str) -> AudioResult:
        del segment_id  # local correlation only; tts-svc receives the spoken text
        spoken = text.strip()
        if not spoken:
            raise TtsHttpError("synthesize text must not be empty")
        payload = json.dumps({"text": spoken}, ensure_ascii=False).encode()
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
                raw = response.read()
        except HTTPError as exc:
            raise TtsHttpError(
                f"tts-svc synthesize failed with HTTP {exc.code}"
            ) from exc
        except URLError as exc:
            raise TtsHttpError("tts-svc synthesize is unreachable") from exc
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TtsHttpError("tts-svc synthesize returned non-JSON") from exc
        audio_url = body.get("audioUrl") if isinstance(body, dict) else None
        if not isinstance(audio_url, str) or not audio_url.strip():
            raise TtsHttpError("tts-svc synthesize response is missing audioUrl")
        return AudioResult(audio_url.strip())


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
