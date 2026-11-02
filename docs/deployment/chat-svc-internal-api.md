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
  accepted → draft_delta* → draft_reset? → sentence* → output_ready|failed
POST /v1/runs/{runId}/messages    → 202 (accept only; creates nothing, produces no dialogue)
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result
POST /v1/runs/{runId}/end         → synchronous Run DTO (free chat only)
```

Chapter select (the published chapter cards) displays `GET /v1/characters/{characterUid}` `chapters[].goal`.
The full list `GET /v1/characters` is not the chapter-select contract. Journey is lock/progress only.
After a session is open, `GET /v1/runs/{runId}` (and the session response) expose the same copy as
`chapter.goalSummary`. The two fields are the same wording under different names. There is no
`GET /goals` path.

Every `characterUid` and `chapterUid` in a path, query, or request body must be a canonical
lowercase-hyphenated UUID string. Uppercase, unhyphenated, braced, non-string, slug, and fallback
spellings return HTTP `422` before application dispatch.

### FREE_CHAT-only eligibility boundary

Published content readiness is not per-user runtime eligibility. Flexible authoring can publish a
FREE_CHAT-only pack, but current run creation still requires owner history and a nonempty resolved
predecessor/prior-call archive. A fresh user with no such lineage receives `CHAPTER_LOCKED` on the
first FREE_CHAT-only call. Do not infer fresh-user support from catalog presence, content readiness,
or a successful authoring review; changing this boundary requires separate product/runtime approval.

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
  "locale": "ko",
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
    "blockers": []
  },
  "affinity": {
    "score": 32,
    "target": 50,
    "rulesVersion": "affinity-rules-v1",
    "categoryTotals": { "INTEREST": 17, "CARE": 10, "CHARM": 0, "SINCERITY": 5, "CERTAINTY": 0 },
    "lastTurn": {
      "turnNo": 4,
      "turnTotal": 7,
      "topCategory": "INTEREST",
      "gains": [["RESPECTFUL_CURIOSITY", 7]],
      "penalty": 0
    }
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

`chapter.status` is `ACTIVE | RESOLVING | COMPLETED | ABANDONED`. `locale` is the content
language the run pinned at creation (`ko | en | ja | hi`; the set is `SUPPORTED_CONTENT_LOCALES` and grows
without a migration). Which of those languages a given character actually publishes is the
catalog's `availableLocales`. `evaluation.outcome` is
`PASS | HOLD | FAIL | null`. `messages` is always the canonical full transcript, not a delta.
When a job exists, `generation` is `{ "generationJobId": "gen_...", "status": "GENERATING | READY | FAILED" }`.

`affinity` is the chapter progress score the app shows as a chip. It is `null` when the chapter
contract carries no affinity gate — free chat, and archived definitions published before the gate
existed. chat-svc stores no score: every read recomputes it from the stored evidence ledger with the
rules version the gate pins, so the same ledger always answers the same way. `score` is clamped to
`0..100` and `target` is the chapter goal. `categoryTotals` always carries all five categories
(`INTEREST | CARE | CHARM | SINCERITY | CERTAINTY`). `lastTurn` is `null` until the first turn is
assessed; its `gains` are `[reasonCode, points]` pairs after the category and turn caps, and its
`topCategory` is the raw ledger value, which can stay set on a turn whose gains were all capped to 0.
`relationship` carries only `stage` and `blockers`. The four axes (`familiarity`, `trust`,
`comfort`, `attraction`) and their per-turn `deltas` were retired: nothing read them, and the
affinity ledger already answers what they were kept for.

The character's first line (`turnNo: 0`) is **chapter content**, not a runtime setting. When the
pinned chapter definition carries an authored `opening` (`{ "text" }`), create pins
it and the transcript starts with `{ "turnNo": 0, "role": "character", "text": "<authored text>" }`;
`POST /v1/runs/{runId}/opening:stream` then replays that **ready turn** as a single `output_ready`
frame (`source=pinned`, no `accepted`). When the definition has no authored opening, create returns
`"messages": []` and the same endpoint **generates** turn 0 from the opening prompt block
(`accepted → … → output_ready`, `source=generated`); create refuses before insert when neither
the chapter bundle nor the frame has an opening block. There is no `RQC_*` opening flag — content
decides, per chapter, and a content release only affects runs created after it.

`turnNo: 0` is outside the ordinary turn budget and assessment pipeline, so `turn.used` remains 0.
After an opening is pinned, resume and replay return the same line. Catalog `GET /v1/characters`
does not include it. The deterministic fallback line for a generated opening that fails safety or
the provider is `안녕하세요, 반가워요.` (`source=fallback`).

### Turn result DTO

`POST /finalize` returns a full canonical transcript plus the current state. The compatibility
`POST /messages` never returns dialogue and no longer starts any generation — it only accepts. The
`POST /messages:stream` route returns the live SSE contract below and is the only route that generates a
turn. Dialogue arrives on that stream, on `GET /v1/runs/{runId}/events`, and on `GET /v1/runs/{runId}`
`messages`.

```json
{
  "runId": "run_01",
  "characterDialogue": "저도 반가워요.",
  "userFinalMessage": "혹시 다음에 같이 보러 가실래요?",
  "turn": { "used": 1, "remaining": 9, "maximum": 10 },
  "relationship": { "stage": "STRANGER", "blockers": [] },
  "affinity": { "score": 32, "target": 50, "rulesVersion": "affinity-rules-v1", "categoryTotals": {}, "lastTurn": {} },
  "chapter": { "status": "ACTIVE" },
  "messages": [],
  "evaluation": { "phase": "IN_PROGRESS", "outcome": null, "completionAction": null, "summary": null },
  "settlement": null,
  "unlockedChapterUid": null,
  "reaction": {
    "polarity": "POSITIVE",
    "category": "INTEREST",
    "turnTotal": 7,
    "label": "관심",
    "reasonCodes": ["RESPECTFUL_CURIOSITY"]
  }
}
```

`characterDialogue` and `userFinalMessage` are the legacy terminal pair: they appear only when the stored run
actually has one, which today means a run completed through the older proposal path. A settlement-only
`POST /finalize` completion omits both. `reaction` is present when an assessment is available.

`reaction` is the one-turn chip. On a chapter with an affinity gate the sign of `turnTotal` decides all
three display fields together: a positive turn reports `POSITIVE`, the `topCategory` of that turn, and
that category display name (`관심 | 배려 | 매력 | 진심 | 확신`); a negative turn reports `NEGATIVE`, a
`null` category, and the display name of the reason code that deducted the most (ties break on code
order); a turn that moves nothing reports `NEUTRAL`, a `null` category, and `변화 없음` — including a turn
whose gains were all capped to 0, where `affinity.lastTurn.topCategory` is still set. The display strings
are chat-svc constants and the app may map them again. On a contract with no affinity gate `turnTotal`
and `category` are `null` and `polarity`/`label` keep their older four-axis meaning. The settlement chip
returned by `POST /finalize` reports the decision rather than a turn, so it carries the same keys with
`category` and `turnTotal` `null`. `reasonCodes` is unchanged.

## 3. Health endpoints

| Method | Path | Success | Meaning |
|---|---|---|---|
| `GET` | `/live` | `200 {"status":"ok"}` | Process is running; no DB/provider access. |
| `GET` | `/health` | `200` | Deprecated compatibility alias of `/live`. |
| `GET` | `/ready` | `200 {"status":"ok"}` | DB 연결, Alembic `0001_initial_schema` baseline/head `0014_lifecycle_commands`, 그리고 현재 release의 비어 있지 않은 `release_characters`·`release_chapters` membership. Git `data/`를 읽거나 provider를 호출하지 않는다. |

`/ready` returns `503 NOT_READY` with `retryable: true` when any readiness dependency is unavailable.
Model credential과 provider 연결 설정은 production inline API startup validation and
assessment-worker dependency check가 소유한다. 이것들은 API `/ready` probe 자체의 조건이 아니다.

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
  "availableLocales": ["ko"],
  "chapters": [
    {
      "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
      "chapterSlug": "lee-seoyeon-first-meeting-cafe",
      "chapterRevision": "lee-seoyeon-first-meeting-cafe-v10",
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
      "chapterRevision": "lee-seoyeon-video-call-v2",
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

`availableLocales` is the sorted set of content languages this release publishes for the
character (`ko | en | ja | hi`; the set is `SUPPORTED_CONTENT_LOCALES`). It always carries at least
`"ko"` and is the field a client reads before pinning a run locale. There is no fallback: a
locale absent from this list has no published content for the character, and asking for it on
run or session create is refused with `409 LOCALE_NOT_AVAILABLE` — never silently served in
another language. The display fields (`name`, `tagline`, `chapters[].title`,
`chapters[].goal`) stay Korean regardless of this list; the catalog is not
locale-parameterised and takes no `locale` query parameter.

[확인] 박세라 영상통화 챕터의 `chapterUid`
(`a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10`)는 api-svc 원장이 소유하는 canonical UID다.
chat-svc는 이 UID를 임의로 발급하지 않고 active quest의 4번 `FREE_CHAT` binding으로
소비한다. 배포 전에 active quest의 `(number, chapterUid)` 네 쌍을 platform seed와
정렬한 뒤 backoffice validation/review/promotion 일반 절차를 실행한다.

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
    "availableLocales": ["ko"],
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

`availableLocales` follows the same contract as the single-character pack above: sorted,
always at least `["ko"]`, aggregated from the character's published memberships, and no
fallback.

Failures: `500 CATALOG_UNRESOLVABLE` when the active published catalog cannot be resolved.

### `GET /v1/me/characters/{characterUid}/journey`

Returns the caller's journey for one character.

```json
{
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "characterSlug": "han-seoyun",
  "chapters": [
    {
      "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
      "status": "IN_PROGRESS",
      "activeRunId": "run_01",
      "latestOutcome": null,
      "lastActivityAt": "2026-08-14T00:00:00Z"
    }
  ]
}
```

Chapter card status is `LOCKED | AVAILABLE | IN_PROGRESS | PASSED | FAILED`; `latestOutcome` distinguishes
`HOLD` from `FAIL`. Failures: `404 CHARACTER_NOT_FOUND`.
The free chat card (the chapter without a gate) additionally carries `turnCount`: the caller's
cumulative ordinary turns across every call run of that chapter — the transcripts of closed calls
plus the committed turns of the open call. No call record is required for zero, and no other ledger
stores the sum; it is recomputed from the run ledger on every read. Gate chapter cards never carry
the field. A client that displays relationship depth as accumulated turns reads this value; there is
no remaining-turns notion behind it.

## 5. Session and run endpoints

### `POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session`

Create or resume the caller's open chapter run. This is the recommended entry point.

Required header: `Idempotency-Key`.

```json
{
  "meetingContext": "CHANCE_ENCOUNTER",
  "carryoverFromRunId": "run_previous",
  "background": "CLUB",
  "locale": "ko"
}
```

All body fields are optional. `meetingContext` and `carryoverFromRunId` are capped at 128
characters, and `background` at 64. `background` is free-chat only — it
pins one of the catalog's `chapters[].backgrounds` values for this call, and omitting it uses the
chapter's default background. Supplying it for a gated chapter, or naming a background this
chapter did not author, is refused with `400`. `meetingContext` is
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION` and is meaningful only for chapter 1 (`FIRST_MEETING_CAFE`).
`BLIND_DATE` is rejected with `400`. Other chapters ignore the field.
`locale` pins the content language this run reads; omitting it uses `ko`. A token outside the
supported set is refused with `400 LOCALE_UNSUPPORTED`, and a supported token with no published
content is refused with `409 LOCALE_NOT_AVAILABLE` — availability is judged by published content
existence, never by a config flag. A client avoids that 409 by reading the character's
`availableLocales` from the catalog first: a locale absent from that list has no published
content and is never served in another language. Resume follows the locale the run already pinned; requesting
another language does not re-pin an open run. The response is the Run DTO.
With an authored chapter `opening` it includes the pinned `turnNo: 0` line; without one it has
`"messages": []` until the opening stream commits the generated line. Resume returns an existing
pin unchanged.

