# Platform API → chat-svc contract

## Attempt-aware inline SSE

The existing POST stream and GET replay paths remain. Durable `accepted`, `sentence`,
`output_ready`, and `failed` carry the current attempt; accepted also carries execution mode.
Inline `draft_delta` and `draft_reset` are id-less, memory-only provisional UI data and must never
be persisted, logged as text, assessed, spoken, or rendered.

Admission errors happen before SSE 200 and preserve `Retry-After: 1` for
`GENERATION_CAPACITY_EXCEEDED`, `GENERATION_IN_PROGRESS`, and `ASSESSMENT_BACKLOG`.
`IDEMPOTENCY_KEY_REUSED` and `TURN_SUPERSEDED` are non-retryable. `output_ready` closes POST after
the atomic text commit; presentation audio/video may appear later through GET, and `turn_outputs`
may be absent at text terminal. Worker mode remains the default rollback switch; inline production
activation and load-capacity claims are outside this phase.

`GENERATION_EXECUTION_MODE=worker` is the default; inline is off by default.

inline POST sequence:
accepted → draft_delta* → draft_reset? → sentence* → output_ready | failed
POST closes immediately after output_ready or failed.
audio/video are later presentation events available through GET; they never precede output_ready.

Before commit, disconnect cancels and closes the provider stream and records CLIENT_DISCONNECTED with retryable=true; no dialogue, assessment job, or presentation job is committed.
After the atomic READY/output_ready commit, committed success wins the cleanup race and is replayed; cleanup must not overwrite it with CLIENT_DISCONNECTED.

The POST read/idle timeout covers provider generation through output_ready or failed and excludes assessment, TTS, video, and other presentation completion.

Exact SSE payloads (the HTTP adapter also adds `runId` to durable events):

```text
accepted      {generationJobId,runId,turnNo,attempt,executionMode,status}
draft_delta   {generationJobId,turnNo,attempt,draftId,seq,text}
draft_reset   {generationJobId,turnNo,attempt,discardedDraftId,reasonCode}
sentence      {generationJobId,runId,turnNo,attempt,segment}
output_ready  {generationJobId,runId,turnNo,attempt,segments}
failed        {generationJobId,runId,turnNo,attempt,errorCode,retryable}
audio/video   {generationJobId,runId,turnNo,attempt,presentation payload}
```

Provider timeout, transport, 429, and 5xx failures are retryable. Permanent request/configuration,
refusal, invalid-output, and policy failures are not. POST closes at current-attempt
`output_ready`/`failed`; old-attempt terminal events remain audit data but are not publicly replayed
or used to close a retry.
The stable public provider codes are retryable `PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMITED`, and
`PROVIDER_UNAVAILABLE`, plus permanent `PROVIDER_UNCONFIGURED`,
`PROVIDER_REQUEST_REJECTED`, and `DIALOGUE_RESPONSE_INVALID`. Presentation retries transient
transport/429/5xx failures with bounded backoff. Other 4xx/configuration failures do not retry;
voice falls back to null audio and media falls back to the committed static preset.

```text
PROVIDER_UNCONFIGURED retryable=false
PROVIDER_REQUEST_REJECTED retryable=false
PROVIDER_TIMEOUT retryable=true
PROVIDER_RATE_LIMITED retryable=true
PROVIDER_UNAVAILABLE retryable=true
CLIENT_DISCONNECTED retryable=true
INLINE_LEASE_EXPIRED retryable=true
```

Deployment environment:

```dotenv
GENERATION_EXECUTION_MODE=worker
RQC_INLINE_GENERATION_MAX_IN_FLIGHT=8
RQC_INLINE_GENERATION_MAX_WAITERS=16
RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS=0.25
RQC_INLINE_DB_MAX_CONCURRENCY=8
RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS=30
```

