# chat-svc Internal API Specification

**Version:** `v1`
**Audience:** Platform API, internal proxy, operations tooling
**Service boundary:** `chat-svc` only. This is not a browser/public API contract.
Outbound chat→tts/video calls are catalogued in `chat-svc-outbound-internal-api.md`.

## 1. Base URL and trust boundary

Platform API completes OAuth and browser-session validation, strips incoming identity-related headers, then calls
chat-svc over its private network. The production service does not accept browser OAuth tokens.

```text
https://chat-svc.internal
```

For a valid caller-supplied or server-generated request ID, normal responses include `X-Request-Id`; callers
should log it for correlation. This is not a universal-header guarantee: an overlong `X-Request-Id` is rejected
before request state is set, and an unhandled outer failure can also prevent the header. Never log raw user text,
internal tokens, provider keys, database URLs, or OAuth credentials.

### Required headers for `/v1/*`

| Header | Required | Contract |
|---|---:|---|
| `X-User-Id` | yes | Platform이 앱 token/JWT를 검증한 뒤 전달하는 member ID; 토큰 자체가 아니며 trim 후 1–128자. |
| `X-RQC-Internal-Token` | yes | Shared service credential; never sent to browsers. |
| `X-Request-Id` | no | Correlation ID, maximum 128 characters. chat-svc creates one if absent. |
| `Last-Event-ID` | event replay only | Optional non-negative durable SSE cursor for `GET /v1/runs/{runId}/events`. |
| `Idempotency-Key` | chapter-session only | Mandatory non-blank retry key; reuse the same key for the same logical retry. |

`/live`, `/ready`, and `/health` are unauthenticated internal probes. They must remain reachable only through
the container/orchestrator network.