힌디어 콘텐츠 token은 `hi`이며 앱의 화면 언어 `hi-IN`과 구분한다. 신규 run은 발행된 힌디어
membership을 pin하며 재진입은 기존 pin을 유지한다. 힌디어 생성 실패의 첫 마디와 차단 대사도
`hi`로 반환한다. Voice 연결은 Platform API와 Backoffice 원장이 소유하며, 힌디어 Voice가 없으면
Platform API의 통화 생성은 `409 VOICE_LANGUAGE_UNAVAILABLE`로 거절된다.
Repeating the same logical request with the same key returns the same session result; callers must reuse the
key after a timeout.
When a new key resumes an existing finite run, migration `0013_session_aliases` stores the
requested deterministic session ID → returned run ID in `runtime.session_run_aliases` under the
same owner transaction. That key continues to return the original run after it closes, even
when a newer run is active. Creator keys still resolve directly through `chapter_runs.id`.
Historical missing aliases cannot be reconstructed and are not backfilled. FREE_CHAT keeps
its existing new-run-per-new-key behavior.

Failures: `400 IDEMPOTENCY_KEY_REQUIRED | CHAPTER_NOT_IN_CHARACTER | LOCALE_UNSUPPORTED`, `404 CHARACTER_NOT_FOUND`,
`409 CHAPTER_NOT_AVAILABLE | LOCALE_NOT_AVAILABLE`, `503 SESSION_CREATE_FAILED`.