The generation/provider lease must be longer than the provider deadline. Presentation retries use
the bounded worker attempt/backoff settings, renew their lease during downstream calls, and use
stable TTS/video idempotency keys. Operations expose mode counts, retryable generation failures,
assessment/presentation queue depth and age, and process-local inline active/waiter/rejection
counters without message or generated text. Rollback changes only new attempts to `worker`; keep the
generation worker, draft listener/publisher, durable GET replay, and
`chat-presentation-worker` running.
The explicit `assessmentBacklogDepth` count includes every assessment job whose status is not
`DONE`, including leased `RUNNING` jobs.

전제: Platform API가 OAuth 로그인과 browser session 검증을 끝낸 뒤 chat-svc를 호출한다.
chat-svc `/v1/*`는 public/browser API가 아니며 Platform API가 public DTO와 internal DTO 사이의
adapter를 소유한다.

## 신뢰 경계

Platform API는 외부 요청의 identity/service headers를 제거한 뒤 다음 값을 직접 기록한다.

| Header | 규칙 |
|---|---|
| `X-User-Id` | Platform이 앱 token/JWT를 검증한 뒤 전달하는 member ID. 토큰 자체가 아니며 trim 후 1~128자 |
| `X-RQC-Internal-Token` | 배포 secret. browser/OAuth token과 다르며 constant-time 비교 |
| `X-Request-Id` | 최대 128자 correlation ID. 없으면 chat-svc가 생성해 응답에 반환 |
| `Idempotency-Key` | chapter session POST에 필수. 동일 logical retry에서 재사용 |

OAuth access/refresh token, 이메일, 프로필은 전달하거나 chat DB에 저장하지 않는다. Platform user와
chat DB 사이에 FK도 만들지 않는다. production에서 user ID와 internal token 중 하나라도 유효하지
않으면 401이다. `/live`, `/ready`, `/health`는 internal probe용으로 identity middleware를 우회한다.

## 호출 순서

```text
GET  /v1/characters/{characterUid}
GET  /v1/me/characters/{characterUid}/journey
POST /v1/me/characters/{characterUid}/chapters/{chapterUid}/session
GET  /v1/runs/{runId}
신규 client:
POST /v1/runs/{runId}/opening:stream → 200 SSE (turnNo 0)
POST /v1/runs/{runId}/messages:stream → 200 SSE
  accepted → draft_delta* → draft_reset? → sentence* → output_ready|failed

disconnect recovery / 구버전 client:
POST /v1/runs/{runId}/messages    → 202
GET  /v1/runs/{runId}/events      + Last-Event-ID
POST /v1/runs/{runId}/finalize    → synchronous Turn result

자유 통화(FREE_CHAT, `turnLimit: null`):
session(background) → opening → messages… → end
POST /v1/runs/{runId}/end         → synchronous Run DTO
```

Every `characterUid` and `chapterUid` supplied in a path, query, or request body must be a
canonical lowercase-hyphenated UUID string. Uppercase, unhyphenated, braced, non-string, slug, and fallback
spellings receive `422`. A chapter UID that is valid but does not belong to the selected character
receives `400 CHAPTER_NOT_IN_CHARACTER`.

## 캐릭터 카탈로그 UID

`GET /v1/characters/{characterUid}`와 `GET /v1/characters`의 v4 퀘스트 응답은 다음과 같이
캐릭터와 각 챕터의 UID를 포함한다.

```json
{
  "characterUid": "b505a441-2f48-4616-9c87-d6a16589d7b5",
  "characterSlug": null,
  "name": "한소민",
  "tagline": "표현이 크고 밝은 인디 밴드 키보디스트",
  "chapters": [
    {
      "chapterUid": "495aea8d-fd46-474b-a1b3-62d718020e03",
      "chapterSlug": null,
      "chapterRevision": "han-somin-first-meeting-cafe-v3",
      "number": 1,
      "title": "친해지기",
      "goal": "서로의 관심사와 대화 리듬을 확인하며 다음 약속의 계기를 만든다",
      "turnLimit": 10,
      "entryStage": "STRANGER",
      "kernelReady": true
    }
  ]
}
```

