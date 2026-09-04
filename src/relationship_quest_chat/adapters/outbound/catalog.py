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
    # 내부 run 컬럼은 아직 `voice_set`이지만 새 voice-svc wire에서는 `voice_id`로 보낸다.
    # trace는 라우팅이 아닌 관측 전용이다.
    request_fields=("text", "voice_id", "trace", "idempotency_key"),
    # Read when the 2xx body is JSON and carries it; an absent or unparseable body is
    # still acceptance and the marker falls back to `tts:<idempotency_key>`.
    response_fields=("utterance_id",),
    wired=True,
)

# api-svc (platform api) — `app/api/routes/internal_chat_stream.py`
# `POST /internal/chat-stream/turns/terminal`: chat-terminal-delivery-worker pushes one
# durable terminal generation event (output_ready / failed) so the platform ledger is
# written from the outbox, never from the SSE relay. 2xx = applied or replayed;
# 409 = the platform rejected the frame permanently (stale attempt / other job).
API_SVC_APPLY_TERMINAL = OutboundInternalApi(
    service="api-svc",
    operation="apply_terminal",
    method="POST",
    path="/internal/chat-stream/turns/terminal",
    request_fields=(
        "userId",
        "clientMessageId",
        "generationJobId",
        "runId",
        "turnNo",
        "generationAttempt",
        "executionMode",
        "eventId",
        "eventType",
        "data",
    ),
    response_fields=(),
    wired=True,
)

OUTBOUND_INTERNAL_APIS: tuple[OutboundInternalApi, ...] = (
    TTS_DELIVER_UTTERANCE,
    API_SVC_APPLY_TERMINAL,
)