### `POST /v1/runs`

Legacy/direct run creation endpoint. Platform integrations should prefer the session endpoint above because it
carries the idempotency key that makes a concurrent retry return the winner's run.

```json
{
  "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
  "chapterUid": "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
  "meetingContext": "CHANCE_ENCOUNTER",
  "carryoverFromRunId": "run_previous",
  "locale": "ko"
}
```

Both identity fields accept canonical lowercase-hyphenated UUID strings only; arbitrary IDs, slugs,
and alternate UUID spellings are rejected with `422`. Context and carryover are optional. `meetingContext` follows the same
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION` rule as the session endpoint (`BLIND_DATE` → `400`; chapter 1 only).
`locale` follows the same contract as the session endpoint: omit for `ko`, unsupported token
is refused with `400 LOCALE_UNSUPPORTED`, and a supported token with no published content is
refused with `409 LOCALE_NOT_AVAILABLE` with no fallback — the catalog's `availableLocales`
is the list that answers in advance. Returns the Run DTO. Failures: `400 CHAPTER_NOT_IN_CHARACTER | LOCALE_UNSUPPORTED`, `404 CHARACTER_NOT_FOUND`,
`409 LOCALE_NOT_AVAILABLE`, `503 PROVIDER_UNCONFIGURED`.

### `GET /v1/runs/{runId}`

Returns the canonical Run DTO for its owner. Missing and non-owned runs both return `404 RUN_NOT_FOUND`; callers
must not infer whether another user's run exists.

With `RQC_RUN_ASSESSMENT_BLOCKED_ENABLED=true` (default `false`) this response, and only this one, adds:

```json
"assessment": { "blocked": true, "blockedSince": "2026-10-29T06:58:10.123456+00:00" }
```

`blocked` is `true` when the final barrier can never pass: the run is `RESOLVING`, projection has been
stuck on a turn gap for at least 30 minutes, and the first unassessed turn's assessment job is `FAILED`
or still `PENDING` after its retry budget (`RQC_ASSESSMENT_RETRY_BUDGET_SECONDS`, 300 s) ran out. A
`RUNNING` job is not blocked because it can still store a result. `blockedSince` is when the gap was first
observed (`assessment_projection_jobs.gap_since`), or `null` when not blocked. A blocked run keeps
answering `/finalize` with `503 FINAL_BARRIER_TIMEOUT`; the Platform API is expected to stop retrying and
close it without settlement. Only a gap with a later stored result is tracked, so a run whose last
unassessed turn is the cutoff turn itself never reports `blocked`.

### `POST /v1/runs/{runId}/locale`

열린 run의 콘텐츠 언어를 다음 턴부터 바꾼다. 계정 언어를 바꾼 사용자가 하던 판(대화방·이어하기 통화)으로
돌아왔을 때 Platform API가 부른다. run을 닫지 않으므로 턴·평가 커서·공략도·관계 진행은 그대로이고,
지난 대화와 오프닝(turn 0)도 그대로 남는다.

```json
{"locale": "ko", "voiceId": "<voice-svc Voice UUID | null>"}
```

같은 릴리스·같은 chapter/character UID의 그 언어 사본으로 snapshot pin(character/chapter/generation-profile
version)과 run의 `locale`·`voiceId`를 한 트랜잭션에서 바꾼다. 이미 같은 값이면 아무것도 바꾸지 않는다(멱등,
`switched: false`). 응답은 `{"runId", "locale", "voiceId", "switched"}`이다.

| Status / code | 의미 |
|---|---|
| `400 LOCALE_UNSUPPORTED` | 지원 토큰이 아니다 |
| `404 RUN_NOT_FOUND` | 없거나 남의 run |
| `409 LOCALE_NOT_AVAILABLE` | 그 run의 릴리스에 그 언어 사본이 없다 |
| `409 LOCALE_SWITCH_INCOMPATIBLE` | 두 사본의 판정 계약(`starting_relationship_canon`·`scene_key` 밖의 계약 필드) 또는 평가기 pin(prompt/schema/model/rule set)이 다르다 |
| `409 RUN_LOCALE_SWITCH_BUSY` (retryable) | 생성 작업이 진행 중이거나 평가가 끝나지 않았다. 평가 입력 fingerprint가 content version을 해시하므로 그동안 pin을 바꾸지 않는다 |
| `409 RUN_LOCALE_SWITCH_REJECTED` | ACTIVE가 아니거나 읽은 뒤 pin이 바뀌었다 |

거절되면 run은 기존 언어로 그대로 이어진다. Platform API는 BUSY면 잠깐 다시 묻고, 그 밖의 거절은 기존 언어로
잇는다.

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

The response is `200 text/event-stream` with `turnNo: 0`. Which shape it takes is decided by the
pinned chapter content:

- **Authored opening (`chapterDefinition.opening`)** — the turn is already ready when the run is
  created, so there is no generation attempt and no `accepted`: the stream is exactly one
  `output_ready` frame with `source=pinned`. It carries `executionMode` (because no `accepted`
  did). The frame carries no voice reference (before 2026-09-17 it carried `openingAssetId`, earlier
  `audioRef`, which the platform resolved to a CDN mp3 — that chain is gone). The request that first
  commits the pinned turn dispatches its voice exactly like a generated turn (`ttsClientId` on the
  request); voice-svc looks up a published opening asset by the run's `voice_id` and the text and
  streams the stored audio instead of synthesizing. A replay of the ready turn dispatches again only
  when it arrives on a **new** `ttsClientId` (the next call re-attaching to the run); a replay on the
  same line, or without a line, sends text only — a retry must not speak the first line twice.
- **No authored opening** — the endpoint generates turn 0 with the same attempt-aware shapes as
  the normal stream: `accepted → draft_delta* → draft_reset? → sentence* → output_ready | failed`.

```text
id: 12
event: output_ready
data: {"generationJobId":"gen_open_01","runId":"run_01","turnNo":0,"attempt":1,"executionMode":"inline","segments":[{"segmentId":"character-0","text":"안녕하세요. 말씀 많이 들었어요."}],"source":"pinned","audioRef":"3da9908e-7876-4fca-a515-dafd50a459af"}
```

`source` is exactly `generated | fallback | pinned`. Generated text that passes output safety uses
`generated`; deterministic safety/provider fallback uses `fallback`; the chapter's authored opening
uses `pinned`. Later retries or a different `clientMessageId` replay the one turn-zero singleton.

Turn 0 never consumes the ordinary turn budget and never creates an assessment job. If no opening
request has started, an ordinary message is allowed during this rollout. Once its first ordinary
turn commits, the opening window is permanently closed and a late opening request returns
`409 OPENING_WINDOW_CLOSED`; the server never inserts it before existing dialogue. An active
opening generation still blocks another generation with `GENERATION_IN_PROGRESS`.

A run created before its chapter gained an authored opening keeps whatever it pinned at create
time — content releases never rewrite an open run — so such a run replays with `audioRef: null`.

### `POST /v1/runs/{runId}/messages`

Submit one ordinary user chat turn. Proposal/finalization-like prose remains ordinary chat: only `/finalize`
can close a chapter.

> **This route produces no dialogue and creates no generation job.** It validates the turn and returns
> `202`. Nothing generates a reply. Use `POST /v1/runs/{runId}/messages:stream` for dialogue.

```json
{
  "userMessage": "안녕하세요. 오늘 이야기 나눌 수 있어서 반가워요.",
  "clientMessageId": "message-retry-key-01",
  "ttsClientId": "cl_ab12cd"
}
```

`userMessage` is required and 1–4,000 characters. `clientMessageId` is required, 1–128 characters after trim;
reuse it for every retry of the same turn. Missing, null, or blank values are HTTP `422` with FastAPI
`{"detail":[...]}`. The response is always `202 Accepted`; it never waits for LLM, TTS, or media output and
never returns dialogue. These validation, safety, and idempotency-key rules are the shared turn contract:
`POST /messages:stream` applies them too, and it is the route where a `clientMessageId` actually names a job
that a retry can replay.

`ttsClientId` is optional: the app's voice-channel id on the streaming gateway, 1–128 characters after trim.
chat-svc does not interpret it; after text commit it forwards the id to tts-svc (voice-service) as the
`{client_id}` path segment of its utterance-delivery route and speaks the committed dialogue on that
channel. Audio arrives through the streaming gateway; it is not a URL and not fetchable via SSE.
The internal acceptance marker is `tts:<idempotencyKey>` and is not an SSE event.
`RQC_TTS_DISPATCH_MODE=sentence` (default) speaks one request per committed sentence;
`utterance` joins the whole committed dialogue into a single request after commit. A blank string is
`422` (same rule as `clientMessageId`); omit the field or send `null` for a caption-only turn.
A retry of the same `clientMessageId` keeps the first accepted `ttsClientId` and ignores a different value.
That forwarding happens on text commit, so on this route — which commits no text — a supplied `ttsClientId`
is validated and then goes nowhere.

```json
{ "runId": "run_01" }
```

**Removed fields:** `generationJobId` and `status`. This route used to enqueue a `WORKER`/`PENDING`
generation job and name it here. The generation-worker was deleted, so that row was never claimed — and
because `PENDING` counts as an active generation, the orphaned row also blocked the live
`POST /messages:stream` route from generating on the same run. The enqueue is gone, so there is no job to
name and no status to report. A caller that only checks for `202` is unaffected. The inline API admits at most
`RQC_INLINE_GENERATION_MAX_IN_FLIGHT` (K, default 8) generations per process; its bounded waiters and
wait timeout are controlled separately. Platform does not change its proxy or client contract for this
capacity.

Failures: `404 RUN_NOT_FOUND`, `409 GENERATION_IN_PROGRESS` (only when `targetAttempt` is supplied — that
field requires the inline route), `400 RUNTIME_ERROR`, and the input-safety block. The run's chapter state
and any active generation are no longer consulted, so this route no longer returns `409 CHAPTER_NOT_ACTIVE`
or `503 FINAL_BARRIER_TIMEOUT`.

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

#### Optional `observation` (on-device camera observation, contract v1)

Platform API는 iOS가 발화 확정 순간에 찍은 관찰을 검증한 뒤 같은 body의 `observation`으로 그대로
넘긴다. 형식은 `ondevice-observation` 계약 v1이다(vendored 사본:
`src/relationship_quest_chat/domain/prompting/resources/observation_contract_v1.json`).

```json
"observation": {
  "v": 1,
  "camera": "on",
  "items": [
    { "key": "face.mouth_open", "for_s": 2.4, "ago_s": 0.0, "count_5m": 2 },
    { "key": "hand.open_palm", "for_s": 1.1, "ago_s": 0.0, "side": "right", "where": "on_mouth" },
    { "key": "head.nod", "ago_s": 3.2 },
    { "key": "presence.returned", "ago_s": 8.5, "gap_s": 12 }
  ]
}
```

- chat-svc는 다시 방어적으로 검증한다. `v`가 정수 1이 아니거나 `camera`가 `on`이 아니거나 구조가 깨졌으면
  관찰 전체를, 모르는 key나 `ago_s`가 0–20 밖인 항목은 그 항목만, 키에 맞지 않는 필드(`side`·`where`·
  `count_5m`·`gap_s`·이벤트의 `for_s`)는 그 필드만 버린다. 어떤 값이 와도 422나 턴 실패가 되지 않는다.
- 통과한 항목은 이번 턴 대화 프롬프트에만 SYSTEM 블록 하나로 들어간다(사용자 마지막 말 바로 앞, 지금 마음
  블록 다음). 블록 언어는 run이 pin한 locale이다. opening·finalize·평가·추천 답변에는 쓰지 않는다.
- 관찰은 저장하지 않는다. generation job의 `userMessage`, idempotency 비교, 대화 기록, durable event,
  평가 입력, 정산·전사, 로그에 들어가지 않고 Langfuse 추적에서는 블록이 `[camera observation redacted]`로
  가려진다. 같은 `clientMessageId` 재시도가 다른 관찰을 실어 와도 같은 메시지다.
- 관찰이 없거나 렌더할 항목이 없으면 프롬프트 wire는 관찰 도입 전과 같다.
- `POST /v1/runs/{runId}/messages`(비스트림 수락)는 필드를 받아들이기만 하고 쓰지 않는다.

The success status is `200`, and the media type is `text/event-stream`. Production inline chat-api directly
produces the provider draft into the attached POST stream, sends the stored `accepted` event first, then live
draft events for that `generationJobId`, then durable generation events for that job. The PostgreSQL
subscriber path remains only for explicit worker-mode rollback compatibility.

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
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"attempt":1,"segments":[{"segmentId":"s1","text":"반가워요."}]}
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

commit 전 client disconnect가 발생하면 inline API는 provider stream을 취소하고 attempt를
retryable `CLIENT_DISCONNECTED`로 기록한다. client는 draft를 버리고 같은 `clientMessageId`로 POST를
재시도한다. READY/`output_ready` commit이 cleanup보다 먼저 끝난 race에서는 성공이 유지되고 같은 ID
retry가 replay한다. `GET /v1/runs/{runId}/events`와 `Last-Event-ID`는 이미 commit된 durable event를
확인하는 recovery 경로이며 worker terminal을 무기한 기다리는 경로가 아니다.

### `GET /v1/runs/{runId}/generation?clientMessageId=...`

현재 회원이 소유한 run에서 특정 요청의 저장된 생성 결과를 유한 JSON 응답으로 읽는다.
생성을 시작하거나 재시도하지 않으며 SSE 연결을 기다리지 않는다. `clientMessageId`는
URL query parameter로 인코딩하여 `/`, `%`, 공백을 포함한 기존 요청 키를 그대로 전달한다.
run 소유자가 다르거나 요청을 찾을 수 없으면 `404`를 반환한다.

```json
{
  "runId": "run_01",
  "clientMessageId": "message-retry-key-01",
  "generationJobId": "gen_01",
  "turnNo": 1,
  "attempt": 1,
  "executionMode": "inline",
  "status": "ready",
  "userMessage": "안녕",
  "terminal": {
    "eventId": 42,
    "eventType": "output_ready",
    "occurredAt": "2026-09-08T00:00:00Z",
    "data": {
      "generationJobId": "gen_01",
      "runId": "run_01",
      "turnNo": 1,
      "attempt": 1,
      "segments": [{"segmentId": "s1", "text": "반가워요."}]
    }
  }
}
```

`status`는 `generating`, `ready`, `failed` 중 하나이며, 현재 시도의 terminal이 아직 없으면
`terminal`은 null이다. opening은 `turnNo=0`, `userMessage=null`을 반환한다.
terminal의 `data`는 저장된 이벤트 payload이며 `occurredAt`은 조회 시각이 아닌 원본 생성 시각이다.
동시 재시도 중에도 서로 다른 시도의 상태와 terminal을 섞지 않는다.

이 단건 조회(와 아래 fence 응답)는 `userMessageFingerprint`를 하나 더 싣는다. 값은
`sha256(" ".join(userMessage.split()).encode()).hexdigest()`(Platform API의 지문과 같은 정규화)이며
저장된 지문이 있으면 그것을, 없으면(0029 이전 행) 저장 원문으로 계산한 값을 준다. opening은 null이다.
지문만으로 fence한 job은 원문을 모르므로 `userMessage`가 `""`이다 — 호출자는 메시지 대조를
`userMessage`가 아니라 이 필드로 한다. 나머지 필드 모양은 그대로다.
`POST /v1/generation-results:batchGet`의 결과 본문에는 이 필드를 넣지 않는다(그 소비자는 키 집합을
정확히 검사한다).

### `POST /internal/generations:fence`

Platform API가 "그 메시지의 시도 N은 접수되지 않은 채 끝났다"를 확정하는 내부 경로다. 사용자 턴을 먼저
기록한 뒤 `messages:stream`/`opening:stream` 응답을 못 받으면 위 조회의 `404`는 "아직 job 없음"일 뿐
"앞으로도 없음"이 아니다(응답 못 받은 POST의 접수 transaction이 늦게 커밋될 수 있고, 같은
`clientMessageId` 재POST는 새로 접수한다). fence는 그 시도를 실패로 못박아 늦은 접수가 새 생성을
시작하지 못하게 한다. 메시지 단위가 아니라 **시도 단위**라서 같은 `clientMessageId`의 다음 시도는
정상 접수된다.

인증은 `/internal/generations:recover`와 같다 — `X-RQC-Internal-Token`만 요구하고 `X-User-Id`는 받지
않는다. 소유자는 본문의 `ownerId`로 대조한다. 본문(모르는 필드 거부, `targetAttempt`는 strict
정수):

```json
{"ownerId":"member-1","runId":"run_01","clientMessageId":"message-retry-key-01","targetAttempt":1,"userMessageFingerprint":"<64 lowercase hex>"}
```

- `operationKind`: `message`(생략 시 기본) 또는 `opening`. `message`는 `userMessageFingerprint`(소문자
  hex 64자)가 **필수**다 — Platform API는 원문을 저장하지 않으므로 메시지를 지문으로만 가리킨다.
  `opening`은 지문을 주지 않는다. `ownerId`·`clientMessageId`는 접수와 같이 앞뒤 공백을 걷어 낸다.
- 응답 `200`은 위 `GET /v1/runs/{runId}/generation`과 **같은 본문**이다(같은 파서로 읽는다).

의미(한 transaction, 접수와 같은 잠금 순서: 그 메시지의 job 행 `FOR UPDATE` → `chapter_runs` 행
`FOR UPDATE`):

| 상태 | 결과 |
|---|---|
| run 없음·다른 회원의 run | `404`(조회와 같다) |
| job 있음, `attempts ≥ targetAttempt` | 아무것도 바꾸지 않고 현재 결과(그 시도는 이미 접수됐다 — 진행 중·완료·실패 무엇이든) |
| run이 ACTIVE가 아님 | 아무것도 바꾸지 않는다. job이 있으면 현재 결과, 없으면 `404` — 닫힌 run의 미접수 턴 은퇴는 Platform 쪽 경로가 맡는다 |
| job이 retryable `FAILED`, `targetAttempt == attempts + 1` | attempts를 올리고 그 시도를 `FAILED`·retryable·`last_error_code=GENERATION_NOT_ADMITTED`로 기록 |
| job 없음, `targetAttempt == 1` | 새 job(턴 번호는 접수와 같은 `current_turn_no + 1`, opening은 0, `user_text=""`)을 같은 실패 시도 1로 만든다 |
| 그 밖의 target | `409 GENERATION_IN_PROGRESS`(접수의 target 검사와 같다) |
| 같은 id에 다른 메시지, message↔opening 불일치 | `409 IDEMPOTENCY_KEY_REUSED` |

- 실패로 닫는 시도는 durable event `accepted`(`status=GENERATING`, `executionMode=inline`) 다음
  `failed`(`errorCode=GENERATION_NOT_ADMITTED`, `retryable=true`)를 남긴다. 그래서 재생,
  `/internal/generations:recover`, run-event 영수증이 다른 실패 시도와 똑같이 다룬다. `executionMode`가
  `inline`인 이유는 두 stream 경로가 모두 inline이기 때문이다(worker 경로는 없다).
- 늦게 도착한 같은 시도의 접수(`targetAttempt`가 그 시도)는 저장된 실패를 재생할 뿐 새 `accepted`나
  생성을 만들지 않는다. 그 시도의 접수 transaction이 run 잠금을 쥔 채 진행 중이면 fence는 그 커밋을
  기다렸다가 그 job을 바꾸지 않고 돌려준다.
- fence는 접수가 아니므로 lifecycle 명령 검사를 하지 않는다. 만드는 행은 `FAILED`라 run당 활성 job
  하나 제약과 부딪히지 않는다.
- fence가 만든 job은 `user_text`를 `""`로 둔다(실제 메시지는 비어 있을 수 없다). 다음 시도가 원문과
  함께 접수되면 지문이 맞을 때 그 원문을 채운다. 다른 원문이면 `IDEMPOTENCY_KEY_REUSED`다.
- opening: 저작(pin)된 첫 마디가 있는 run도 retryable 실패는 다음 요청에서 재시도된다 — 다시 생성하지
  않고 저작 문구를 다음 시도로 커밋한다(`accepted` 없이 `output_ready` 하나, `source=pinned`).
- 잠금 대기는 5초로 묶는다. 넘기거나 교착이면 `409 GENERATION_IN_PROGRESS`(retryable)다.

**배포 순서.** 이 경로와 migration `0029_generation_text_fingerprint`를 담은 chat-svc를 **모든 레플리카에**
배포한 뒤에야 Platform API가 fence를 부른다. 옛 이미지는 지문 컬럼을 모르고 빈 `user_text`를 다른
메시지로 보므로, fence가 만든 job에 같은 `clientMessageId`의 다음 시도가 옛 레플리카로 가면
`IDEMPOTENCY_KEY_REUSED`로 거절된다.

### Durable lifecycle command and completion transport

이 경로는 Platform API가 이미 영속화한 call 종료 의도를 Chat의 유한 run에 적용하는 내부
transport다. `202` 접수는 완료가 아니며, Platform은 completion을 자기 transaction에 적용하고
ACK하기 전에는 public call을 완료로 표시하지 않는다. 모든 endpoint는 PostgreSQL과 같은 finite
executor(동시 DB call 2, 대기자 8, queue wait 0.25초, 실행 deadline 2.5초)를 쓴다.

`GET /v1/runs/{runId}/lifecycle-status`는 `X-User-Id`와 `X-RQC-Internal-Token`을 둘 다 요구한다.
full transcript를 materialize하지 않고 16 KiB 이하로 다음 일곱 필드만 반환한다. FREE_CHAT의
`turnLimit`과 `remainingTurns`는 `null`이고, 유한 run의 remaining은
`max(turnLimit-usedTurns, 0)`이다.
`RQC_LIFECYCLE_COMMANDS_ENABLED=false`여도 이 read는 계속 사용할 수 있다.

```json
{"runId":"run_01","characterUid":"c6fca6ba-406f-4ec2-a3dd-9677f7215dfe","chapterUid":"74d2ca6b-83b0-4cc4-94c2-5d61e0962166","status":"ACTIVE","turnLimit":10,"usedTurns":3,"remainingTurns":7}
```

`POST /v1/runs/{runId}/lifecycle`도 두 인증 header를 요구한다. body는 64 KiB 이하이고 읽기
deadline은 1초다. UUID는 canonical lowercase-hyphenated 형식이며 unknown field와 boolean integer를
거부한다.

```json
{"operationId":"op_01","clientActionId":"action_01","commandKind":"FINALIZE","characterUid":"c6fca6ba-406f-4ec2-a3dd-9677f7215dfe","chapterUid":"74d2ca6b-83b0-4cc4-94c2-5d61e0962166"}
```

durable insert 뒤 `202`로 정확히
`{"operationId","runId","commandKind","state"}`를 반환한다. `commandKind`는 `FINALIZE |`
`CLOSE_WITHOUT_SETTLEMENT`, state는 `PENDING | WAITING_ASSESSMENT | SUCCEEDED | FAILED`다. 동일한
명령의 exact replay는 같은 상태를 반환하고, 같은 operation identity의 다른 내용이나 같은 run의
두 번째 명령은 `409 LIFECYCLE_COMMAND_CONFLICT`다. 존재하지 않거나 다른 회원의 run은 모두
`404 RUN_NOT_FOUND`다. 전역 미ACK cap 10,000개가 차면 `503 LIFECYCLE_BACKLOG_FULL`과
`Retry-After: 1`을 반환한다.

`POST /internal/lifecycle-completions:claim`은 member identity 없이 internal token만 요구한다.
body는 `{"limit":1}`이며 strict integer 범위는 1–20이다. 120초 lease를 잡고 최대 20개를
`completions`로 반환한다. 각 항목은 `operationId`, UUID `claimToken`, `resultVersion: 1`, SHA-256
`resultDigest`, `userId`, `runId`, 두 UID, `commandKind`, `result`만 가지며 dialogue/history를
포함하지 않는다. result는 16 KiB 이하, 전체 claim response는 384 KiB 이하다.
result의 `kind`는 `SETTLED | CLOSED`, run `status`는 `COMPLETED | ABANDONED`이며 SETTLED만
정산 결과(`outcome`·`reasonCodes`·`affinityScore`·`affinityTarget`, 점수·목표는 `/finalize`
응답과 같은 저장값이며 없으면 `null`)와 축을 갖는다. Chat의 background drain은 한 iteration에 command 하나만 claim하고
waiting 상태는 DB에 돌려준 뒤 executor를 점유하지 않는다.

`POST /internal/lifecycle-completions:ack`도 internal token만 요구한다. 최대 20개의
`operationId/claimToken/resultVersion/resultDigest`를 받고 `{"acked":[...]}`를 반환한다. ACK는
현재 lease와 version/digest가 모두 맞을 때만 retirement를 확정한다. lease가 만료된 뒤 다른
consumer가 claim한 결과를 stale token으로 ACK할 수 없다. 이미 성공한 동일 ACK의 replay는
payload compaction 뒤에도 같은 operation ID를 확인한다.

배포 시 Chat migration `0014_lifecycle_commands`와 lifecycle endpoint, Platform completion consumer를
먼저 flag off로 배포한다. Chat의 `RQC_LIFECYCLE_COMMANDS_ENABLED=true`를 확인한 뒤 Platform의
`CHAT_LIFECYCLE_COMMANDS_ENABLED=true`로 새 명령을 연다. flag를 다시 false로 바꾸면 새 명령만
막는다. exact replay, thin status, 이미 받은 명령의 Chat drain, Platform claim/apply/ACK는 계속
돌아야 한다. 일반 application rollback은 `0014_lifecycle_commands` table을 보존한다. ACK되지
않은 행이 있으면 `0014_lifecycle_commands` downgrade 자체가 거부되며, 모두 ACK된 뒤에도 late
replay identity 보존을 검토하지 않고
table을 drop하지 않는다.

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

The terminal `settlement` object reports the stored decision:

```json
{
  "outcome": "PASS",
  "requiredCharacterAct": "ACCEPT_WITH_CONDITION",
  "reasonCodes": ["PASS_RELATIONSHIP_READINESS_MET"],
  "targetStage": "ACQUAINTANCE",
  "nextChapterUid": null,
  "metrics": {
    "positiveMeaningfulTurns": 4,
    "distinctPositiveReasons": ["RESPECTFUL_CURIOSITY", "EMPATHETIC_RESPONSE"],
    "prerequisiteSatisfied": true,
    "terminalBlockers": []
  },
  "affinityScore": 60,
  "affinityTarget": 50,
  "affinityCategoryTotals": { "INTEREST": 20, "CARE": 10, "CHARM": 10, "SINCERITY": 10, "CERTAINTY": 10 },
  "digest": "..."
}
```

`affinityScore`, `affinityTarget`, and `affinityCategoryTotals` are the score this settlement judged, copied
from the stored decision rather than recomputed, so a replay returns what the run was actually settled on.
All three are `null` when the chapter contract has no affinity gate and on runs settled before the gate was
published. The body-level `affinity` block is the live recomputed view and can differ in kind: it always
reflects the current evidence ledger.

Long Platform timeouts apply to `POST /finalize`, `POST /messages:stream`, and `GET /events`, not to the
compatibility `POST /messages` (that call returns 202 quickly). The two budgets are different in kind.
`POST /messages:stream` covers provider work through text terminal. `GET /events` recovers durable
text events; voice is dispatched after commit on the streaming-gateway channel and is not an SSE event.
`POST /finalize` must cover **only** the assessment barrier — the wait for outstanding assessment jobs to
reach the settlement cutoff, which chat-svc itself bounds and answers with `503 FINAL_BARRIER_TIMEOUT`. It
calls no provider, dispatches no voice, and renders no media, so no provider, TTS, VOD, or finalization
buffer belongs in its budget.

`ttsClientId` is deprecated and ignored on this route. It is accepted for wire compatibility only: a
settlement-only finalize writes no character line, so there is nothing to speak and chat-svc dispatches no
voice here. While the `RQC_TEXT_ONLY_BETA` switch is on, a supplied value is still rejected with
`TTS_DISABLED`; omit it.

A run left mid-completion by the retired explicit-proposal path — a committed final proposal whose character
line was never generated — is refused with `409 CHAPTER_NOT_ACTIVE` (`retryable=false`). Settlement-only
finalize generates no dialogue, so it cannot finish such a run; this is a compatibility quarantine, not a
recovery. The refusal changes no stored state, and the run stays completable through the legacy path that
created it. Product traffic does not produce this shape: `POST /messages` only accepts and treats
proposal-like text as an ordinary turn, so only pre-existing legacy runs can be in it.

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
closed transcript becomes the next call's carryover, so the following call remembers it.

Calling `/end` on a gated run is refused with `400` (`this run requires /finalize`), and calling
`/finalize` on a free chat run is refused with `400` (`this run has no settlement; use /end`). The
two commands are separated by the contract's absent gate table, not by a `mode` label.

Failures: `404 RUN_NOT_FOUND`, `409 GENERATION_IN_PROGRESS`, `400 RUNTIME_ERROR`.

### Free chat session lifecycle

A free chat is not resumed. Every session command opens a **new run**, and any `ACTIVE` call left
behind — the client crashed, the network dropped, `/end` never arrived — is closed automatically
before the new one opens. That auto-close is the same transition `/end` performs, so the abandoned
call still contributes its transcript to the lineage the next call carries.

Opening a gated chapter hangs up an open call too: the open-run guard is scoped to owner × character,
so the gated run could not start beside a live call. A run closed this way keeps its transcript
exactly as a `/end` would.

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
data: {"generationJobId":"gen_01","runId":"run_01","turnNo":1,"attempt":1,"segments":[{"segmentId":"s1","text":"반가워요."}]}
```

