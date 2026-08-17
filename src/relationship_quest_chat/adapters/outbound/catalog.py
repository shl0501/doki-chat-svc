"""Catalog of chat-svc outbound internal HTTP calls.

Inbound Platform→chat routes live in `adapters/http/app.py` and
`docs/deployment/chat-svc-internal-api.md`. This module is the matching table
for chat→other services. Clients must take `path` from here, not hardcode it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OutboundInternalApi:
    """One service-to-service operation chat-svc may call."""

    service: str
    operation: str
    method: str
    path: str
    request_fields: tuple[str, ...]
    response_fields: tuple[str, ...]
    wired: bool


TTS_SYNTHESIZE = OutboundInternalApi(
    service="tts-svc",
    operation="synthesize",
    method="POST",
    path="/v1/synthesize",
    request_fields=("clientId", "text", "idempotencyKey", "runId", "turnNo", "seq"),
    response_fields=(),  # any 2xx is acceptance; the body is not part of the contract
    wired=True,
)

VOD_RENDER = OutboundInternalApi(
    service="vod-svc",
    operation="render",
    method="POST",
    path="/v1/render",
    request_fields=("history", "text"),
    response_fields=("videoUrl",),
    wired=True,
)

OUTBOUND_INTERNAL_APIS: tuple[OutboundInternalApi, ...] = (
    TTS_SYNTHESIZE,
    VOD_RENDER,
)