### Recommended call order

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/runs/{runId}
POST /v1/runs/{runId}/opening:stream → 200 SSE (turnNo 0)
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → sentence/audio/video → output_ready|failed
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result
POST /v1/runs/{runId}/end         → synchronous Run DTO (free chat only)
```

Chapter select (the three chapter cards) displays `GET /v1/characters/{characterUid}` `chapters[].goal`.
The full list `GET /v1/characters` is not the chapter-select contract. Journey is lock/progress only.
After a session is open, `GET /v1/runs/{runId}` (and the session response) expose the same copy as
`chapter.goalSummary`. The two fields are the same wording under different names. There is no
`GET /goals` path.

Every `characterUid` and `chapterUid` in a path, query, or request body must be a canonical
lowercase-hyphenated UUID string. Uppercase, unhyphenated, braced, non-string, slug, and fallback
spellings return HTTP `422` before application dispatch.

## 2. Common representations

### Error envelope

For REST/SSE HTTP responses, distinguish these error categories:

1. Normal route-handler errors use the `{"detail":{"error":...}}` JSON body and the `X-Request-Id` response
   header when the request ID was validly supplied or generated; the body has no top-level `requestId` field.
2. Early middleware rejections after request ID resolution (authentication or invalid auth mode) use
   `{"detail":{"error":...},"requestId":"..."}` and the same ID in the `X-Request-Id` response header.
3. An overlong `X-Request-Id` rejected before request state is set has only the detail error body; it has neither a
   body `requestId` nor an `X-Request-Id` response header.
4. FastAPI request-validation errors normally use HTTP `422` with `{"detail":[...]}` and the `X-Request-Id`
   response header; they do not use the normal error envelope.

Do not emit SSE `error` events after the stream starts. On disconnect, reconcile with `GET /v1/runs/{runId}`
and retry the same `clientMessageId`. Do not infer a universal response header from these categories.

```json
{
  "detail": {
    "error": {
      "code": "RUN_NOT_FOUND",
      "message": "session not found",
      "retryable": false,
      "runId": "run_...",
      "turnUnchanged": true,
      "stage": "DIALOGUE"
    }
  }
}
```

Only `code`, `message`, and `retryable` are generally present. `runId`, `turnUnchanged`, and `stage` are
operation-specific additions. Unknown fields must be ignored by callers.

### Run DTO

`CreateRunResponse` and `GET /v1/runs/{runId}` return the complete current run snapshot.

```json
{
  "runId": "run_01",
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
  "chapter": {
    "status": "ACTIVE",
    "title": "카페 첫 만남",
    "goalSummary": "사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    "entryStage": "STRANGER",
    "turnLimit": 10
  },
  "turn": { "used": 0, "remaining": 10, "maximum": 10 },
  "relationship": {
    "stage": "STRANGER",
    "axes": { "familiarity": 10, "trust": 10, "comfort": 10, "attraction": 5 },
    "deltas": { "familiarity": 0, "trust": 0, "comfort": 0, "attraction": 0 },
    "blockers": []
  },
  "messages": [{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }],
  "evaluation": {
    "phase": "IN_PROGRESS",
    "outcome": null,
    "completionAction": null,
    "summary": null
  },
  "settlement": null,
  "unlockedChapterUid": null
}
```

`chapter.status` is `ACTIVE | RESOLVING | COMPLETED | ABANDONED`. `evaluation.outcome` is
`PASS | HOLD | FAIL | null`. `messages` is always the canonical full transcript, not a delta.
When a job exists, `generation` is `{ "generationJobId": "gen_...", "status": "GENERATING | READY | FAILED" }`.

`RQC_GENERATED_SESSION_OPENING_ENABLED` is a default-OFF rollout flag. With **flag OFF**, a newly
created run keeps the compatibility transcript
`{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }`. With **flag ON** and
v9 content, create returns `"messages": []`; the client then calls
`POST /v1/runs/{runId}/opening:stream`. ON refuses session creation before insert if the pinned
prompt frame has no authored opening block.

`turnNo: 0` is outside the ordinary turn budget and assessment pipeline, so `turn.used` remains 0.
After an opening is pinned, resume and replay return the same line. Catalog `GET /v1/characters`
does not include it. OFF is also an executor kill switch: inline and worker never call the provider
for an opening, and an older empty run converges to the fixed line with `source=pinned`. Keep the
production flag OFF until the iOS client rollout is ready.

### Turn result DTO

`POST /finalize` returns a full canonical transcript plus the current state. The compatibility
`POST /messages` never returns dialogue; it returns asynchronous generation acceptance only. The new
`POST /messages:stream` returns the live SSE contract below. Dialogue arrives on `GET /v1/runs/{runId}/events`
and on `GET /v1/runs/{runId}` `messages`.

```json
{
  "runId": "run_01",
  "characterDialogue": "저도 반가워요.",
  "userFinalMessage": "혹시 다음에 같이 보러 가실래요?",
  "turn": { "used": 1, "remaining": 9, "maximum": 10 },
  "relationship": { "stage": "STRANGER", "axes": {}, "deltas": {}, "blockers": [] },
  "chapter": { "status": "ACTIVE" },
  "messages": [],
  "evaluation": { "phase": "IN_PROGRESS", "outcome": null, "completionAction": null, "summary": null },
  "settlement": null,
  "unlockedChapterUid": null,
  "reaction": { "polarity": "POSITIVE", "label": "...", "reasonCodes": [] }
}
```

`characterDialogue` and `userFinalMessage` are the legacy terminal pair: they appear only when the stored run
actually has one, which today means a run completed through the older proposal path. A settlement-only
`POST /finalize` completion omits both. `reaction` is present when an assessment is available.

## 3. Health endpoints

| Method | Path | Success | Meaning |
|---|---|---|---|
| `GET` | `/live` | `200 {"status":"ok"}` | Process is running; no DB/provider access. |
| `GET` | `/health` | `200` | Deprecated compatibility alias of `/live`. |
| `GET` | `/ready` | `200 {"status":"ok"}` | DB 연결, Alembic `0001_initial_schema` baseline/head `0002_free_chat`, 그리고 현재 release의 비어 있지 않은 `release_characters`·`release_chapters` membership. Git `data/`를 읽거나 provider를 호출하지 않는다. |

`/ready` returns `503 NOT_READY` with `retryable: true` when any readiness dependency is unavailable.
Model credential과 provider 연결 설정은 assessment/generation/presentation **worker dependency
checks**가 소유한다. 그것들은 API `/ready` 조건이 아니다.

## 4. Catalog and journey endpoints

### `GET /v1/characters/{characterUid}`

Returns one published character pack. This is the chapter-select contract. It is not user-state-specific
but still requires the internal service headers. A broken pack on another character does not fail this
request.

```json
{
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "characterSlug": "lee-seoyeon",
  "name": "이서연",
  "tagline": "...",
  "chapters": [
    {
      "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
      "chapterSlug": "lee-seoyeon-first-meeting-cafe",
      "chapterRevision": "lee-seoyeon-first-meeting-cafe-v3",
      "number": 1,
      "title": "친해지기",
      "goal": "...",
      "turnLimit": 10,
      "entryStage": "STRANGER",
      "mode": "CHAPTER",
      "backgrounds": []
    },
    {
      "chapterUid": "00000000-0000-4000-8000-000000000004",
      "chapterSlug": "lee-seoyeon-video-call",
      "chapterRevision": "lee-seoyeon-video-call-v1",
      "number": 4,
      "title": "영상통화",
      "goal": "...",
      "turnLimit": null,
      "entryStage": "DATING",
      "mode": "FREE_CHAT",
      "backgrounds": ["CLUB", "HOTEL_LOUNGE"]
    }
  ]
}
```

`mode` is `CHAPTER | FREE_CHAT` display metadata and `backgrounds` lists the scene backgrounds a
free chat may pin (empty for a gated chapter). Neither field selects behavior: the one field that
decides whether a chapter settles is `turnLimit`. A gated chapter carries a turn budget and ends
through `/finalize`; a free chat has `"turnLimit": null` — no budget, no gate table, nothing to
settle — and ends through `/end`. A client that branches on `mode` instead of the absent
`turnLimit` will be wrong the moment a chapter is authored with a different label.

Chapter select uses this pack's `chapters[].goal`. It is the same copy as the run DTO's
`chapter.goalSummary`, under a different field name. Journey does not own the goal text.
The catalog does not include the opening. `chapterUid` is a server-owned UUID, not a
fixed three-value union. `characterSlug` and `chapterSlug` are nullable display
metadata; omission, duplication, and change have no behavioral effect.

[확인] 박세라 영상통화 챕터의 `chapterUid`(`a7c0f1e2-…`)는 api-svc 원장이 아직 발급하지 않은
**placeholder**다. 진짜 UID가 나오면 `data/quests/park-sera-quest-v15.json`과
`src/relationship_quest_chat/content_cli/placeholders.py`에서 함께 교체한다. 그때까지
`relationship-quest-content publish`는 이 UID가 든 release를 **기본 거절**하며, 발행하려면
`--allow-placeholder-uids`를 명시해야 한다.

Failures: `404 CHARACTER_NOT_FOUND`, `500 CATALOG_UNRESOLVABLE` when this pack cannot be resolved.

### `GET /v1/characters`

Returns the published character/chapters catalog. It remains available but is not the chapter-select
contract (not recommended). A single broken pack can make the whole list `CATALOG_UNRESOLVABLE`.
It is not user-state-specific but still requires the internal service headers.

```json
[
  {
    "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "name": "이서연",
    "tagline": "...",
    "chapters": [
      {
        "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
        "number": 1,
        "title": "카페 첫 만남",
        "goal": "...",
        "turnLimit": 10,
        "entryStage": "STRANGER"
      }
    ]
  }
]
```

The catalog does not include the opening.

Failures: `500 CATALOG_UNRESOLVABLE` when the active published catalog cannot be resolved.

### `GET /v1/me/characters/{characterUid}/journey`

Returns the caller's journey for one character.

```json
{
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "playthroughId": "playthrough_01",
  "journeyStatus": "IN_PROGRESS",
  "chapters": [
    {
      "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
      "status": "IN_PROGRESS",
      "activeRunId": "run_01",
      "latestOutcome": null,
      "lastActivityAt": "2026-08-14T00:00:00Z"
    }
  ],
  "capabilities": { "freeChat": { "unlocked": false, "unlockedAt": null } }
}
```

Chapter card status is `LOCKED | AVAILABLE | IN_PROGRESS | PASSED | FAILED`; `latestOutcome` distinguishes
`HOLD` from `FAIL`. Failures: `404 CHARACTER_NOT_FOUND`.

### `GET /v1/me/playthroughs?limit=20&cursor={cursor}`

Returns the caller's paginated playthrough history. `limit` defaults to `20`; callers must treat the cursor as
opaque. Invalid input returns `400 BAD_CURSOR`.

### `GET /v1/me/playthroughs/{playthroughId}/runs`

Returns runs belonging to one caller-owned playthrough. A missing or non-owned playthrough returns
`404 PLAYTHROUGH_NOT_FOUND`.

### `GET /v1/carryover-options?characterUid={uuid}&chapterUid={uuid}`

Returns eligible prior successful runs for an explicit carryover choice.

```json
{
  "chapterUid": "4b0be885-922a-406c-9f66-31a048155c93",
  "options": [
    {
      "runId": "run_01",
      "questSessionId": "playthrough_01",
      "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
      "resultingStage": "ACQUAINTANCE",
      "turnCount": 6,
      "eligible": true
    }
  ],
  "ineligible": [{ "runId": "run_old", "reason": "..." }]
}
```

Failures: `404 CHARACTER_NOT_FOUND`, `400 CHAPTER_NOT_IN_CHARACTER`.

## 5. Session and run endpoints

### `POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session`

Create or resume the caller's open chapter run. This is the recommended entry point.

Required header: `Idempotency-Key`.

```json
{
  "meetingContext": "CHANCE_ENCOUNTER",
  "carryoverFromRunId": "run_previous",
  "background": "CLUB"
}
```

All body fields are optional. `meetingContext` and `carryoverFromRunId` are capped at 128
characters, `background` at 64, and `openingLine` at 300. `background` is free-chat only — it
pins one of the catalog's `chapters[].backgrounds` values for this call, and omitting it uses the
chapter's default background. Supplying it for a gated chapter, or naming a background this
chapter did not author, is refused with `400`. `meetingContext` is
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION` and is meaningful only for chapter 1 (`FIRST_MEETING_CAFE`).
`BLIND_DATE` is rejected with `400`. Other chapters ignore the field. The response is the Run DTO.
With flag OFF it includes the fixed pinned `turnNo: 0` opening; with flag ON and v9 content it has
`"messages": []` until the opening stream commits the generated line. Resume returns an existing
pin unchanged.
Repeating the same logical request with the same key returns the same session result; callers must reuse the
key after a timeout.