- `accepted`: generation job acceptance (`generationJobId`, `status`). `status` is the public
  `GENERATING` snapshot at accept time.
- `sentence`: one committed dialogue sentence (`seq`, `segmentId`, `text`). Emitted only after the
  successful dialogue commit, so captions match the transcript. Failed generation attempts leave no
  `sentence` events.
- `output_ready`: ordered committed `segments`. POST and GET close after this text terminal;
  they do not wait for voice.
- `failed`: stable generation failure code, retryability, and a user-safe message.
- `assessment_ready`: that turn's affinity chip (`turnNo`, `affinity`, `reaction`), published once
  after the turn's assessment reaches the evidence ledger. Contracts without an affinity gate (free
  talk, archived definitions) never publish it. It carries an SSE `id` and is stored, so a
  `Last-Event-ID` reconnect replays it like any other durable event. It is not a terminal event: this
  frame never closes the stream, and it may arrive before or after `output_ready`, so do not assume an
  order between them. The frame carries no `attempt`; the relay fills it from its own state.

Voice is a separate post-commit direct dispatch to the streaming-gateway channel. It is not a durable SSE
event, and text streams do not wait for voice delivery or playback.

Keepalive comments are `: keepalive` (no hyphen), at most every 10 seconds.

The stream stays open through incremental `sentence` events and closes after the latest generation job's
`output_ready` or `failed`. Two details qualify that close. Every event already read in the same replay
batch is delivered before the stream closes, so a chip stored after the terminal is never dropped by it.
And when the terminal arrives while this turn's assessment is still outstanding and its chip has not been
sent on this connection, the stream is held for a bounded grace period (20 seconds) to deliver the chip,
then closes on the chip or on the deadline, whichever comes first. If `Last-Event-ID` is after that latest
terminal, the stream stays on keepalive and does not close. After you already have `output_ready` or
`failed`, do not resubscribe; reconcile with `GET /v1/runs/{runId}` and the same `clientMessageId`.
Do not emit SSE `error` events. Assessment is enqueued when text commits and runs on `chat-worker`
in parallel with post-commit voice dispatch.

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
   `POST /messages:stream` must cover provider generation through text terminal. `GET /events` recovers
   durable text events only. The
   upstream timeout for `POST /finalize` must cover the assessment barrier only; that route calls no provider
   and dispatches no voice, so it needs no provider, TTS/VOD, or finalization buffer. The compatibility
   `POST /messages` remains a short 202.
