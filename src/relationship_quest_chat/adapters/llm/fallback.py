"""한 역할의 model route를 순서대로 시도하는 author client.

일시적 provider 실패(5xx·429·timeout·연결 실패)일 때만 다음 모델로 넘어간다. 요청 자체가
틀린 4xx, 인증 실패, provider 예산 거절, 응답 검증 실패는 다른 모델에서도 되풀이되거나
모델을 바꿔서 풀 문제가 아니므로 그대로 올린다.

스트리밍은 **첫 delta 전까지만** 넘어간다. 이미 사용자에게 흘려보낸 글자를 다른 모델의
답으로 이어 붙일 수 없기 때문이다.

래퍼는 route의 모든 client가 공통으로 가진 호출 방식만 노출한다. 호출부와 조립 검사는
`isinstance(client, <Protocol>)`·`getattr(client, "complete_structured_stream", None)`로
능력을 판별하므로, 실제로 없는 능력을 래퍼가 가장하면 안 된다.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import aclosing
from dataclasses import replace
from functools import cache
from typing import Any

from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.author import (
    AuthorClient,
    AuthorClientError,
    ProviderUnconfigured,
    TextAuthorDelta,
)

logger = logging.getLogger(__name__)

_FALLBACK_FAILURE_KINDS = frozenset({"server", "rate_limit", "timeout", "transport"})
_CAPABILITIES = (
    "complete_structured",
    "complete_structured_async",
    "complete_structured_stream",
    "complete_text_stream",
    "stream_text",
)

type RouteEntry = tuple[WriterModelConfig, AuthorClient]


def should_fall_back(error: BaseException) -> bool:
    """True only for a transient provider failure another model may not share."""

    if isinstance(error, ProviderUnconfigured) or not isinstance(error, AuthorClientError):
        return False
    return error.retryable is True and error.failure_kind in _FALLBACK_FAILURE_KINDS


class _RoutedAuthorClient:
    def __init__(self, role: str, route: Sequence[RouteEntry]) -> None:
        if not route:
            raise ValueError(f"{role} model route is empty")
        self._role = role
        self._route = tuple(route)

    @property
    def model_config_versions(self) -> tuple[str, ...]:
        return tuple(config.config_version for config, _ in self._route)

    def _advance(self, index: int, error: BaseException) -> bool:
        """Emit the fallback event and return True when the next entry should run."""

        if index + 1 >= len(self._route) or not should_fall_back(error):
            return False
        emit_operational_event(
            logger,
            "provider.fallback",
            attempt=index + 1,
            failureKind=error.failure_kind,
            fromModelConfig=self._route[index][0].config_version,
            toModelConfig=self._route[index + 1][0].config_version,
        )
        return True

    def _complete_structured(self, request):
        for index, (config, client) in enumerate(self._route):
            try:
                return client.complete_structured(
                    replace(request, model_config_version=config.config_version)
                )
            except Exception as error:
                if not self._advance(index, error):
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def _complete_structured_async(self, request):
        for index, (config, client) in enumerate(self._route):
            try:
                return await client.complete_structured_async(
                    replace(request, model_config_version=config.config_version)
                )
            except Exception as error:
                if not self._advance(index, error):
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    def _complete_structured_stream(self, request, on_text_delta: Callable[[str], None]):
        for index, (config, client) in enumerate(self._route):
            relay, emitted = _tracking(on_text_delta)
            try:
                return client.complete_structured_stream(
                    replace(request, model_config_version=config.config_version), relay
                )
            except Exception as error:
                if emitted() or not self._advance(index, error):
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    def _complete_text_stream(self, request, on_text_delta: Callable[[str], None] | None = None):
        for index, (config, client) in enumerate(self._route):
            relay, emitted = _tracking(on_text_delta)
            try:
                return client.complete_text_stream(
                    replace(request, model_config_version=config.config_version),
                    relay if on_text_delta is not None else None,
                )
            except Exception as error:
                if emitted() or not self._advance(index, error):
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    async def _stream_text(self, request) -> AsyncIterator[Any]:
        for index, (config, client) in enumerate(self._route):
            emitted = False
            try:
                async with aclosing(
                    client.stream_text(replace(request, model_config_version=config.config_version))
                ) as stream:
                    async for event in stream:
                        if isinstance(event, TextAuthorDelta):
                            emitted = True
                        yield event
                return
            except Exception as error:
                if emitted or not self._advance(index, error):
                    raise


def _tracking(callback: Callable[[str], None] | None):
    seen = False

    def relay(delta: str) -> None:
        nonlocal seen
        seen = True
        if callback is not None:
            callback(delta)

    return relay, lambda: seen


@cache
def _routed_class(capabilities: tuple[str, ...]) -> type[_RoutedAuthorClient]:
    methods = {name: getattr(_RoutedAuthorClient, f"_{name}") for name in capabilities}
    return type("RoutedAuthorClient", (_RoutedAuthorClient,), methods)


def routed_client(role: str, route: Sequence[RouteEntry]) -> AuthorClient:
    """Wrap a role's ordered clients, exposing only capabilities every entry shares.

    A single-entry route is still wrapped: the request carries the bundle's authored
    revision and the wrapper rewrites it to the config that actually serves the call.
    """

    capabilities = tuple(
        name
        for name in _CAPABILITIES
        if all(callable(getattr(client, name, None)) for _, client in route)
    )
    return _routed_class(capabilities)(role, route)


__all__ = ["routed_client", "should_fall_back"]