Failures: `400 IDEMPOTENCY_KEY_REQUIRED | CHAPTER_NOT_IN_CHARACTER`, `404 CHARACTER_NOT_FOUND`,
`409 CHAPTER_NOT_AVAILABLE`, `503 SESSION_CREATE_FAILED`.

### `POST /v1/runs`

Legacy/direct run creation endpoint. Platform integrations should prefer the session endpoint above because it
preserves canonical active-playthrough semantics.

```json
{
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
  "meetingContext": "CHANCE_ENCOUNTER",
  "carryoverFromRunId": "run_previous"
}
```

Both identity fields accept canonical lowercase-hyphenated UUID strings only; arbitrary IDs, slugs,
and alternate UUID spellings are rejected with `422`. Context and carryover are optional. `meetingContext` follows the same
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION` rule as the session endpoint (`BLIND_DATE` → `400`; chapter 1 only).
Returns the Run DTO. Failures: `400 CHAPTER_NOT_IN_CHARACTER`, `404 CHARACTER_NOT_FOUND`,
`503 PROVIDER_UNCONFIGURED`.

### `GET /v1/runs/{runId}`

Returns the canonical Run DTO for its owner. Missing and non-owned runs both return `404 RUN_NOT_FOUND`; callers
must not infer whether another user's run exists.

## 6. Dialogue and settlement

### `POST /v1/runs/{runId}/opening:stream`

Generate or replay the character's session opening without fabricating a user message. The strict
body contains only a required `clientMessageId` and optional `ttsClientId`; `userMessage` is
rejected with `422`.

```http
POST /v1/runs/{runId}/opening:stream
Accept: text/event-stream
Content-Type: application/json