`characterUid`와 `chapters[].chapterUid`의 발급 정본은 platform admin이며, chat-svc는 퀘스트
v4에 기입된 값을 카탈로그로 그대로 서빙한다. 활성 퀘스트에는 두 필드가 반드시 존재한다.
api-server의 UID 검증 코드가 배포된 뒤에는 UID가 없는 카탈로그 응답으로 캐릭터를
활성화하거나 챕터를 재동기화하려는 요청이 거부된다.

`characterSlug`와 `chapterSlug`는 nullable 표시 메타데이터다. 생략, 중복, 변경은
정렬·검색·프롬프트·게이트·세션·캐시에 영향을 주지 않으며 호출자는 이를 정체성으로 쓰지 않는다.

챕터 선택(카드 3장)은 GET /v1/characters/{characterUid}의 chapters[].goal을 표시한다. GET /v1/characters 전체 목록은 챕터 선택 계약이 아니다. 전체 목록은 비권장이다. journey는 잠금·진행만
다룬다. 세션 안 목표는 `chapter.goalSummary`다. 두 필드는 같은 문구, 다른 이름이다. 목표 전용
엔드포인트는 없다.

`RQC_GENERATED_SESSION_OPENING_ENABLED`는 기본 OFF rollout flag다. **flag OFF**면 새 run의
`messages`는 고정 `{ "turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요." }`로
시작한다. **flag ON** + v9 content면 create는 `"messages": []`를 주고, 클라이언트가
`POST /v1/runs/{runId}/opening:stream`을 호출해 생성된 오프닝을 받는다. ON은 authored opening
block이 없는 프레임이면 run insert 전에 세션 생성을 거부한다. `turnNo: 0`은 turn 예산과
assessment 밖이라 create 직후 `turn.used`는 0이다. 오프닝이 pin되면 재개·replay는 같은 line을
돌려준다. 카탈로그 `GET /v1/characters`에는 오프닝이 없다. OFF는 executor kill switch이기도 하다 —
inline·worker 모두 오프닝에 provider를 부르지 않고, ON 시절 만들어진 empty run도 고정 line
(`source=pinned`)으로 수렴한다. 오프닝이 아직 없을 때 일반 message는 허용되지만, 첫 일반 turn이
commit되면 오프닝 창은 닫혀 늦은 요청은 `409 OPENING_WINDOW_CLOSED`다. iOS 클라이언트 준비 전에는
운영 flag를 켜지 않는다.

session body는 `{meetingContext?, carryoverFromRunId?, voiceSet?, background?}`다.
`background`는 자유 통화 전용이다 — 카탈로그 `chapters[].backgrounds` 중 하나를 이 통화에
pin하고, 생략하면 챕터 기본 배경이다. 게이트 있는 챕터에 실어 보내면 400이다. `meetingContext`는
`CHANCE_ENCOUNTER | ARRANGED_INTRODUCTION`이며 챕터 1만 의미가 있다. `BLIND_DATE`는 400이다.
`voiceSet`은 이 run의 음성 채널이 쓸 voice-service의 영구 Voice UUID다 — 필드 이름은
레거시이고 값은 세트 이름("1-ai" 등)이 아니다. 캐릭터→Voice 매핑의 정본은 Platform(캐릭터의
voice 매핑 컬럼)이고, Platform이 세션을 열 때 그 값을 읽어 싣는다. chat-svc는 검증 없이 run에
pin하고 발화 접수의 `voice_id`로 그대로 나른다. voice-service는 Voice 이름도 구 세트 별칭도
받지 않는다. 없으면 그 run의 발화는 자막 폴백이다(음성 없음).
열린 run이 있으면 전체 transcript를 가진 같은 Run DTO를 반환하고, 없으면 새 run을 만든다. 응답의
create/resume 구분 필드는 선택 정보이며 클라이언트는 이에 의존하지 않는다. locked/PASSED/다른 open
session 충돌은 `409 CHAPTER_NOT_AVAILABLE`, idempotency key 누락은 400이다.

