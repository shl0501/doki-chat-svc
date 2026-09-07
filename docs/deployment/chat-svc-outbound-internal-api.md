# chat-svc Outbound Internal API

**Audience:** tts-svc / video-svc implementers, chat-svc API, generation-worker
rollback operators, and turn-result-delivery-worker operators
**Code catalog:** `src/relationship_quest_chat/adapters/outbound/catalog.py`

Inbound Platform→chat routes stay in `chat-svc-internal-api.md`. This file is the
matching table for **chat-svc calling other services**. The app never sees these
paths. In production, chat-api handles ordinary generation inline and opens the
TTS request. The retained chat-generation-worker can open TTS and VOD requests
only when operators deliberately roll back to the legacy worker topology. chat-api
also opens TTS for a **legacy terminal chapter line** — the one written when an
explicit user proposal routes terminal on `POST /messages` (best-effort, in the
synchronous request — `application/voice_dispatch.py`). tts-svc must not webhook
chat-svc.

**`POST /finalize` opens none of these connections.** It is settlement only: it
calls no writer, commits no character line, and therefore has nothing to speak and
nothing to render. It accepts `ttsClientId` for wire compatibility and ignores it.
No outbound request in this document originates from that route.

## Trust boundary

```text
chat-api (inline ordinary turn)  →  POST {RQC_TTS_BASE_URL}/api/v1/tts/delivery/clients/{client_id}/utterances
chat-api (legacy terminal line on POST /messages)  →  POST {RQC_TTS_BASE_URL}/api/v1/tts/delivery/clients/{client_id}/utterances
chat-generation-worker (rollback compatibility only)  →  POST to the same TTS route and {RQC_VOD_BASE_URL}/v1/render
relationship-quest-turn-result-delivery-worker  →  POST {RQC_API_SVC_BASE_URL}/internal/chat-stream/turns/terminal
```

- Same VPC, another container, or another instance are all this contract.
- Do not put these routes on the Platform public API.
- tts-svc auth: `Authorization: Bearer <token>` — the value of
  `RQC_TTS_INTERNAL_TOKEN` (falling back to `RQC_INTERNAL_AUTH_TOKEN`), which must
  equal voice-service's `API_TOKEN`. vod-svc keeps `X-RQC-Internal-Token`.
- `RQC_TTS_BASE_URL` / `RQC_VOD_BASE_URL` unset → in-process local stubs.
  No outbound call.

## Catalog

| Service | Operation | Method | Path | Request | Response | Wired |
|---|---|---|---|---|---|---|
| tts-svc | deliver_utterance | POST | `/api/v1/tts/delivery/clients/{client_id}/utterances` | `{ "text", "voice_id", "trace", "idempotency_key" }` | `202` / any 2xx; body `{ "utterance_id" }` read when present (advisory) | yes |
| vod-svc | render | POST | `/v1/render` | `{ "history", "text" }` | `{ "videoUrl" }` | yes |
| api-svc | apply_terminal | POST | `/internal/chat-stream/turns/terminal` | `{ "userId", "clientMessageId", "generationJobId", "runId", "turnNo", "generationAttempt", "executionMode", "eventId", "eventType", optional "occurredAt", "data" }` | `{ "outcome": "new" \| "replay" \| "obsolete" }`; structured `409` with `detail.code` = `GENERATION_IDENTITY_CONFLICT` | yes |

## `POST /api/v1/tts/delivery/clients/{client_id}/utterances`

**tts-svc is voice-svc** (port 8787). This route is its
`POST /tts/delivery/clients/:client_id/utterances` — the contract of record is
`voice-svc/server/docs/contract/product-api-v1.md`; this section restates only what
chat-svc sends and expects. chat-svc does **not** talk to the streaming gateway:
the gateway owns the channel under the same `client_id`, and voice-service delivers
the generated audio through that channel (`ws-push` or one pull cue).

Text for the app's **voice channel**. The app opens that channel on the streaming
gateway and passes its identifier to chat-svc as `ttsClientId` on `POST /messages`;
chat-svc forwards it as the `{client_id}` **path segment** (percent-encoded) without
interpreting it. `POST /finalize` also accepts the field, but ignores it — that route
dispatches no utterance, so the value never reaches this path.

