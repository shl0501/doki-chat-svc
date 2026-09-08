"""Redacted, provider-neutral retry metadata. No exception message classification."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def error_metadata(error: BaseException) -> dict[str, object]:
    status = None
    for source in (error, getattr(error, "response", None)):
        candidate = getattr(source, "status_code", None) or getattr(source, "code", None)
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            status = candidate
            break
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


def disable_openai_retries(client):
    """Also cover injected/traced real SDK clients; simple test fakes have no policy."""
    if isinstance(getattr(client, "max_retries", None), int):
        return client.with_options(max_retries=0)
    return client
