"""Catalog of chat-svc outbound internal HTTP calls.

Inbound Platform→chat routes live in `adapters/http/app.py` and
`docs/deployment/chat-svc-internal-api.md`. This module is the matching table
for chat→other services. Clients must take `path` from here, not hardcode it.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote


@dataclass(frozen=True, slots=True)
class OutboundInternalApi:
    """One service-to-service operation chat-svc may call.

    `path` may carry `{name}` placeholders; `route()` fills them percent-encoded so
    a caller cannot break out of the path segment with a `/` in the value.
    """

    service: str
    operation: str
    method: str
    path: str
    request_fields: tuple[str, ...]
    response_fields: tuple[str, ...]
    wired: bool

    def route(self, **params: str) -> str:
        return self.path.format(**{key: quote(value, safe="") for key, value in params.items()})


# voice-service (fish-audio-server, 8787) — `server/docs/contract/v1.md`
# `POST /tts/delivery/clients/:client_id/utterances`: pushes one sentence into the
# gateway line attached for that client id. 202 = accepted; audio never comes back here.
TTS_DELIVER_UTTERANCE = OutboundInternalApi(
    service="tts-svc",
    operation="deliver_utterance",
    method="POST",
    path="/api/v1/tts/delivery/clients/{client_id}/utterances",
    # `set`은 run에 pin된 보이스 세트다 — tts-svc는 set 직접 지정만 받는다(계약
    # "성우는 set 직접 지정으로만"). character_id/user_id는 추적용으로만 나른다.
    request_fields=("text", "set", "character_id", "user_id", "idempotency_key"),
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
    TTS_DELIVER_UTTERANCE,
    VOD_RENDER,
)