**How much text per request, and when, is `RQC_TTS_DISPATCH_MODE`** (same value on
`chat-api` and `chat-generation-worker`; default `sentence`):

| mode | when | requests per turn | `text` | `seq` in the key |
|---|---|---|---|---|
| `sentence` (default) | as each sentence closes in the writer stream, before the turn is committed | one per sentence, **in sentence order** — `seq` n is sent only after n-1 was accepted or gave up | one sentence (split at `. ! ? … ~` / newline; fragments under 4 characters merge into the next) | 0, 1, 2, … |
| `utterance` | once, **after the whole line is validated and committed** | one | the whole character script, with validated sentence segments joined by `\n` so voice-service can classify each line | always `0` |

`sentence` buys the earliest first audio at the price of a repair prefix that was
already spoken (see the spec's "수용한 결함"). `utterance` never voices anything the
transcript did not commit and waits for the full generation before the single
request; a worker reclaim after commit resends that one request with the same key.
A legacy terminal line follows the same mode (`turnNo` = `final`). That line is
written only by the explicit-proposal route on `POST /messages`; a settlement-only
`POST /finalize` writes no terminal line and dispatches nothing.

```http
POST {RQC_TTS_BASE_URL}/api/v1/tts/delivery/clients/cl_ab12cd/utterances
Authorization: Bearer <RQC_TTS_INTERNAL_TOKEN>
Content-Type: application/json

{
  "text": "반가워요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
  "trace": {
    "client_id": "cl_ab12cd",
    "character_uid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "user_id": "user_alice",
    "run_id": "run_01",
    "turn_ref": "3",
    "seq": 0
  },
  "idempotency_key": "rqc:run_01:3:0:ab12cd34ef56"
}
```

- **Voice selection is sent as `voice_id`.** The run stores the
  platform-provided UUID in `chapter_runs.voice_id` (named `voice_set` before
  2026-09-08; same value). Voice names and legacy set aliases are not accepted by
  voice-service. The character→voice mapping's authority is the **platform api**
  (the character's voice mapping column), which reads it when opening the chapter
  session (`voiceId`); chat-svc pins the UUID on the run and carries it verbatim.
  The nested `trace`
  carries `client_id`, UUID `character_uid`, `user_id`, `run_id`, `turn_ref`, and
  `seq` for observability only; none selects a voice. chat-svc sends **no**
  `profile_id`; emotion is **not sent** either. voice-service splits `text` on
  newlines and classifies each line's emotion, cue, and profile before accepting
  the request; sending `profile_id` is a `400`. A run with no pinned voice never
  calls out — the adapter fails the
  attempt locally, i.e. caption fallback until the platform maps the character.
- Response: **`202` = accepted** (chat-svc treats any 2xx the same). If the body
  is JSON (`Content-Type: application/json`, at most 64 KiB) and carries a non-empty
  string `"utterance_id"` — voice-service's issued delivery id, e.g. `u_…` or
  `script_…` — `audioRef` is `tts:<utterance_id>`. Otherwise (missing, unparseable,
  truncated or oversized body, older voice-service, a read error after the status
  line) it is `tts:<idempotency_key>`, which voice-service resolves through its
  lookup by idempotency key. **The body never turns an accepted request into a
  failure.** Other fields (`session_id`, `cue_id`, `asset_id`, `lines`, …) are
  ignored. No audio URL comes back; audio reaches the app through the gateway, and
  the file voice-service keeps (S3) is its own concern — it is reachable later via
  voice-service's `GET /api/v1/tts/deliveries/:utterance_id` or
  `GET /api/v1/tts/deliveries?idempotency_key=…`.
- `audioRef` vocabulary, for whoever reads `audio.audioRef` / `output_ready.audioRefs`:

  | value | meaning | how to resolve |
  |---|---|---|
  | `null` | caption-only fallback (no call, or one failed attempt) | nothing to play |
  | `tts:rqc:…` | idempotency-key form (`rqc:{runId}:{turnNo}:{seq}:{hash}`) | voice-service `GET /tts/deliveries?idempotency_key=<value without tts:>` |
  | `tts:<anything else>` | voice-service issued `utterance_id` | voice-service `GET /tts/deliveries/<value without tts:>` |

  Reader rule: strip `tts:`; if what remains starts with `rqc:` it is a key,
  otherwise it is an issued id. Rows written before this change all hold the
  key form.
- `idempotency_key` = `rqc:{runId}:{turnNo|final}:{seq}:{sha256(text)[:12]}`.
  This path is at-least-once (worker crash → reclaim → same sentence resent), so
  the receiving side must dedupe on this key — voice-service echoes it verbatim on
  the gateway `utterance-start` frame. The content hash keeps a repaired sentence at
  the same `seq` from being mistaken for a duplicate. `run_id`, `turn_ref`, and
  `seq` are also copied into `trace`, but deduplication still depends only on the
  top-level key. `turnNo` is an integer for ordinary turns and the
  string `final` for a legacy terminal line written by the explicit-proposal route.
- Failure codes voice-service defines and what chat-svc does with each: `400`
  (bad text / no voice for that character / value out of range), `404` (**no
  gateway attached for that `client_id`** — the app's channel is not open),
  `409` (that line's utterance queue is full, cap 8), `503` (no Fish key). All of
  them, plus timeout and connection failure, are **one failed attempt**: the turn
  still commits and that sentence's SSE `audio.audioRef` is `null` (caption-only
  fallback). On acceptance `audioRef` is the opaque accepted-utterance marker
  (`tts:<utterance_id>`, or `tts:<idempotency_key>` as fallback) — not a URL.
- **Neither caller retries a dispatch: one attempt per sentence.** A voice cue is
  worthless once the caption is already on screen, and the worker's chain is serial,
  so retrying would multiply one hung request by the sentence count and hold back
  every later sentence. voice-service's contract suggests an outbox for `404`/`409`;
  chat-svc deliberately has none. Do not read a resend as a retry — a resend only
  happens after a worker crash and reclaim, and it carries the same
  `idempotency_key`.
- If the request carried no `ttsClientId`, chat-svc makes no call and every
  `audioRef` for that turn is `null`.
- In `utterance` mode the SSE contract keeps its per-sentence shape: every
  sentence's `audio` event and every `output_ready.audioRefs` item carries the
  **same** marker of the one accepted request (`tts:<utterance_id>` or the
  `tts:<idempotency_key>` fallback), or all are `null` when it failed.

**`client_id` is a bearer-like capability.** chat-svc forwards it verbatim from the
app's `ttsClientId` and holds no user→channel mapping, so it cannot check that the
caller owns the channel it names. Anyone who learns another user's channel id and
holds a valid chat session can make character speech play into that user's session.
Binding a channel to the authenticated user is **voice-service / streaming-gateway's**
responsibility — they issue the id and know the connection behind it. Until that
check exists, treat the id as a secret: do not log it, do not put it in traces or
error bodies, and do not expose it to any user but its owner.

## `POST /v1/render`

One call **after the full character line is committed**, not per sentence.
`history` is this chapter run's dialogue so far (opening + prior turns + this
user utterance). `text` is this turn's **whole** character line. vod-svc owns
lightweight analysis and clip/video choice.

```json
{
  "history": [
    { "role": "character", "text": "안녕하세요, 반가워요." },
    { "role": "user", "text": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요." }
  ],
  "text": "반가워요. 오늘 이야기 나눌 수 있어서 저도 좋아요."
}
```

```json
{ "videoUrl": "https://cdn.example/video/abc.mp4" }
```

`videoUrl` becomes SSE `video.videoRef`. If the call fails, `videoRef` is
`null` and `presetRef` is the static fallback.

## `POST /internal/chat-stream/turns/terminal`

Called by **`relationship-quest-turn-result-delivery-worker`** only (Compose service
`chat-turn-result-delivery-worker`). Every terminal generation event
(`output_ready` / `failed`) that inline chat-api writes to `generation_events` in
production is also enqueued in the same transaction into
`terminal_delivery_jobs`. The worker claims those rows with a lease, POSTs them
to Platform API, and marks them `DONE` on any 2xx. Platform API therefore learns
the terminal outcome from a durable outbox, not from whether an SSE relay
happened to be attached at the moment the turn finished.

If operators activate the retained generation-worker as rollback compatibility,
its terminal writes use the same transaction and durable outbox contract.

Header: `X-RQC-Internal-Token: <RQC_API_SVC_INTERNAL_TOKEN>`.

```json
{
  "userId": "42",
  "clientMessageId": "c0ffee",
  "generationJobId": 1234,
  "runId": 77,
  "turnNo": 3,
  "generationAttempt": 1,
  "executionMode": "inline",
  "eventId": 9001,
  "eventType": "output_ready",
  "occurredAt": "2026-09-04T12:00:00+00:00",
  "data": { "...": "the durable SSE event payload, unchanged" }
}
```

The optional `occurredAt` field exists for rolling compatibility. When present it is the original
terminal event time as an ISO-8601 timestamp; when absent api-svc uses its receipt
time.

Delivery is at-least-once, so the endpoint must be idempotent on
`(userId, clientMessageId, eventId)`. Retry policy on the worker side:

| Response | Worker behaviour |
|---|---|
| `2xx {"outcome":"new"}` | job `DONE`; api-svc created the projection |
| `2xx {"outcome":"replay"}` | job `DONE`; the idempotent projection already existed |
| `2xx {"outcome":"obsolete"}` | job `DONE`; a newer generation attempt already owns the projection |
| `429`, any `5xx`, timeout, connection or other transient network error | retry with exponential jitter and no attempt limit; the final delay is capped at 60 seconds |
| `404` classified as `UNKNOWN_TURN` | retry during the event's 5-minute grace; after the grace expires mark `DEAD` |
| structured `409` with `detail.code` = `GENERATION_IDENTITY_CONFLICT` | permanent conflict; mark `DEAD` immediately |
| authentication, payload, or other contract error | permanent failure; mark `DEAD` immediately |

`FAILED` is a rolling-deployment compatibility state that new workers may reclaim;
new retry decisions write `PENDING`, and permanent decisions write `DEAD`.

Expired leases are reclaimed by any worker replica (`terminal_delivery.lease_recovered`).

## Environment

| Name | Required | Meaning |
|---|---|---|
| `RQC_TTS_BASE_URL` | no | voice-service origin **without** `/api/v1`, e.g. `http://voice-service:8787` |
| `RQC_TTS_INTERNAL_TOKEN` | no | voice-service `API_TOKEN`, sent as `Authorization: Bearer`. Falls back to `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_TTS_TIMEOUT_SECONDS` | no | Per-request timeout. Default `10` |
| `RQC_TTS_DISPATCH_MODE` | no | `sentence` (default: one request per closed sentence, streamed) or `utterance` (one request with the whole line after commit). Same value on api and worker |
| `RQC_VOD_BASE_URL` | no | vod-svc origin |
| `RQC_VOD_INTERNAL_TOKEN` | no | Falls back to `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_VOD_TIMEOUT_SECONDS` | no | Per-turn timeout. Default `30` |
| `RQC_API_SVC_BASE_URL` | production: yes | Platform API origin, e.g. `http://api:8000`. turn-result-delivery-worker only |
| `RQC_API_SVC_INTERNAL_TOKEN` | no | Sent as `X-RQC-Internal-Token`. Falls back to `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_API_SVC_TIMEOUT_SECONDS` | no | Per-request timeout. Default `10` |
| `RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT` | no | Concurrent user lanes per process. Default `4` |
| `RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS` | no | Final retry delay cap after jitter. Default `60` |

Production sets `RQC_TTS_*` on `chat-api`, which owns inline generation.
`RQC_VOD_*` is used only by the retained `chat-generation-worker` when operators
activate the rollback-compatibility topology. `compose.yaml` keeps both groups
available to that service. `RQC_API_SVC_*` is turn-result-delivery-worker only.
