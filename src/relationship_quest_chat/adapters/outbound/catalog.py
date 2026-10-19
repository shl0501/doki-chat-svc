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
    optional_request_fields: tuple[str, ...]
    response_fields: tuple[str, ...]
    response_outcomes: tuple[str, ...]
    error_responses: tuple[tuple[int, str, str], ...]
    wired: bool

    def route(self, **params: str) -> str:
        return self.path.format(**{key: quote(value, safe="") for key, value in params.items()})


# voice-svc (8787) — `server/docs/contract/product-api-v1.md`
# `POST /tts/delivery/clients/:client_id/utterances`: pushes one sentence into the
# gateway line attached for that client id. 202 = accepted; audio never comes back here.
# The body may carry `utterance_id` — voice-svc's issued delivery id, the key that
# resolves its delivery ledger (`GET /tts/deliveries/:id`).
TTS_DELIVER_UTTERANCE = OutboundInternalApi(
    service="tts-svc",
    operation="deliver_utterance",
    method="POST",
    path="/api/v1/tts/delivery/clients/{client_id}/utterances",
    # run 에 pin 된 Voice UUID 를 같은 이름 `voice_id` 로 보낸다.
    # trace는 라우팅이 아닌 관측 전용이다.
    request_fields=("text", "voice_id", "trace", "idempotency_key"),
    # emotion_context = {character, user, previous}: voice-svc 감정 분류(jev)의 맥락.
    optional_request_fields=("emotion_context",),
    # Read when the 2xx body is JSON and carries it; an absent or unparseable body is
    # still acceptance and the marker falls back to `tts:<idempotency_key>`.
    response_fields=("utterance_id",),
    response_outcomes=(),
    error_responses=(),
    wired=True,
)

OUTBOUND_INTERNAL_APIS: tuple[OutboundInternalApi, ...] = (
    TTS_DELIVER_UTTERANCE,
)