5. Never expose the internal token, provider credentials, or chat-svc's private hostname to browsers.

## Related documents

- [Platform API integration summary](platform-api-chat-contract.md)
- [Docker deployment contract](chat-svc-docker.md)
- [Incident runbook](../runbooks/chat-svc-incidents.md)

## 추천 답변

`POST /v1/runs/{runId}/reply-suggestions`는 `{"basedOnTurnNo": N}`으로 현재 확정 캐릭터
응답에 대한 사용자 발화 세 개를 요청한다. opening은 0, 일반 응답은 해당 output_ready의
turnNo를 쓴다. 같은 경로의 `GET ?basedOnTurnNo=N`은 저장 결과만 조회한다. 두 요청 모두
`X-RQC-Internal-Token`과 `X-User-Id`가 필요하며 응답은 `Cache-Control: no-store`다.

기능 플래그는 `RQC_REPLY_SUGGESTIONS_ENABLED=false`가 기본이다. 해당 run의 pinned profile에
`reply_suggester`가 없는 경우도 `disabled`다. 활성화된 새 한국어 콘텐츠에는 캐릭터 응답 commit
직후 prefetch를 걸며, 추천 실패 때문에 캐릭터 응답이나 정산을 실패시키지 않는다. FREE_CHAT에도
추천을 제공하되 점수 기준은 넣지 않는다.