journey의 카드 상태는 `LOCKED | AVAILABLE | IN_PROGRESS | PASSED | FAILED`다. HOLD와 FAIL은
`latestOutcome`으로 구분한다. 모든 chapter PASS 후
`capabilities.freeChat.unlocked=true`가 되고, 그때부터 `turnLimit: null`인 자유 통화 챕터를
같은 session endpoint로 연다.

자유 통화는 재개하지 않는다 — **접속마다 새 run**이고, 끊기를 못 받은 ACTIVE 통화는 다음
접속이 자동으로 닫는다(자동 닫기는 `/end`와 같은 전이라 그 전사도 계보에 남는다). 새
플레이스루 시작(챕터 1 재시작)도 열린 통화를 먼저 끊는다 — 열린 run 가드는 playthrough
단위라 아무도 닫지 않으면 그 통화가 영원히 ACTIVE로 남기 때문이다. 통화의 종료 명령은
`POST /v1/runs/{runId}/end`(정산 없음, 멱등)이고 `/finalize`는 400이다. 반대로 게이트 있는
run에 `/end`를 부르면 400이다 — 두 명령을 가르는 것은 `mode` 라벨이 아니라 계약의 게이트
표 부재다.

`POST /messages`의 `clientMessageId`는 필수다. 202 `status`는 해당 job의 공개 상태다:
`GENERATING | READY | FAILED`. 첫 접수는 `GENERATING`, 같은 키 재요청은 그 job의 현재 공개 상태다.
finalize의 `clientActionId` 역시 logical retry 동안 같은 값을 써야 한다. timeout을 이유로 새 값을
발급하면 중복 provider call이나 충돌을 만들 수 있다. run ownership 위반은 존재 여부를 노출하지 않는
오류로 취급한다.

`POST /messages`와 `POST /finalize`의 `ttsClientId`(optional)는 앱이 스트리밍 게이트웨이에 연 음성 채널
id다. Platform은 검증 없이 pass-through 한다(그대로 전달). chat-svc가 tts-svc에 넘겨 캐릭터 대사가 그
채널로 문장 단위로 발송되고, SSE `audio.audioRef`는 URL이 아니라 `tts:<idempotencyKey>` 수락 표시다.
이 값은 **capability**다 — 채널 id를 아는 쪽이 그 채널로 소리를 낼 수 있고, Platform도 chat-svc도
사용자↔채널 소유 관계를 모른다. 따라서 로그·에러 응답·클라이언트 공유 화면에 남기지 말고 다른
사용자에게 노출하지 않는다. 소유자 확인(발급한 채널이 인증된 사용자의 것인지)은 tts-svc/GW의 몫이다.

## 신규 POST /v1/runs/{runId}/messages:stream SSE

신규 client는 기존 `POST /messages`와 같은 request body, 인증, safety, idempotency를 사용하면서 다음
endpoint에 연결한다.

```http
POST /v1/runs/{runId}/messages:stream
Accept: text/event-stream
Content-Type: application/json

{
  "userMessage": "오늘은 뭐 했어?",
  "clientMessageId": "client-msg-123",
  "ttsClientId": null
}
```

성공 응답은 `200 OK`와 `text/event-stream`이다. inline POST 정상 순서는 `accepted →
draft_delta* → draft_reset? → sentence* → output_ready|failed`이며 terminal 직후 닫힌다.
`draft_delta`와 `draft_reset`은 ephemeral event이고 SSE `id`가 없다. `accepted`, `sentence`,
`output_ready`, `failed`는 durable event이고
숫자형 SSE `id`를 갖는다. draft 순서와 누락은 `draftId + seq`로 판별하며, 숫자형 durable id만
`Last-Event-ID`에 넣는다.