{
  "clientMessageId": "opening-retry-key-01",
  "ttsClientId": null
}
```

The response is `200 text/event-stream` and uses the same attempt-aware event shapes as the normal
stream, with `turnNo: 0`. A successful terminal frame additionally identifies how the canonical
line was obtained:

```text
id: 12
event: output_ready
data: {"generationJobId":"gen_open_01","runId":"run_01","turnNo":0,"attempt":1,"segments":[{"segmentId":"s1","text":"오늘 여기서 만나게 되어 반가워요."}],"source":"generated"}
```

`source` is exactly `generated | fallback | pinned`. Generated text that passes output safety uses
`generated`; deterministic safety/provider fallback uses `fallback`; an existing line or the OFF
kill switch uses `pinned`. Old fixed-opening runs replay without a provider call. A pinned run's
first opening request may enqueue presentation when it supplies `ttsClientId`; later retries or a
different key replay the one turn-zero singleton and do not create a second TTS presentation.

Turn 0 never consumes the ordinary turn budget and never creates an assessment job. If no opening
request has started, an ordinary message is allowed during this rollout. Once its first ordinary
turn commits, the opening window is permanently closed and a late opening request returns
`409 OPENING_WINDOW_CLOSED`; the server never inserts it before existing dialogue. An active
opening generation still blocks another generation with `GENERATION_IN_PROGRESS`.

`RQC_GENERATED_SESSION_OPENING_ENABLED=false` prevents provider calls in both inline and worker
execution and pins the compatibility line even for an empty run created while the flag was ON.
Do not enable the production flag before the iOS client supports this endpoint.

### `POST /v1/runs/{runId}/messages`

Submit one ordinary user chat turn. Proposal/finalization-like prose remains ordinary chat: only `/finalize`
can close a chapter.

```json
{
  "userMessage": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "clientMessageId": "message-retry-key-01",
  "ttsClientId": "cl_ab12cd"
}
```

`userMessage` is required and 1–4,000 characters. `clientMessageId` is required, 1–128 characters after trim;
reuse it for every retry of the same turn. Missing, null, or blank values are HTTP `422` with FastAPI
`{"detail":[...]}`; no generation job is created. The response is always `202 Accepted`; it never waits for
LLM, TTS, or media output and never returns dialogue.

`ttsClientId` is optional: the app's voice-channel id on the streaming gateway, 1–128 characters after trim.
chat-svc does not interpret it; the generation worker forwards it to tts-svc (voice-service) as the
`{client_id}` path segment of its utterance-delivery route and speaks each committed sentence on that
channel in order. A blank string is `422` (same rule as `clientMessageId`); omit the
field or send `null` for a caption-only turn (every `audioRef` is then `null`). A retry of the same
`clientMessageId` keeps the first accepted `ttsClientId` and ignores a different value.

```json
{ "runId": "run_01", "generationJobId": "gen_01", "status": "GENERATING" }
```

`status` is the job's public generation status: `GENERATING | READY | FAILED`. A first accept is `GENERATING`.
An idempotent replay of the same `clientMessageId` returns that job's current public status (`READY` or
`FAILED` after the job finishes). The same `clientMessageId` returns the same job. A different message, or
`/finalize`, while a job is active returns `409 GENERATION_IN_PROGRESS`; wait for or replay the job's events
before sending another turn. Generation-worker runs up to `RQC_GENERATION_MAX_IN_FLIGHT` (K, default 8) jobs
per process concurrently. Platform does not change its proxy or client contract for this capacity.

Failures: `404 RUN_NOT_FOUND`, `409 CHAPTER_NOT_ACTIVE | GENERATION_IN_PROGRESS`,
`503 FINAL_BARRIER_TIMEOUT`, `400 RUNTIME_ERROR`.

### `POST /v1/runs/{runId}/messages:stream`

Submit one ordinary user chat turn and receive a fetch-compatible `200 text/event-stream` response. The request
body, required headers, validation, safety behavior, `clientMessageId` idempotency, and optional `ttsClientId`
rules are the same as `POST /v1/runs/{runId}/messages`.

Platform proxy와 web/mobile client의 상태 모델, event reducer, disconnect recovery, fallback, QA 인수
조건은 [Draft streaming client Q&A](chat-svc-draft-streaming-client-qa.md)를 정본으로 사용한다.

```http
POST /v1/runs/{runId}/messages:stream
Accept: text/event-stream
Content-Type: application/json