응답은 `runId`, `basedOnTurnNo`, `status`, `suggestionSetId`, `suggestions[{id,text}]`,
`reasonCode`, `retryAfterMs`를 가진다. status는 `not_requested`, `generating`, `ready`,
`disabled`, `stale`, `unavailable`이다. POST의 generating만 202이며 나머지 정상 응답과 GET은
200이다. 미확정 기준 응답은 409 `TURN_NOT_READY`, 잘못된 입력은 422, 소유권 불일치는 404,
용량 부족은 503이다. 다음 사용자 입력 admission이나 run 종료가 시작되면 이전 추천은 stale이다.

모델은 세트당 한 번 호출한다. provider 결과 제한은 2.5초, 세트 결과 cutoff는 claim 이후
3초, claim lease는 10초다. HTTP 관찰은 최대 1.2초로 끝나며 연결 종료가 생성 소유권을 취소하지
않는다. SDK 정리가 확인되지 않은 작업은 실행 용량에 계속 포함한다. 일반 대화용 provider slot
하나를 남기고, 일반 대기 요청이나 quota 부족이 있으면 추천을 즉시 거절한다.

클라이언트는 api-svc의 public turnId 경로를 사용한다. POST 뒤 생성 중이거나 응답이 유실되면
최초 요청부터 3초 안에서 GET으로만 확인한다. 추천 선택은 입력창을 채우며 자동 전송하지 않는다.
추천 경로는 대화 턴·점수·진행 상태를 변경하지 않는다.
