"""자산 원문에 저장되는 locale 메타데이터 검증."""

from __future__ import annotations

import re
from typing import Any

LOCALE_TOKEN_PATTERN = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?\Z")


def payload_locale(payload: dict[str, Any]) -> str:
    value = payload.get("locale", "ko")
    if not isinstance(value, str) or LOCALE_TOKEN_PATTERN.fullmatch(value) is None:
        raise ValueError("asset locale must be a valid content locale token")
    return value


def without_locale(payload: dict[str, Any]) -> dict[str, Any]:
    """원문/hash는 유지하고 도메인 필드 파서에는 검증된 메타데이터를 제외한다."""
    payload_locale(payload)
    return {key: value for key, value in payload.items() if key != "locale"}