{
  "userMessage": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "clientMessageId": "message-retry-key-01",
  "ttsClientId": null
}
```

The success status is `200`, and the media type is `text/event-stream`. The server registers the local
subscriber before accepting the job so a fast generation worker cannot make the first draft disappear. The
stream sends the stored `accepted` event first, then only live draft events for the returned `generationJobId`,
then durable generation events for that job.

한 stream에는 terminal event가 정확히 하나만 있다. 아래 wire 예시는 공통 live prefix 뒤의 서로 배타적인
alternative terminal branch를 각각 보여 준 것이며, 하나의 stream에서 두 terminal event를 연달아 보내는
순서가 아니다.

#### Common live prefix

```text
id: 41
event: accepted
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"status":"GENERATING"}

event: draft_delta
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"draftId":"draft_01","seq":0,"text":"안녕"}

event: draft_reset
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"discardedDraftId":"draft_01","reasonCode":"STREAM_GAP"}
```

#### Success terminal branch: `output_ready`

```text
id: 42
event: output_ready
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"turnOutputId":"gen_01","segments":[{"segmentId":"s1","text":"반가워요."}],"audioRefs":[null],"presetRef":"preset/cafe","videoRef":null,"correlationId":"message-retry-key-01"}
```

#### Failed terminal branch: `failed`

```text
id: 43
event: failed
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"errorCode":"TEXT_GENERATION_FAILED","retryable":false,"message":"Character response generation failed. Please try again."}
```

`draft_delta`와 `draft_reset`은 ephemeral event라서 SSE `id`가 없다. `draft_delta`의 `draftId`는
generation attempt 식별자이고 `seq`는 그 draft 안에서 `0`부터 증가한다. client는 HTTP network read가
아닌 빈 줄로 끝나는 SSE frame 단위로 파싱하며, 같은 `draftId`의 text만 기대한 seq에 맞춰 append한다.
새 draft의 첫 seq가 0이 아니거나 중간 seq가 빠지면 draft를 버리고 final을 기다린다. `draft_reset`과
`STREAM_GAP` 뒤에도 durable polling은 계속된다.

`output_ready`는 항상 최종 정답이며 `segments.map(segment => segment.text).join(" ")` 결과로 현재
draft를 무조건 교체한다. draft-aware client는 같은 text를 `sentence`에서 중복 append하지 않는다.
`failed`가 오면 draft를 폐기하고 stable failure code, retryability, user-safe message를 표시한다.
다음 `failed` frame은 durable terminal event이므로 숫자형 SSE `id`를 가지며, 이 payload의
`errorCode`, `retryable`, `message`와 `generationJobId`, `runId`, `turnNo`를 그대로 사용한다. Failed
뒤에 draft를 다시 표시하거나 저장하지 않는다.

이 route가 listener를 사용할 수 없으면 job을 만들기 전에 HTTP `503`과 다음 envelope를 반환한다.

```json
{
  "detail": {
    "error": {
      "code": "DRAFT_STREAM_UNAVAILABLE",
      "message": "draft stream is unavailable",
      "retryable": true,
      "turnUnchanged": true
    }
  }
}
```

client disconnect는 generation cancellation이 아니다. POST stream이 끊기면 draft는 replay하지 않고
`GET /v1/runs/{runId}/events`에 마지막 숫자형 durable `id`를 `Last-Event-ID`로 보내 durable
`sentence`, `audio`, `video`, `output_ready`, `failed`를 복구한다. durable `id`를 아직 받지 못했으면
header를 생략한다. 이미 terminal event를 받았다면 resubscribe하지 않고 Run DTO와 같은 `clientMessageId`로
reconcile한다.

### `POST /v1/runs/{runId}/finalize`

Executes the one-click terminal action. chat-svc waits for required assessment state and returns the
deterministic settlement. It is settlement only: no terminal user message and no final character dialogue are
generated, so no provider is called on this path and `messages` holds only the ordinary turns the run played.
api-server owns this call; the app reaches it through api-server rather than calling chat-svc directly.

```json
{ "clientActionId": "finalize-retry-key-01", "ttsClientId": "cl_ab12cd" }
```

`clientActionId` is required and 1–128 characters; it is the retry/idempotency key. `/finalize` is synchronous
and returns the Turn result DTO with `evaluation.outcome` and terminal `settlement`; `characterDialogue` and
`userFinalMessage` are absent for a settlement-only completion. Idempotency is a property of state, not of a
stored action key: once the run is `COMPLETED`, any `clientActionId` — the same one or a new one — replays the
stored settlement. A run completed earlier through the legacy proposal path replays the terminal line it
actually stored.

Long Platform timeouts apply to `POST /finalize`, `POST /messages:stream`, and `GET /events`, not to the
compatibility `POST /messages` (that call returns 202 quickly). The two budgets are different in kind.
`POST /messages:stream` and `GET /events` must cover provider work plus TTS/VOD presentation completion.
`POST /finalize` must cover **only** the assessment barrier — the wait for outstanding assessment jobs to
reach the settlement cutoff, which chat-svc itself bounds and answers with `503 FINAL_BARRIER_TIMEOUT`. It
calls no provider, dispatches no voice, and renders no media, so no provider, TTS, VOD, or finalization
buffer belongs in its budget.

`ttsClientId` is deprecated and ignored on this route. It is accepted for wire compatibility only: a
settlement-only finalize writes no character line, so there is nothing to speak and chat-svc dispatches no
voice here. Production text-only beta still rejects a supplied value with `TTS_DISABLED`; omit it.

A run left mid-completion by the retired explicit-proposal path — a committed final proposal whose character
line was never generated — is refused with `409 CHAPTER_NOT_ACTIVE` (`retryable=false`). Settlement-only
finalize generates no dialogue, so it cannot finish such a run; this is a compatibility quarantine, not a
recovery. The refusal changes no stored state, and the run stays completable through the legacy path that
created it. Product traffic does not produce this shape: `POST /messages` is asynchronous acceptance and
treats proposal-like text as an ordinary turn, so only pre-existing legacy runs can be in it.

Two `/finalize` calls racing on the same run converge rather than conflict: the settlement is deterministic,
so the caller that loses the write re-reads the run once and returns the settled result. `409
RUN_CONCURRENTLY_MODIFIED` is still returned when the competing write was something other than a finalize.

Failures: `404 RUN_NOT_FOUND`, `409 GENERATION_IN_PROGRESS | CHAPTER_NOT_ACTIVE | RUN_CONCURRENTLY_MODIFIED`,
`502 GENERATION_FAILED`, `503 FINAL_BARRIER_TIMEOUT`, `400 RUNTIME_ERROR`.

### `POST /v1/runs/{runId}/end`

Hangs up a free chat. The run is closed as `COMPLETED` with no settlement: nothing is generated, no
provider is called, and the run keeps exactly the ordinary turns it played. This route exists only
for a chapter with `"turnLimit": null`; a gated run must end through `/finalize`.

```json
{ "clientActionId": "hangup-key-01" }
```

`clientActionId` is required and 1–128 characters. Like `/finalize`, idempotency is a property of
state rather than of a stored action key: once the run is `COMPLETED`, any `clientActionId` replays
the same Run DTO. The response `settlement` is `null` — a call has no gate to decide — and the
closed transcript becomes this playthrough's next carryover, so the following call remembers it.

Calling `/end` on a gated run is refused with `400` (`this run requires /finalize`), and calling
`/finalize` on a free chat run is refused with `400` (`this run has no settlement; use /end`). The
two commands are separated by the contract's absent gate table, not by a `mode` label.

Failures: `404 RUN_NOT_FOUND`, `409 GENERATION_IN_PROGRESS`, `400 RUNTIME_ERROR`.

### Free chat session lifecycle

A free chat is not resumed. Every session command opens a **new run**, and any `ACTIVE` call left
behind — the client crashed, the network dropped, `/end` never arrived — is closed automatically
before the new one opens. That auto-close is the same transition `/end` performs, so the abandoned
call still contributes its transcript to the lineage the next call carries.

Starting a new playthrough hangs up an open call too. Replaying chapter 1 (a session command with
no active playthrough) closes any `ACTIVE` free chat run of that character first; otherwise the
call would stay `ACTIVE` forever, because the open-run guard is scoped per playthrough and the new
playthrough is a different one. A run closed this way keeps its transcript exactly as a `/end` would.

A call that played no turn is closed all the same but remembered by nothing: an empty transcript
contributes no archive to the lineage.

### `GET /v1/runs/{runId}/events`

Returns the owner-scoped durable generation event log as `text/event-stream`. Send numeric `Last-Event-ID` to
replay only events strictly after a previously received cursor. This GET route replays durable events only; it
does not replay `draft_delta` or `draft_reset` because those events have no SSE `id` and are not stored. The
proxy must disable response buffering, compression/transformation, and body aggregation.

```text
id: 42
event: output_ready
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"turnOutputId":"gen_01","segments":[{"segmentId":"s1","text":"반가워요."}],"audioRefs":[null],"presetRef":"preset/cafe","videoRef":null,"correlationId":"message-retry-key-01"}
```

- `accepted`: generation job acceptance (`generationJobId`, `status`). `status` is the public
  `GENERATING` snapshot at accept time.
- `sentence`: one committed dialogue sentence (`seq`, `segmentId`, `text`). Emitted only after
  the successful generate attempt is persisted (`TEXT_COMMITTED`) so captions match the
  transcript. Failed generate retries leave no `sentence` events. TTS may start earlier as
  each sentence is accepted in memory.
- `audio`: TTS dispatch result for one sentence (`seq`, `segmentId`, `audioRef`). `audioRef` is the opaque
  marker `tts:<idempotencyKey>` when the sentence was accepted for the app's voice channel — it is not a URL
  and not fetchable; the audio itself arrives through the streaming gateway. `audioRef` is `null` for a
  caption-only fallback (no `ttsClientId`, tts-svc failure, or not dispatched). It means accepted, not played.
  With `RQC_TTS_DISPATCH_MODE=utterance` chat-svc sends the whole line in one request after commit; there
  are still N `audio` events (one per sentence) but they all carry that one request's `audioRef` — or all
  `null` if it failed. Clients keep distinguishing only `null` from non-null.
- `video`: media result for the turn (`videoRef`, `presetRef`). Starts from the committed full
  text and does not wait for every audio segment. A null `videoRef` uses `presetRef`.
- `output_ready`: ordered `segments` and exactly one aligned `audioRefs` item per segment. A `null` audio reference
  means the adapter renders that segment's text fallback. `videoRef` is present after media rendering; when media
  rendering is unavailable, `videoRef` is `null` and `presetRef` supplies the static-preset fallback.
- `failed`: stable worker failure code, retryability, and a user-safe message.

`videoRef` is an opaque asset reference; this contract does not fix a URL scheme or CDN. `audioRef` is opaque
too, but in voice-channel mode it identifies an accepted utterance (`tts:<idempotencyKey>`) rather than an asset —
clients only distinguish `null` (caption-only) from non-null (audio is coming through the channel).
Keepalive comments are `: keepalive` (no hyphen), at most every 10 seconds.

The stream stays open through incremental `sentence` / `audio` / `video` events and closes only
after the latest generation job's `output_ready` or `failed`. If `Last-Event-ID` is after that latest
terminal, the stream stays on keepalive and does not close. After you already have `output_ready` or
`failed`, do not resubscribe; reconcile with `GET /v1/runs/{runId}` and the same `clientMessageId`.
Do not emit SSE `error` events. Assessment is enqueued when text commits and runs on `chat-worker` in
parallel with TTS/media.

Every event `id` is the durable event ID; reconnect with it and reconcile from `GET /v1/runs/{runId}`. Draft
frames have no `id`; their order and gaps are determined by `draftId + seq`.

## 7. Retry and error policy

| Status/code | Caller action |
|---|---|
| `400`, `401`, `404` | Do not retry unchanged input. Correct request/auth/state first. |
| `409 RUN_CONCURRENTLY_MODIFIED` | Refresh the Run DTO, then retry only if the intended turn was not committed. |
| `409 CHAPTER_NOT_ACTIVE` | Do not send another ordinary message; refresh the run/journey. |
| `409 GENERATION_IN_PROGRESS` | Wait for or replay `/events`; do not submit another message or finalize. |
| `502 GENERATION_FAILED` | Retry the same operation with the same `clientMessageId` or `clientActionId`; inspect `turnUnchanged`. |
| `503 FINAL_BARRIER_TIMEOUT` | Retryable. If `turnUnchanged` is true, resend the same message; otherwise refresh/resume finalize. |
| `503 NOT_READY | SESSION_CREATE_FAILED` | Retry with backoff after dependency recovery. |

`turnUnchanged: false` means the server may already have committed durable state; never invent a new idempotency
key before reconciliation.

## 8. Platform proxy obligations

1. Authenticate browser traffic and issue/resolve stable opaque user IDs.
2. Remove browser-provided `X-User-Id`, `X-RQC-Internal-Token`, and `X-Request-Id`; add trusted values itself.
3. Preserve HTTP status, error code, `retryable`, `turnUnchanged`, and (when present) `X-Request-Id` in its public adapter.
4. For the new stream, forward `POST /v1/runs/{runId}/messages:stream` with its JSON body and return
   `text/event-stream` bytes immediately. Disable buffering, compression/transformation, and body aggregation;
   preserve `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`. The upstream timeout for
   `POST /messages:stream` and `GET /events` must cover provider timeout plus TTS/VOD presentation. The
   upstream timeout for `POST /finalize` must cover the assessment barrier only; that route calls no provider
   and dispatches no voice, so it needs no provider, TTS/VOD, or finalization buffer. The compatibility
   `POST /messages` remains a short 202.
5. Never expose the internal token, provider credentials, or chat-svc's private hostname to browsers.

## Related documents

- [Platform API integration summary](platform-api-chat-contract.md)
- [Docker deployment contract](chat-svc-docker.md)
- [Incident runbook](../runbooks/chat-svc-incidents.md)
