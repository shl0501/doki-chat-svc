# chat-svc Outbound Internal API

**Audience:** tts-svc / video-svc implementers, chat-svc generation-worker
**Code catalog:** `src/relationship_quest_chat/adapters/outbound/catalog.py` (`adapters/internal` is a one-cycle alias)

Inbound Platform→chat routes stay in `chat-svc-internal-api.md`. This file is the
matching table for **chat-svc calling other services**. The app never sees these
paths. Generation-worker opens the HTTP request and waits for the response.
tts-svc must not webhook chat-svc.

## Trust boundary

```text
chat-generation-worker  →  POST {RQC_TTS_BASE_URL}/v1/synthesize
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
| tts-svc | synthesize | POST | `/v1/synthesize` | `{ "text" }` | `{ "audioUrl" }` | yes |
| vod-svc | render | POST | `/v1/render` | `{ "history", "text" }` | `{ "videoUrl" }` | yes |

## `POST /v1/synthesize`

One finished spoken sentence. chat-svc splits streamed dialogue at
`. ! ? … ~` / newline (fragments under 4 characters merge into the next
sentence) and calls this **once per closed sentence**. emotion and
characterId are not sent.

```json
{ "text": "반가워요. 오늘 이야기 나눌 수 있어서 반가워요." }
```

```json
{ "audioUrl": "https://cdn.example/audio/abc.mp3" }
```

`audioUrl` is an opaque ref chat-svc copies into SSE `audio.audioRef`. It must
be reachable by the client if the app is expected to play it. An internal-only
Docker hostname is not enough for a phone.

Failures (timeout, 4xx/5xx, missing `audioUrl`) stay inside the worker. The
turn still commits; that sentence's `audioRef` is `null` (caption-only
fallback).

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
