# chat-svc Outbound Internal API

**Audience:** tts-svc / video-svc implementers, chat-svc generation-worker and API
**Code catalog:** `src/relationship_quest_chat/adapters/outbound/catalog.py`

Inbound Platform→chat routes stay in `chat-svc-internal-api.md`. This file is the
matching table for **chat-svc calling other services**. The app never sees these
paths. Two chat-svc processes open these requests and wait for the response:
chat-generation-worker for ordinary turns, and chat-api for the final chapter
line committed by `POST /finalize` (best-effort, in the synchronous request —
`application/voice_dispatch.py`). tts-svc must not webhook chat-svc.

## Trust boundary

```text
chat-generation-worker  →  POST {RQC_TTS_BASE_URL}/v1/synthesize
chat-api (POST /finalize)  →  POST {RQC_TTS_BASE_URL}/v1/synthesize
chat-generation-worker  →  POST {RQC_VOD_BASE_URL}/v1/render
```

- Same VPC, another container, or another instance are all this contract.
- Do not put these routes on the Platform public API.
- Optional header: `X-RQC-Internal-Token` from `RQC_TTS_INTERNAL_TOKEN`, falling
  back to `RQC_INTERNAL_AUTH_TOKEN`.
- `RQC_TTS_BASE_URL` / `RQC_VOD_BASE_URL` unset → in-process local stubs.
  No outbound call.

## Catalog

| Service | Operation | Method | Path | Request | Response | Wired |
|---|---|---|---|---|---|---|
| tts-svc | synthesize | POST | `/v1/synthesize` | `{ "clientId", "text", "idempotencyKey", "runId", "turnNo", "seq" }` | any 2xx (body ignored) | yes |
| vod-svc | render | POST | `/v1/render` | `{ "history", "text" }` | `{ "videoUrl" }` | yes |

## `POST /v1/synthesize`

One finished spoken sentence for the app's **voice channel**. The app opens that
channel on the streaming gateway and passes its identifier to chat-svc as
`ttsClientId` on `POST /messages` / `POST /finalize`; chat-svc forwards it as
`clientId` without interpreting it. chat-svc splits streamed dialogue at
`. ! ? … ~` / newline (fragments under 4 characters merge into the next
sentence) and calls this **once per closed sentence, in sentence order** —
sentence `seq` n is sent only after n-1 was accepted or gave up. emotion and
characterId are not sent.

```json
{
  "clientId": "cl_ab12cd",
  "text": "반가워요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "idempotencyKey": "rqc:run_01:3:0:ab12cd34ef56",
  "runId": "run_01",
  "turnNo": 3,
  "seq": 0
}
```

- Response: **any 2xx = accepted.** chat-svc drains and ignores the body. No
  audio URL comes back; audio reaches the app through the gateway, and the file
  tts-svc keeps (S3) is tts-svc's own concern.
- `idempotencyKey` = `rqc:{runId}:{turnNo|final}:{seq}:{sha256(text)[:12]}`.
  This path is at-least-once (worker crash → reclaim → same sentence resent), so
  tts-svc / the gateway must dedupe on this key — forward it as the gateway cue's
  `idempotency_key`. The content hash keeps a repaired sentence at the same `seq`
  from being mistaken for a duplicate.
- `runId` / `turnNo` / `seq` are correlation only (logs, S3 key naming). `turnNo`
  is an integer for ordinary turns and the string `"final"` for the chapter's
  last line.
- Failures (timeout, non-2xx) stay inside the caller. The turn still commits;
  that sentence's SSE `audio.audioRef` is `null` (caption-only fallback). On
  acceptance `audioRef` is the opaque `tts:<idempotencyKey>` marker — not a URL.
- **Neither caller retries a dispatch: one attempt per sentence.** A voice cue is
  worthless once the caption is already on screen, and the worker's chain is serial,
  so retrying would multiply one hung request by the sentence count and hold back
  every later sentence. Failure goes straight to `null` and the next sentence is
  sent. Do not read a resend as a retry — a resend only happens after a worker crash
  and reclaim, and it carries the same `idempotencyKey`.
- If the request carried no `ttsClientId`, chat-svc makes no call and every
  `audioRef` for that turn is `null`.

**`clientId` is a bearer-like capability.** chat-svc forwards it verbatim from the
app's `ttsClientId` and holds no user→channel mapping, so it cannot check that the
caller owns the channel it names. Anyone who learns another user's channel id and
holds a valid chat session can make character speech play into that user's session.
Binding a channel to the authenticated user is **tts-svc / streaming-gateway's**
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

## Environment

| Name | Required | Meaning |
|---|---|---|
| `RQC_TTS_BASE_URL` | no | tts-svc origin, e.g. `http://tts-svc:8080` or `https://tts.internal` |
| `RQC_TTS_INTERNAL_TOKEN` | no | Service token. Falls back to `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_TTS_TIMEOUT_SECONDS` | no | Per-sentence timeout. Default `10` |
| `RQC_VOD_BASE_URL` | no | vod-svc origin |
| `RQC_VOD_INTERNAL_TOKEN` | no | Falls back to `RQC_INTERNAL_AUTH_TOKEN` |
| `RQC_VOD_TIMEOUT_SECONDS` | no | Per-turn timeout. Default `30` |

The three `RQC_TTS_*` values must be set on **both** `chat-api` and
`chat-generation-worker` — `compose.yaml` keeps them in the shared
`x-runtime-environment` anchor for that reason. `RQC_VOD_*` is
generation-worker only.
