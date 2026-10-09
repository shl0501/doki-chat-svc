"""Langfuse 추적에서 턴 카메라 관찰 블록을 가린다.

관찰 블록은 provider 요청에는 실리지만 추적·로그에는 남지 않아야 한다. Langfuse SDK의
공식 `mask` 훅을 쓴다 — SDK가 observation의 input/output/metadata를 내보내기 전에 부른다.
`langfuse.openai` 래퍼도 생성마다 `get_client()`로 같은 resource manager의 mask를 물려받으므로
훅 하나로 OpenAI 호환 경로와 Gemini native 경로를 모두 덮는다.

블록은 머리글(`observation_block_headers()`)로 알아본다. 머리글이 들어간 문자열은 통째로
가린다 — 다른 텍스트와 합쳐졌을 때도 덜 가리기보다 더 가린다.
"""

from __future__ import annotations

import threading
from typing import Any

from relationship_quest_chat.domain.prompting.observation import is_observation_block

REDACTED_OBSERVATION = "[camera observation redacted]"

_install_lock = threading.Lock()


def mask_observation_blocks(*, data: Any, **_: Any) -> Any:
    """Langfuse `MaskFunction`. 관찰 블록 문자열만 바꾸고 나머지는 그대로 돌려준다."""

    if isinstance(data, str):
        return REDACTED_OBSERVATION if is_observation_block(data) else data
    if isinstance(data, dict):
        return {key: mask_observation_blocks(data=value) for key, value in data.items()}
    if isinstance(data, list | tuple):
        return [mask_observation_blocks(data=value) for value in data]
    return data


def _composed(existing: Any) -> Any:
    if existing is None or getattr(existing, "_masks_observation", False):
        return mask_observation_blocks if existing is None else existing

    def mask(*, data: Any, **kwargs: Any) -> Any:
        return existing(data=mask_observation_blocks(data=data), **kwargs)

    mask._masks_observation = True  # type: ignore[attr-defined]
    return mask


mask_observation_blocks._masks_observation = True  # type: ignore[attr-defined]


def install_observation_mask() -> None:
    """추적 client를 만들기 전에 부른다. 여러 번 불러도 같다.

    아직 Langfuse client가 없으면 공식 생성자 인자 `Langfuse(mask=...)`로 첫 client를 만든다.
    다른 코드가 먼저 client를 만들었다면(스크립트 등) 이미 고정된 resource manager의 mask에
    관찰 마스크를 덧씌운다. 후자는 고정 버전(langfuse==4.14.2)의 resource manager 속성에
    기대므로, 버전을 올릴 때 `tests/adapters/llm/test_langfuse_masking.py`가 지켜 본다.
    """

    from langfuse import Langfuse
    from langfuse._client.resource_manager import LangfuseResourceManager

    with _install_lock:
        with LangfuseResourceManager._lock:
            instances = list(LangfuseResourceManager._instances.values())
        if not instances:
            Langfuse(mask=mask_observation_blocks)
            return
        for instance in instances:
            instance.mask = _composed(instance.mask)


__all__ = [
    "REDACTED_OBSERVATION",
    "install_observation_mask",
    "mask_observation_blocks",
]
