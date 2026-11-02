"""Redacted, provider-neutral retry metadata. No exception message classification."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from relationship_quest_chat.config import error_observability_enabled

LOGGER = logging.getLogger(__name__)
_MAX_REJECTION_MESSAGE = 300
_MAX_REJECTION_TOKEN = 64


def _http_status(error: BaseException) -> int | None:
    status = None
    for source in (error, getattr(error, "response", None)):
        candidate = getattr(source, "status_code", None) or getattr(source, "code", None)
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            status = candidate
            break
    return status


def error_metadata(error: BaseException) -> dict[str, object]:
    status = _http_status(error)
    name = type(error).__name__.lower()
    if status == 408 or isinstance(error, TimeoutError) or "timeout" in name:
        retryable, kind = True, "timeout"
    elif status == 429:
        retryable, kind = True, "rate_limit"
    elif status in {401, 403}:
        retryable, kind = False, "authentication"
    elif status == 409 or (status is not None and status >= 500):
        retryable, kind = True, "server"
    elif status is not None and 400 <= status < 500:
        retryable, kind = False, "invalid_request"
    else:
        retryable, kind = True, "transport"
    return {
        "retryable": retryable,
        "retry_after_seconds": _retry_after(error),
        "failure_kind": kind,
    }


def _retry_after(error: BaseException) -> float | None:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        value = float(raw)
    except (ValueError, TypeError):
        try:
            value = (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, value) if math.isfinite(value) else None


def _one_line(value: object, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] if text else None


def _rejection_body(error: BaseException) -> Mapping[str, object] | str | None:
    """SDK가 이미 읽어 둔 응답 본문. openai는 `body`(`error` 안쪽), google-genai는 `details`."""

    body = getattr(error, "body", None)
    if body is None:
        body = getattr(error, "details", None)
    if body is None:
        response = getattr(error, "response", None)
        try:
            body = getattr(response, "text", None)
        except Exception:  # noqa: BLE001 - 스트림 응답은 본문을 아직 안 읽었을 수 있다.
            body = None
    if isinstance(body, (list, tuple)) and body and isinstance(body[0], Mapping):
        body = body[0]
    if isinstance(body, Mapping):
        inner = body.get("error")
        return inner if isinstance(inner, Mapping) else body
    if isinstance(body, (str, bytes)):
        text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
        return text or None
    return None


def log_provider_rejection(
    error: BaseException,
    *,
    provider: str,
    endpoint: str,
    model: str | None = None,
) -> None:
    """공급자 4xx 응답 본문의 `error.code`·`error.status`·`error.message`를 WARNING 한 줄로 남긴다.

    운영 이벤트는 자유 문자열을 받지 않으므로 일반 로그 줄이다. 메시지는 한 줄로 접어 300자로
    자른다. `RQC_ERROR_OBSERVABILITY_ENABLED`가 꺼져 있거나 4xx가 아니면 아무것도 하지 않는다.
    """

    if not error_observability_enabled():
        return
    status = _http_status(error)
    if status is None or not 400 <= status < 500:
        return
    body = _rejection_body(error)
    code: object = None
    status_text: object = getattr(error, "status", None)
    message: object = None
    if isinstance(body, Mapping):
        code = body.get("code")
        status_text = body.get("status") or body.get("type") or status_text
        message = body.get("message")
    elif isinstance(body, str):
        message = body
    if message is None:
        candidate = getattr(error, "message", None)
        message = candidate if isinstance(candidate, str) else None
    LOGGER.warning(
        "provider.rejected provider=%s endpoint=%s model=%s httpStatus=%s errorType=%s "
        "code=%s status=%s message=%s",
        provider,
        endpoint,
        model,
        status,
        type(error).__name__,
        _one_line(code, _MAX_REJECTION_TOKEN),
        _one_line(status_text, _MAX_REJECTION_TOKEN),
        _one_line(message, _MAX_REJECTION_MESSAGE),
    )


def disable_openai_retries(client):
    """Also cover injected/traced real SDK clients; simple test fakes have no policy."""
    if isinstance(getattr(client, "max_retries", None), int):
        return client.with_options(max_retries=0)
    return client
