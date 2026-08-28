"""VOD adapters: local stub or outbound HTTP using the internal catalog."""

from __future__ import annotations

import json
from collections.abc import Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from relationship_quest_chat.adapters.outbound.catalog import VOD_RENDER
from relationship_quest_chat.ports.turn_output import MediaClient, VideoResult


class VodHttpError(RuntimeError):
    """vod-svc rejected the render call or returned an unusable body."""

    def __init__(
        self, message: str, *, status_code: int | None = None, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class LocalVodClient:
    """In-process stand-in. Used when `RQC_VOD_BASE_URL` is unset."""

    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[Mapping[str, str], ...] = (),
        idempotency_key: str | None = None,
    ) -> VideoResult:
        del preset_id, character_text, history, idempotency_key
        return VideoResult(f"local-video://{run_id}/{turn_no}")


class HttpVodClient:
    """POST this chapter session's history plus the full new line to vod-svc."""

    def __init__(
        self,
        *,
        base_url: str,
        internal_token: str | None = None,
        timeout_seconds: float = 30.0,
        opener=urlopen,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._timeout_seconds = timeout_seconds
        self._opener = opener

    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[Mapping[str, str], ...] = (),
        idempotency_key: str | None = None,
    ) -> VideoResult:
        del run_id, turn_no, preset_id
        spoken = character_text.strip()
        if not spoken:
            raise VodHttpError("render text must not be empty")
        payload = json.dumps(
            {
                "history": [dict(item) for item in history],
                "text": spoken,
            },
            ensure_ascii=False,
        ).encode()
        request = Request(
            f"{self._base_url}{VOD_RENDER.path}",
            data=payload,
            method=VOD_RENDER.method,
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        if self._internal_token:
            request.add_header("X-RQC-Internal-Token", self._internal_token)
        if idempotency_key:
            request.add_header("Idempotency-Key", idempotency_key)
        try:
            with self._opener(request, timeout=self._timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            raise VodHttpError(
                f"vod-svc render failed with HTTP {exc.code}",
                status_code=exc.code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except URLError as exc:
            raise VodHttpError("vod-svc render is unreachable", retryable=True) from exc
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise VodHttpError("vod-svc render returned non-JSON") from exc
        video_url = body.get("videoUrl") if isinstance(body, dict) else None
        if not isinstance(video_url, str) or not video_url.strip():
            raise VodHttpError("vod-svc render response is missing videoUrl")
        return VideoResult(video_url.strip())


def vod_client_for(
    *,
    base_url: str | None,
    internal_token: str | None = None,
    timeout_seconds: float = 30.0,
) -> MediaClient:
    if base_url:
        return HttpVodClient(
            base_url=base_url,
            internal_token=internal_token,
            timeout_seconds=timeout_seconds,
        )
    return LocalVodClient()