`draft_reset` 또는 `STREAM_GAP`을 받으면 Platform/client adapter는 현재 draft를 버리고 durable final을
기다린다. `output_ready`는 `segments.map(segment => segment.text).join(" ")` 결과로 draft를 무조건
교체하며, draft-aware client는 `sentence`를 text에 중복 append하지 않는다. `failed`는 draft를 폐기하고
stable error code, retryability, user-safe message를 표시한다.

최종 commit 전 연결이 끊기면 Platform은 upstream을 닫고 chat-svc는 provider를 취소한 뒤 현재
attempt를 retryable `CLIENT_DISCONNECTED`로 기록한다. dialogue와 assessment/presentation job은
커밋하지 않는다. READY와 `output_ready`가 이미 원자 커밋됐다면 성공이 cleanup race에서 이기며,
실패로 덮어쓰지 않는다. 같은 `clientMessageId`의 POST retry 또는 GET recovery는 커밋된 terminal을
replay한다. GET recovery는 draft event를 replay하지 않고 현재 attempt의 durable event만 복구한다.

## SSE proxy

Platform proxy는 신규 client의 upstream `POST /v1/runs/{runId}/messages:stream` request body를 전달한
뒤 response buffering, compression/transformation, body aggregation을 끈다. 각 SSE frame과 keepalive
comment를 즉시 flush하며 `Cache-Control: no-cache, no-transform`과 `X-Accel-Buffering: no`를
보존한다. `fetch` client는 network read가 frame과 같다고 가정하지 않고 빈 줄 경계로 frame을 파싱한다.

기존 `POST /v1/runs/{runId}/messages`는 JSON `202` compatibility route로 유지한다. 기존 client는
그 POST에 SSE `Accept` header를 붙이지 않고, 다음 GET SSE에 연결한다.

Inline POST ordering is the inline POST sequence above. It never waits for presentation.
`GET /v1/runs/{runId}/events` remains the durable recovery and later-presentation replay route.
Both streaming routes relay `: keepalive` comments without treating them as business events.

Worker rollback sequence (legacy GET presentation timing):
sentence* → audio* → video? → output_ready | failed
This worker-only sequence is not the inline POST ordering contract.

스트림 시작 후 error 이벤트는 보내지 않는다. 이미 `output_ready`/`failed`를 본 뒤에는 재구독하지
않는다. 그 이후 cursor면 durable GET stream은 keepalive로 남을 수 있다.

POST stream의 upstream read/idle timeout은 provider generation과 text terminal까지만 포함하며
assessment/TTS/VOD presentation 완료는 제외한다. GET `/events`와 `POST /finalize`는 각자의 기존
장기 timeout 정책을 유지하고, JSON `POST /messages`는 짧게 끝나는 `202` route다.

## 오류 전달

chat-svc envelope의 `error.code`, `error.retryable`, HTTP status, `X-Request-Id`를 Platform 로그와
응답 adapter가 보존한다. 권장 매핑은 입력 400/422, 인증 401, 상태 충돌 409, provider upstream
502, 준비 안 됨/일시 장애 503이다. raw user message, user ID, internal token, provider key, DSN은
로그에 남기지 않는다.

## Related documents

- [chat-svc Internal API](chat-svc-internal-api.md)
- [Docker deployment contract](chat-svc-docker.md)
- [Incident runbook](../runbooks/chat-svc-incidents.md)
commit되면 오프닝 창은 닫혀 늦은 요청은 `409 OPENING_WINDOW_CLOSED`다. iOS 클라이언트 준비 전에는
운영 flag를 켜지 않는다.

`opening:stream`의 success terminal frame은 turn 0 canonical line의 출처를 `source`로 밝힌다:
정확히 `generated | fallback | pinned`. output safety를 통과한 생성 텍스트는 `generated`,
deterministic fallback은 `fallback`, 기존 line이나 OFF kill switch는 `pinned`다. Platform은 이
세 값을 그대로 전달한다.
